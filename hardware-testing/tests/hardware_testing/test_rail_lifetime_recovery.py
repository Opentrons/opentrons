"""Verify bounded plunger homing and preserve hard-fault/cancellation handling."""

import argparse
import asyncio
import csv
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.scripts import ninety_six_rail_lifetime_test as script
from hardware_testing.scripts.rail_lifetime_data import PlungerRecorder, save_json
from hardware_testing.scripts.rail_lifetime_recovery import (
    fixture_lock,
    install_read_retries,
    is_plunger_position_fault,
    run_cycles,
)
from opentrons_shared_data.errors.exceptions import (
    PythonException,
    CommandTimedOutError,
    UnmatchedTipPresenceStates,
    PositionUnknownError,
    EStopActivatedError,
    StallOrCollisionDetectedError,
)


async def _paused(path: Path, previous_token: str = "") -> dict[str, Any]:
    for _ in range(500):
        if path.exists():
            result = json.loads(path.read_text())
            if (
                result.get("status") == "paused"
                and result["recovery_fault_id"] != previous_token
            ):
                return result
        await asyncio.sleep(0.01)
    raise AssertionError("Run did not enter a fault pause")


@pytest.mark.parametrize(
    "interval,cycles,expected", [(2, 5, 2), (2, 4, 2), (0, 3, 0), (50, 3, 0)]
)
def test_periodic_home_runs_only_after_completed_ejection(
    interval: int, cycles: int, expected: int, tmp_path: Path
) -> None:
    """Periodic homing includes exact final boundaries and supports disabling."""

    async def run() -> None:
        original_build = helpers_ot3.build_async_ot3_hardware_api
        homes: list[tuple[bool, float]] = []

        async def build(**kwargs: Any) -> Any:
            api: Any = await original_build(**kwargs)
            original_home = api.home

            async def home(*args: Any, **options: Any) -> None:
                instrument = api._pipette_handler.get_pipette(script.MOUNT)
                homes.append((instrument.has_tip, instrument.current_volume))
                await original_home(*args, **options)

            api.home = home
            return api

        args = script._parser().parse_args(
            [
                "--simulate",
                "--cycles",
                str(cycles),
                "--home-interval",
                str(interval),
                "--output-dir",
                str(tmp_path),
            ]
        )
        with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build):
            await script._main(args)
        summary = json.loads(next(tmp_path.glob("*/summary.json")).read_text())
        assert summary["status"] == "completed"
        assert summary["completed_cycles"] == summary["cycle_attempts"] == cycles
        assert summary["periodic_home_count"] == expected
        assert homes == [(False, 0)] * (1 + expected)
        if expected:
            assert (
                summary["last_periodic_home_cycle"] == (cycles // interval) * interval
            )

    asyncio.run(run())


def test_periodic_home_failure_preserves_completed_cycle_and_pauses(
    tmp_path: Path,
) -> None:
    """Failed maintenance homing cannot repeat or discard a completed test cycle."""

    async def run() -> None:
        api = AsyncMock()
        result: dict[str, Any] = {
            "attempted_cycles": 0,
            "completed_cycles": 0,
            "phase": "Park",
        }
        summary = tmp_path / "summary.json"
        cycle = AsyncMock()
        home = AsyncMock(side_effect=RuntimeError("home failed"))
        recover = AsyncMock()
        args = argparse.Namespace(
            cycles=3, cycle_delay=0, fault_policy="auto-home", home_interval=2
        )
        with PlungerRecorder(tmp_path, 0, result) as motion:
            task = asyncio.create_task(
                run_cycles(
                    api,
                    args,
                    motion,
                    cycle,
                    recover,
                    lambda: save_json(summary, result),
                    periodic_home=home,
                )
            )
            try:
                paused = await _paused(summary)
                assert paused["completed_cycles"] == paused["cycle_attempts"] == 2
                assert paused["phase"] == "PeriodicHome"
                assert paused.get("periodic_home_count", 0) == 0
                save_json(
                    tmp_path / "control.json",
                    {
                        "action": "resume",
                        "fault_id": paused["recovery_fault_id"],
                        "fixture_ready": True,
                    },
                )
                assert await asyncio.wait_for(task, 3)
                assert result["completed_cycles"] == result["cycle_attempts"] == 3
                assert cycle.await_count == 3
                home.assert_awaited_once()
                recover.assert_awaited_once()
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

    asyncio.run(run())


def test_periodic_home_interval_default_and_validation() -> None:
    """Use 50 by default and reject negative intervals before hardware access."""
    args = script._parser().parse_args([])
    assert args.home_interval == 50
    args.home_interval = -1
    with pytest.raises(ValueError, match="Home interval"):
        script._validate(args)


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("plunger_unknown", True),
        ("plunger_error", True),
        ("plunger_stall", True),
        ("z_collision", False),
        ("q_collision", False),
        ("estop", False),
        ("encoder_invalid", False),
        ("unknown", False),
    ],
)
def test_auto_home_identifies_only_plunger_position_faults(
    kind: str, expected: bool, tmp_path: Path
) -> None:
    """Shared node IDs cannot turn a Q jam or Z collision into a plunger retry."""
    result: dict[str, Any] = {"attempted_cycles": 1, "phase": "Aspirate"}
    errors = {
        "plunger_unknown": PositionUnknownError(detail={"axes": "P_L"}),
        "plunger_error": RuntimeError("Plunger position error: injected"),
        "plunger_stall": StallOrCollisionDetectedError(detail={"node": "pipette_left"}),
        "z_collision": StallOrCollisionDetectedError(detail={"node": "head_l"}),
        "q_collision": StallOrCollisionDetectedError(detail={"node": "pipette_left"}),
        "estop": EStopActivatedError(),
        "encoder_invalid": RuntimeError("Plunger encoder position invalid"),
        "unknown": RuntimeError("unclassified failure"),
    }
    if kind == "plunger_stall":
        result["last_plunger_move"] = {
            "cycle": 1,
            "phase": "Aspirate",
            "status": "FAIL",
            "axis": "P_L",
        }
    with PlungerRecorder(tmp_path, 0, result) as motion:
        assert is_plunger_position_fault(errors[kind], motion) is expected


def test_auto_home_limit_pauses_without_inflating_completed_cycles(
    tmp_path: Path,
) -> None:
    """Repeated lost steps cannot cause unlimited motion or count failed attempts as passed."""

    async def run() -> None:
        api = AsyncMock()
        result: dict[str, Any] = {
            "attempted_cycles": 0,
            "completed_cycles": 0,
            "phase": "Aspirate",
        }
        summary = tmp_path / "summary.json"

        async def cycle() -> None:
            result["phase"] = "Aspirate"
            raise PositionUnknownError(detail={"axes": "P_L"})

        automatic = AsyncMock()
        manual = AsyncMock()
        args = argparse.Namespace(
            cycles=1,
            cycle_delay=0,
            fault_policy="auto-home",
            max_auto_recoveries=2,
            recovery_delay=0,
        )
        with PlungerRecorder(tmp_path, 0, result) as motion:
            task = asyncio.create_task(
                run_cycles(
                    api,
                    args,
                    motion,
                    cycle,
                    manual,
                    lambda: save_json(summary, result),
                    automatic,
                )
            )
            try:
                paused = await _paused(summary)
                assert paused["completed_cycles"] == 0
                assert paused["cycle_attempts"] == 3
                assert paused["auto_recovery_count"] == 2
                assert paused["fault_count"] == 3
                assert automatic.await_count == 2
                manual.assert_not_awaited()
                save_json(
                    tmp_path / "control.json",
                    {"action": "stop", "fault_id": paused["recovery_fault_id"]},
                )
                assert not await asyncio.wait_for(task, 3)
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["position", "stall"])
@pytest.mark.parametrize("capacity", [200, 1000])
@pytest.mark.parametrize("policy", ["auto-home", "continue"])
def test_auto_home_preserves_attached_tips_until_rack_ejection(
    failure: str, capacity: int, policy: str, tmp_path: Path
) -> None:
    """Home after lost steps, release existing tips at the rack, then retry the failed cycle."""

    async def run() -> None:
        original_build = helpers_ot3.build_async_ot3_hardware_api
        original_liquid = script._liquid
        original_tip_action = script.tip_action
        homes: list[bool] = []
        drops: list[tuple[str, float]] = []
        injected = False

        async def build(**options: Any) -> Any:
            api: Any = await original_build(**options)
            original_home = api.home

            async def home(*args: Any, **kwargs: Any) -> None:
                homes.append(api._pipette_handler.get_pipette(script.MOUNT).has_tip)
                await original_home(*args, **kwargs)

            api.home = home
            return api

        async def liquid(
            api: Any, spec: Any, tolerance: float, motion: PlungerRecorder
        ) -> None:
            nonlocal injected
            if motion.result["phase"] == "Aspirate" and not injected:
                injected = True
                if failure == "stall":
                    with patch.object(
                        api._backend,
                        "move",
                        AsyncMock(
                            side_effect=StallOrCollisionDetectedError(
                                detail={"node": "pipette_left"}
                            )
                        ),
                    ):
                        await original_liquid(api, spec, tolerance, motion)
                    raise AssertionError("Injected stall did not propagate")
                await original_liquid(api, spec, tolerance, motion)
                raise RuntimeError("Plunger position error: injected lost steps")
            await original_liquid(api, spec, tolerance, motion)

        async def tip_action(api: Any, moves: Any, motion: PlungerRecorder) -> None:
            if motion.result["phase"] in ("Eject", "AutoRecovery"):
                position = await api._backend.update_position()
                drops.append((motion.result["phase"], position[script.Axis.Z_L]))
            await original_tip_action(api, moves, motion)

        args = script._parser().parse_args(
            [
                "--simulate",
                "--pipette",
                str(capacity),
                "--fault-policy",
                policy,
                "--recovery-delay",
                "0",
                "--cycles",
                "2",
                "--check-tip",
                "--output-dir",
                str(tmp_path),
            ]
        )
        with patch.object(
            helpers_ot3, "build_async_ot3_hardware_api", build
        ), patch.object(script, "_liquid", liquid), patch.object(
            script, "tip_action", tip_action
        ):
            await asyncio.wait_for(script._main(args), 5)
        summary = next(tmp_path.glob("*/summary.json"))
        result = json.loads(summary.read_text())
        assert result["status"] == "completed"
        assert result["completed_cycles"] == 2
        assert result["cycle_attempts"] == 3
        assert result["auto_recovery_count"] == result["auto_recovery_attempts"] == 1
        assert result["fault_count"] == 1
        assert homes == [False, True]
        assert [phase for phase, _ in drops] == ["AutoRecovery", "Eject", "Eject"]
        assert all(
            z == pytest.approx(result["pickup_geometry"]["eject_machine_z_mm"])
            for _, z in drops
        )
        assert (summary.parent / "faults/fault-0001.json").exists()

    asyncio.run(run())


def test_collision_after_q_engagement_retries_incomplete_pickup(tmp_path: Path) -> None:
    """Recover an attached tip even when the interrupted pickup never registered it."""
    tip_action = script.tip_action
    injected = False
    recovered_tips = []

    async def interrupt_pickup(api: Any, moves: Any, motion: PlungerRecorder) -> None:
        nonlocal injected
        await tip_action(api, moves, motion)
        if motion.result["phase"] == "PickUp" and not injected:
            injected = True
            api._backend._update_tip_state(script.MOUNT, True)
            assert not api._pipette_handler.get_pipette(script.MOUNT).has_tip
            raise StallOrCollisionDetectedError(detail={"node": "pipette_left"})
        if motion.result["phase"] == "AutoRecovery":
            recovered_tips.append(
                api._pipette_handler.get_pipette(script.MOUNT).has_tip
            )

    args = script._parser().parse_args(
        [
            "--simulate",
            "--cycles",
            "2",
            "--recovery-delay",
            "0",
            "--skip-current-test",
            "--output-dir",
            str(tmp_path),
        ]
    )
    with patch.object(script, "tip_action", interrupt_pickup):
        asyncio.run(asyncio.wait_for(script._main(args), 5))
    summary = json.loads(next(tmp_path.glob("*/summary.json")).read_text())
    assert summary["completed_cycles"] == 2 and summary["cycle_attempts"] == 3
    assert recovered_tips == [True]


def test_failed_auto_home_pauses_without_repeating_homing(tmp_path: Path) -> None:
    """A failed home has uncertain state and must not loop through more motion."""

    async def run() -> None:
        api = AsyncMock()
        result: dict[str, Any] = {
            "attempted_cycles": 0,
            "completed_cycles": 0,
            "phase": "Aspirate",
        }
        summary = tmp_path / "summary.json"
        cycle = AsyncMock(side_effect=PositionUnknownError(detail={"axes": "P_L"}))
        automatic = AsyncMock(side_effect=RuntimeError("home did not complete"))
        manual = AsyncMock()
        args = argparse.Namespace(
            cycles=1,
            cycle_delay=0,
            fault_policy="auto-home",
            max_auto_recoveries=3,
            recovery_delay=0,
        )
        with PlungerRecorder(tmp_path, 0, result) as motion:
            task = asyncio.create_task(
                run_cycles(
                    api,
                    args,
                    motion,
                    cycle,
                    manual,
                    lambda: save_json(summary, result),
                    automatic,
                )
            )
            try:
                paused = await _paused(summary)
                assert paused["auto_recovery_attempts"] == 1
                assert paused.get("auto_recovery_count", 0) == 0
                assert paused["fault_count"] == 2
                automatic.assert_awaited_once()
                manual.assert_not_awaited()
                save_json(
                    tmp_path / "control.json",
                    {"action": "stop", "fault_id": paused["recovery_fault_id"]},
                )
                assert not await asyncio.wait_for(task, 3)
                cycle.assert_awaited_once()
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

    asyncio.run(run())


def test_second_real_process_cannot_take_a_paused_fixture(tmp_path: Path) -> None:
    """Hold the lock across pauses and release it when the process finishes."""
    path = tmp_path / "fixture.lock"
    with fixture_lock(False, path):
        with pytest.raises(RuntimeError, match="already running or paused"):
            with fixture_lock(False, path):
                raise AssertionError("Second owner acquired fixture")
        with fixture_lock(True, path):
            pass
    with fixture_lock(False, path):
        pass


def test_operator_cancellation_saves_interruption_without_a_hardware_fault(
    tmp_path: Path,
) -> None:
    """Reproduce native wrapped Ctrl+C cancellation during Q motion."""

    async def run() -> None:
        entered = asyncio.Event()
        original = script.tip_action

        async def action(api: Any, moves: Any, motion: PlungerRecorder) -> None:
            if motion.result["phase"] != "Eject":
                await original(api, moves, motion)
                return
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError as exc:
                raise PythonException(exc) from exc

        args = script._parser().parse_args(
            ["--simulate", "--cycles", "1", "--output-dir", str(tmp_path)]
        )
        with patch.object(script, "tip_action", action):
            task = asyncio.create_task(script._main(args))
            await asyncio.wait_for(entered.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        summary = next(tmp_path.glob("*/summary.json"))
        result = json.loads(summary.read_text())
        assert result["status"] == "interrupted"
        assert result["completed_cycles"] == 0
        assert result["fault_count"] == 0
        assert result["stop_reason"] == "operator_or_task_cancellation"
        assert (summary.parent / "interruption.json").exists()
        assert not (summary.parent / "fault.json").exists()

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["timeout", "collision"])
def test_position_queries_retry_timeouts_only(failure: str, tmp_path: Path) -> None:
    """A query retry issues no motion; collision errors are never retried."""

    async def run() -> None:
        error = (
            TimeoutError() if failure == "timeout" else StallOrCollisionDetectedError()
        )
        api = AsyncMock()
        api.refresh_positions = AsyncMock(side_effect=[error, None])
        result: dict[str, Any] = {"attempted_cycles": 1, "phase": "Prepare"}
        with PlungerRecorder(tmp_path, 0, result) as motion:
            original = api.refresh_positions
            install_read_retries(api, argparse.Namespace(read_retries=2), motion)
            if failure == "collision":
                with pytest.raises(StallOrCollisionDetectedError):
                    await api.refresh_positions()
                assert original.await_count == 1
            else:
                await api.refresh_positions()
                assert original.await_count == 2
                assert result["position_read_retries"] == 1
            api.halt.assert_not_awaited()
            api._backend.move.assert_not_awaited()

    asyncio.run(run())


def test_pause_requires_matching_token_and_keeps_failed_attempts(
    tmp_path: Path,
) -> None:
    """No new movement or success count is permitted while a fault awaits acknowledgement."""

    async def run() -> None:
        api = AsyncMock()
        result: dict[str, Any] = {
            "attempted_cycles": 0,
            "completed_cycles": 0,
            "phase": "Eject",
        }
        summary = tmp_path / "summary.json"
        cycle = AsyncMock(side_effect=[None, RuntimeError("uncertain Q state"), None])
        recover = AsyncMock()
        with PlungerRecorder(tmp_path, 0, result) as motion:
            task = asyncio.create_task(
                run_cycles(
                    api,
                    argparse.Namespace(cycles=2, cycle_delay=0, fault_policy="pause"),
                    motion,
                    cycle,
                    recover,
                    lambda: save_json(summary, result),
                )
            )
            try:
                paused = await _paused(summary)
                assert paused["completed_cycles"] == 1
                assert cycle.await_count == 2
                recover.assert_not_awaited()
                api.halt.assert_awaited_once()
                # A stale command must not recover the machine.
                save_json(
                    tmp_path / "control.json",
                    {"action": "resume", "fault_id": "old", "fixture_ready": True},
                )
                await asyncio.sleep(0.6)
                recover.assert_not_awaited()
                assert cycle.await_count == 2
                save_json(
                    tmp_path / "control.json",
                    {
                        "action": "resume",
                        "fault_id": paused["recovery_fault_id"],
                        "fixture_ready": True,
                    },
                )
                assert await asyncio.wait_for(task, 3)
                recover.assert_awaited_once()
                assert result["completed_cycles"] == 2
                assert result["cycle_attempts"] == 3
                assert result["fault_count"] == result["recovery_count"] == 1
                assert (tmp_path / "faults/fault-0001.json").exists()
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

    asyncio.run(run())


def test_recovery_failure_pauses_again_and_stop_does_not_move(tmp_path: Path) -> None:
    """A failed recovery gets a new fault token and cannot replay the last command."""

    async def run() -> None:
        api = AsyncMock()
        result: dict[str, Any] = {
            "attempted_cycles": 0,
            "completed_cycles": 0,
            "phase": "Eject",
        }
        summary = tmp_path / "summary.json"
        cycle = AsyncMock(side_effect=RuntimeError("Q error"))
        recover = AsyncMock(side_effect=RuntimeError("home failed"))
        with PlungerRecorder(tmp_path, 0, result) as motion:
            task = asyncio.create_task(
                run_cycles(
                    api,
                    argparse.Namespace(cycles=1, cycle_delay=0, fault_policy="pause"),
                    motion,
                    cycle,
                    recover,
                    lambda: save_json(summary, result),
                )
            )
            try:
                first = await _paused(summary)
                save_json(
                    tmp_path / "control.json",
                    {
                        "action": "resume",
                        "fault_id": first["recovery_fault_id"],
                        "fixture_ready": True,
                    },
                )
                second = await _paused(summary, first["recovery_fault_id"])
                assert second["phase"] == "Recovery"
                save_json(
                    tmp_path / "control.json",
                    {"action": "stop", "fault_id": second["recovery_fault_id"]},
                )
                assert not await asyncio.wait_for(task, 3)
                assert result["completed_cycles"] == 0
                assert result["fault_count"] == 2
                assert result["status"] == "stopped"
                cycle.assert_awaited_once()
                recover.assert_awaited_once()
                assert len(list((tmp_path / "faults").glob("*.json"))) == 2
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

    asyncio.run(run())


def test_wrapped_operator_cancellation_never_enters_recovery(tmp_path: Path) -> None:
    """Native PythonException must not turn an operator cancellation into automatic recovery."""

    async def run() -> None:
        api = AsyncMock()
        entered = asyncio.Event()

        async def cycle() -> None:
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError as exc:
                raise PythonException(exc) from exc

        result: dict[str, Any] = {
            "attempted_cycles": 0,
            "completed_cycles": 0,
            "phase": "Eject",
        }
        with PlungerRecorder(tmp_path, 0, result) as motion:
            recover = AsyncMock()
            task = asyncio.create_task(
                run_cycles(
                    api,
                    argparse.Namespace(cycles=1, cycle_delay=0, fault_policy="pause"),
                    motion,
                    cycle,
                    recover,
                    lambda: None,
                )
            )
            await entered.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            recover.assert_not_awaited()
            assert not (tmp_path / "fault.json").exists()

    asyncio.run(run())


def test_ninety_six_recovers_with_homing_and_retries_only_the_failed_cycle(
    tmp_path: Path,
) -> None:
    """Exercise real simulated pickup/liquid/Q stages around an acknowledged recovery."""

    async def run() -> None:
        original = script.tip_action
        original_build = helpers_ot3.build_async_ot3_hardware_api
        injected = False
        captured: dict[str, Any] = {}

        async def build(**options: Any) -> Any:
            api: Any = await original_build(**options)
            api.home = AsyncMock(wraps=api.home)
            captured["api"] = api
            return api

        async def action(api: Any, moves: Any, motion: PlungerRecorder) -> None:
            nonlocal injected
            if motion.result["phase"] == "Eject" and not injected:
                injected = True
                raise RuntimeError("injected Q completion error")
            await original(api, moves, motion)

        args = script._parser().parse_args(
            [
                "--simulate",
                "--fault-policy",
                "pause",
                "--cycles",
                "2",
                "--output-dir",
                str(tmp_path),
            ]
        )
        with patch.object(script, "tip_action", action), patch.object(
            helpers_ot3, "build_async_ot3_hardware_api", build
        ):
            task = asyncio.create_task(script._main(args))
            try:
                for _ in range(500):
                    summaries = list(tmp_path.glob("*/summary.json"))
                    if summaries:
                        break
                    await asyncio.sleep(0.01)
                summary = summaries[0]
                paused = await _paused(summary)
                assert paused["completed_cycles"] == 0
                assert captured["api"].home.await_count == 1
                save_json(
                    summary.parent / "control.json",
                    {
                        "action": "resume",
                        "fault_id": paused["recovery_fault_id"],
                        "fixture_ready": True,
                    },
                )
                await asyncio.wait_for(task, 5)
                result = json.loads(summary.read_text())
                assert result["status"] == "completed"
                assert result["completed_cycles"] == 2
                assert result["cycle_attempts"] == 3
                assert result["recovery_count"] == 1
                assert captured["api"].home.await_count == 2
            finally:
                if not task.done():
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task

    asyncio.run(run())


def test_continue_default_only_for_hardware() -> None:
    """Leave simulations fail-fast unless they explicitly request recovery."""
    for argv, expected in [([], "continue"), (["--simulate"], "stop")]:
        args = script._parser().parse_args(argv)
        script._validate(args)
        assert args.fault_policy == expected


def _continue_args(path: Path) -> argparse.Namespace:
    return script._parser().parse_args(
        [
            "--simulate",
            "--cycles",
            "1",
            "--check-tip",
            "--fault-policy",
            "continue",
            "--read-retries",
            "1",
            "--output-dir",
            str(path),
        ]
    )


def test_continue_missing_tip_read_does_not_repeat_q(tmp_path: Path) -> None:
    """Retry the raw sensor only and keep both unavailable readings in the report."""
    original = helpers_ot3.build_async_ot3_hardware_api
    sensor = AsyncMock(
        side_effect=[
            CommandTimedOutError(),
            TimeoutError(),
            UnmatchedTipPresenceStates({0: 1, 1: 0}),
        ]
    )
    checks: list[AsyncMock] = []

    async def build(**kwargs: Any) -> Any:
        api: Any = await original(**kwargs)
        api._backend.get_tip_status = sensor
        api.get_tip_presence_status = AsyncMock(wraps=api.get_tip_presence_status)
        checks.append(api.get_tip_presence_status)
        return api

    with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build):
        args = _continue_args(tmp_path)
        args.skip_current_test = True  # Count only the two aging sensor checks.
        asyncio.run(asyncio.wait_for(script._main(args), 5))
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    assert result["status"] == "completed" and result["completed_cycles"] == 1
    assert result["fault_count"] == 0 and result["cycle_attempts"] == 1
    assert result["tip_read_retries"] == 1
    assert result["tip_checks"]["read_errors"] == result["read_warning_count"] == 2
    assert sensor.await_count == 3 and checks[0].await_count == 2
    with (run / "samples.csv").open() as output:
        warnings = [row for row in csv.DictReader(output) if row["status"] == "WARN"]
    assert [row["phase"] for row in warnings] == ["PickUp", "Eject"]
    assert all(row["tip_check_result"] == "READ_ERROR" for row in warnings)
    assert all(not row["tip_actual"] for row in warnings)
    assert (
        json.loads(warnings[0]["error_details_json"])["cause"]["type"] == "TimeoutError"
    )


def test_continue_missing_phase_sample(tmp_path: Path) -> None:
    """A missing extra sample cannot trigger another aspiration or reuse stale data."""
    original = script._plunger_position

    async def read(api: Any, motion: PlungerRecorder) -> tuple[float, float]:
        if motion.result["phase"] == "Aspirate":
            raise CommandTimedOutError()
        return await original(api, motion)

    with patch.object(script, "_plunger_position", read):
        asyncio.run(asyncio.wait_for(script._main(_continue_args(tmp_path)), 5))
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    assert result["completed_cycles"] == result["cycle_attempts"] == 1
    assert result["read_warning_count"] == 1 and result["fault_count"] == 0
    with (run / "samples.csv").open() as output:
        rows = list(csv.DictReader(output))
    assert len(rows) == 6
    sample = rows[2]
    assert sample["phase"] == "Aspirate" and sample["status"] == "WARN"
    assert sample["plunger_sample_source"] == "unavailable"
    assert not sample["plunger_motor_mm"] and not sample["plunger_sample_elapsed_s"]
    assert json.loads(sample["error_details_json"])["type"] == "CommandTimedOutError"


@pytest.mark.parametrize("phase", ["Home", "PickUp", "Aspirate"])
def test_continue_motion_timeouts_require_confirmation(
    phase: str, tmp_path: Path
) -> None:
    """Initial home, Q movement and liquid movement timeouts cannot become warnings."""
    original = helpers_ot3.build_async_ot3_hardware_api

    async def build(**kwargs: Any) -> Any:
        api: Any = await original(**kwargs)
        if phase == "Home":
            api.home = AsyncMock(side_effect=TimeoutError("home"))
        if phase == "PickUp":
            api.get_tip_presence_status = AsyncMock(side_effect=TimeoutError("Q"))
        return api

    async def run() -> None:
        with patch.object(
            helpers_ot3, "build_async_ot3_hardware_api", build
        ), patch.object(
            script, "_liquid", AsyncMock(side_effect=TimeoutError("plunger"))
        ):
            task = asyncio.create_task(script._main(_continue_args(tmp_path)))
            await asyncio.sleep(0)
            directory = next(tmp_path.iterdir())
            paused = await _paused(directory / "summary.json")
            assert paused["completed_cycles"] == paused["read_warning_count"] == 0
            assert paused["attempted_cycles"] == (0 if phase == "Home" else 1)
            assert paused["phase"] == phase and paused["fault_count"] == 1
            assert paused["auto_recovery_attempts"] == 0
            save_json(
                directory / "control.json",
                {"action": "stop", "fault_id": paused["recovery_fault_id"]},
            )
            await asyncio.wait_for(task, 3)
            assert (
                json.loads((directory / "summary.json").read_text())["status"]
                == "stopped"
            )

    asyncio.run(run())
