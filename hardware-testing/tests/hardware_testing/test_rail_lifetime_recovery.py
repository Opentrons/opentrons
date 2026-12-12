"""Verify that recovery never repeats uncertain motion without operator input."""

import argparse
import asyncio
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
    run_cycles,
)
from opentrons_shared_data.errors.exceptions import (
    PythonException,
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
            api = await original_build(**options)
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
