"""Regression tests for gripper fixtures and aborts without recovery motion."""

import asyncio
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest

from hardware_testing.scripts import gripper_lifetime_test as lifetime
from opentrons.config.robot_configs import build_config_ot3
from opentrons.hardware_control.backends.ot3simulator import OT3Simulator
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, OT3Mount
from opentrons.types import Point
from opentrons_shared_data.errors.exceptions import StallOrCollisionDetectedError


async def _simulator(only_gripper: bool = True) -> OT3API:
    instruments: dict[OT3Mount, dict[str, str | None]] = {
        OT3Mount.GRIPPER: {"model": "GRPV1120230327A01", "id": "TEST-GRIPPER"}
    }
    api = await OT3API.build_hardware_simulator(
        attached_instruments=instruments,
        config=build_config_ot3({}),
    )
    if only_gripper:
        backend = cast(OT3Simulator, api._backend)
        backend._present_axes = {Axis.G, Axis.Z_G}
        backend._motor_status.clear()
    return api


@pytest.mark.parametrize("only_gripper", [True, False])
def test_rig_cycles_without_xy_motion(
    only_gripper: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run full cycles with absent or unhomed X/Y, checking every motion target."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator(only_gripper)
        home = AsyncMock(wraps=api.home)
        move = AsyncMock(wraps=api._backend.move)
        with (
            patch.object(lifetime, "build_async_ot3_hardware_api", return_value=api),
            patch.object(api, "home", home),
            patch.object(api._backend, "move", move),
            patch.object(lifetime, "_move_rig_z", wraps=lifetime._move_rig_z) as lift,
            patch.object(
                api,
                "current_position_ot3",
                side_effect=AssertionError("X/Y position requested"),
            ),
            patch.object(
                api, "move_to", side_effect=AssertionError("X/Y move requested")
            ),
        ):
            await lifetime._main(True, False, True, "rig", 2, 20, 0, 25, 6, "1_4")
        assert home.await_count == 3  # each cycle plus final cleanup
        assert all(
            call.args == (lifetime.GRIPPER_AXES,) for call in home.await_args_list
        )
        assert [call.args[1] for call in lift.await_args_list] == [25, 0, 25, 25, 0, 25]
        # Homing may also make a short approach move; every target stays on Z_G.
        assert all(set(call.args[1]) == {Axis.Z_G} for call in move.await_args_list)
        csv_files = list(tmp_path.rglob("*.csv"))
        assert len(csv_files) == 1
        rows = csv_files[0].read_text().splitlines()
        assert "Test Mode,rig" in rows
        for state in ("Picking", "Holding", "Dropping"):
            assert sum(f",{state}," in row for row in rows) == 2

    asyncio.run(run())


@pytest.mark.parametrize("target", [-1, 10001, float("nan"), float("inf")])
def test_rig_rejects_out_of_bounds_target(target: float) -> None:
    """Invalid machine targets must fail before any backend movement."""

    async def run() -> None:
        api = await _simulator()
        try:
            with patch.object(api._backend, "move", new_callable=AsyncMock) as move:
                with pytest.raises(ValueError, match="outside"):
                    await lifetime._move_rig_z(api, target)
                move.assert_not_awaited()
        finally:
            await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("only_gripper", [True, False])
@pytest.mark.parametrize("cleanup_fails", [True, False])
def test_finish_home_failure_never_retries(
    only_gripper: bool, cleanup_fails: bool
) -> None:
    """Even normal completion must not retry a failed home or release a load."""

    async def run() -> None:
        api = await _simulator(only_gripper)
        error = StallOrCollisionDetectedError()
        with (
            patch.object(
                api, "home", new_callable=AsyncMock, side_effect=error
            ) as home,
            patch.object(
                api,
                "clean_up",
                new_callable=AsyncMock,
                side_effect=RuntimeError("cleanup failed") if cleanup_fails else None,
            ) as clean_up,
            patch.object(api, "ungrip", new_callable=AsyncMock) as ungrip,
        ):
            with pytest.raises(StallOrCollisionDetectedError) as raised:
                await lifetime._finish(api, True)
            assert raised.value is error
            home.assert_awaited_once_with(lifetime.GRIPPER_AXES)
            clean_up.assert_awaited_once()
            ungrip.assert_not_awaited()
        await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["robot", "rig"])
@pytest.mark.parametrize(
    "stage,phase",
    [
        ("_home_gripper", "Home"),
        ("_pick", "Picking"),
        ("_hold", "Holding"),
        ("_drop", "Dropping"),
    ],
)
def test_failed_recovery_aborts_without_cleanup_motion(
    mode: str,
    stage: str,
    phase: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A recovery error ends the run without cleanup homing or a next cycle."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator(mode == "rig")
        error = StallOrCollisionDetectedError()
        recovery_error = RuntimeError("recovery failed")
        manifest = tmp_path / "completed.json"
        try:
            with (
                patch.object(
                    lifetime, "build_async_ot3_hardware_api", return_value=api
                ),
                patch.object(
                    lifetime, stage, new_callable=AsyncMock, side_effect=error
                ) as failed_stage,
                patch.object(
                    lifetime,
                    "_recover_from_stall",
                    new_callable=AsyncMock,
                    side_effect=recovery_error,
                ) as recover,
                patch.object(api, "home", wraps=api.home) as home,
                patch.object(api, "move_to", wraps=api.move_to) as move_to,
                patch.object(api, "ungrip", wraps=api.ungrip) as ungrip,
                patch.object(api, "clean_up", wraps=api.clean_up) as clean_up,
            ):
                with pytest.raises(RuntimeError) as raised:
                    await lifetime._main(
                        True,
                        False,
                        True,
                        mode,
                        3,
                        20,
                        0,
                        25,
                        5,
                        "1_4",
                        result_manifest=manifest,
                    )
                assert raised.value is recovery_error
                failed_stage.assert_awaited_once()
                recover.assert_awaited_once_with(api, 1, mode, 5, lifetime.MAX_STALLS)
                # Only initial slot positioning and the current cycle's home
                # are permitted. In particular, no full-home fallback occurs.
                assert home.await_count == (int(mode == "robot") + int(phase != "Home"))
                assert move_to.await_count == (
                    int(mode == "robot") * (1 + int(phase == "Dropping"))
                )
                ungrip.assert_not_awaited()
                clean_up.assert_awaited_once()
            rows = next(tmp_path.rglob("*.csv")).read_text().splitlines()
            assert sum(f",Stall-{phase}," in row for row in rows) == 1
            assert not any(",2," in row for row in rows if ",SIMULATION," in row)
            assert not manifest.exists()
        finally:
            await api.clean_up()

    asyncio.run(run())


def test_failed_positioning_recovery_does_not_start_cycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A positioning failure must not start a cycle or trigger cleanup homing."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator(False)
        try:
            with (
                patch.object(
                    lifetime, "build_async_ot3_hardware_api", return_value=api
                ),
                patch.object(
                    lifetime,
                    "_move_above_slot",
                    new_callable=AsyncMock,
                    side_effect=StallOrCollisionDetectedError(),
                ) as position,
                patch.object(
                    lifetime,
                    "_recover_from_stall",
                    new_callable=AsyncMock,
                    side_effect=StallOrCollisionDetectedError(),
                ) as recover,
                patch.object(api, "home", new_callable=AsyncMock) as home,
                patch.object(api, "ungrip", new_callable=AsyncMock) as ungrip,
                patch.object(api, "clean_up", wraps=api.clean_up) as clean_up,
            ):
                with pytest.raises(StallOrCollisionDetectedError):
                    await lifetime._main(
                        True, False, True, "robot", 3, 20, 0, 25, 5, "1_4"
                    )
                position.assert_awaited_once()
                recover.assert_awaited_once_with(
                    api, 1, "robot", 5, lifetime.MAX_STALLS
                )
                home.assert_not_awaited()
                ungrip.assert_not_awaited()
                clean_up.assert_awaited_once()
        finally:
            await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("cancelled", [False, True])
def test_abort_preserves_original_error_even_if_cleanup_fails(
    cancelled: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unexpected failure or cancellation under load must not cause exit motion."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator()
        error = (
            asyncio.CancelledError() if cancelled else RuntimeError("load check failed")
        )
        try:
            with (
                patch.object(
                    lifetime, "build_async_ot3_hardware_api", return_value=api
                ),
                patch.object(
                    lifetime, "_hold", new_callable=AsyncMock, side_effect=error
                ),
                patch.object(api, "home", wraps=api.home) as home,
                patch.object(api, "ungrip", new_callable=AsyncMock) as ungrip,
                patch.object(
                    api,
                    "clean_up",
                    new_callable=AsyncMock,
                    side_effect=RuntimeError("cleanup failed"),
                ) as clean_up,
            ):
                with pytest.raises(type(error)) as raised:
                    await lifetime._main(
                        True, False, True, "rig", 3, 20, 0, 25, 5, "1_4"
                    )
                assert raised.value is error
                home.assert_awaited_once_with(lifetime.GRIPPER_AXES)
                ungrip.assert_not_awaited()
                clean_up.assert_awaited_once()
        finally:
            await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["robot", "rig"])
def test_recovery_opens_jaws_before_homing_and_restores_pick_position(
    mode: str,
) -> None:
    """Recovery unloads before lifting and returns the next pick to the fixture."""

    async def run() -> None:
        api = await _simulator(mode == "rig")
        try:
            if mode == "robot":
                await lifetime._move_above_slot(api, OT3Mount.GRIPPER, 5)
            else:
                await lifetime._home_gripper(api)
            await lifetime._pick(
                api, OT3Mount.GRIPPER, Point(0, 0, -25), 20, True, mode
            )
            before = dict(await api._backend.update_position())
            events = []
            real_open, real_home = api.home_gripper_jaw, api.home

            async def open_jaws(*args: Any, **kwargs: Any) -> None:
                events.append("open")
                await real_open(*args, **kwargs)

            async def home(*args: Any, **kwargs: Any) -> None:
                events.append("home")
                await real_home(*args, **kwargs)

            with (
                patch.object(api, "home_gripper_jaw", side_effect=open_jaws),
                patch.object(api, "home", side_effect=home) as home_mock,
            ):
                await lifetime._recover_from_stall(api, 1, mode, 5)
                assert events[:2] == ["open", "home"]
                if mode == "rig":
                    home_mock.assert_awaited_once_with([Axis.Z_G])
            await lifetime._home_gripper(api)
            await lifetime._pick(
                api, OT3Mount.GRIPPER, Point(0, 0, -25), 20, True, mode
            )
            after = await api._backend.update_position()
            for axis in [Axis.X, Axis.Y, Axis.Z_G]:
                assert after[axis] == pytest.approx(before[axis])
        finally:
            await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["robot", "rig"])
@pytest.mark.parametrize(
    "unlimited,failure",
    [
        (False, "open"),
        (False, "home"),
        (False, "limit"),
        (True, "open"),
        (True, "home"),
    ],
)
def test_recovery_failure_or_limit_stops_before_further_motion(
    mode: str, unlimited: bool, failure: str
) -> None:
    """Neither unloading nor homing failures can be swallowed or retried."""

    async def run() -> None:
        api = await _simulator(mode == "rig")
        error = StallOrCollisionDetectedError()
        try:
            with (
                patch.object(
                    api,
                    "home_gripper_jaw",
                    new_callable=AsyncMock,
                    side_effect=error if failure == "open" else None,
                ) as open_jaws,
                patch.object(
                    api, "home", new_callable=AsyncMock, side_effect=error
                ) as home,
                patch.object(api, "move_to", new_callable=AsyncMock) as move,
            ):
                count = (
                    100
                    if unlimited
                    else lifetime.MAX_STALLS + 1
                    if failure == "limit"
                    else 1
                )
                expected = (
                    RuntimeError
                    if failure == "limit"
                    else StallOrCollisionDetectedError
                )
                with pytest.raises(expected) as raised:
                    await lifetime._recover_from_stall(
                        api, count, mode, 5, 0 if unlimited else lifetime.MAX_STALLS
                    )
                if failure == "limit":
                    open_jaws.assert_not_awaited()
                else:
                    assert raised.value is error
                    open_jaws.assert_awaited_once()
                assert home.await_count == int(failure == "home")
                move.assert_not_awaited()
        finally:
            await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["robot", "rig"])
@pytest.mark.parametrize("stage", ["_home_gripper", "_pick", "_hold", "_drop"])
def test_cycle_continues_after_successful_recovery(
    mode: str,
    stage: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A single failed cycle recovers, then completes the next cycle at its slot."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator(mode == "rig")
        real_stage = getattr(lifetime, stage)
        calls = 0

        async def fail_once(*args: Any, **kwargs: Any) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise StallOrCollisionDetectedError()
            await real_stage(*args, **kwargs)

        with (
            patch.object(lifetime, "build_async_ot3_hardware_api", return_value=api),
            patch.object(lifetime, stage, side_effect=fail_once),
            patch.object(
                lifetime, "_recover_from_stall", wraps=lifetime._recover_from_stall
            ) as recover,
        ):
            await lifetime._main(True, False, True, mode, 2, 20, 0, 25, 5, "1_4")
            recover.assert_awaited_once_with(api, 1, mode, 5, lifetime.MAX_STALLS)
        rows = next(tmp_path.rglob("*.csv")).read_text().splitlines()
        assert sum(",Stall-" in row for row in rows) == 1
        for phase in ["Picking", "Holding", "Dropping"]:
            assert any(f",2,SIMULATION,{phase}," in row for row in rows)

    asyncio.run(run())


@pytest.mark.parametrize("missing", [Axis.G, Axis.Z_G])
def test_rig_rejects_missing_required_motor(missing: Axis) -> None:
    """A gripper fixture must have both jaw and lift nodes."""

    async def run() -> None:
        api = await _simulator()
        try:
            cast(OT3Simulator, api._backend)._present_axes.remove(missing)
            with pytest.raises(RuntimeError, match=missing.name):
                lifetime._validate_gripper_setup(api, "rig", Point(0, 0, -25))
        finally:
            await api.clean_up()

    asyncio.run(run())


def test_robot_mode_keeps_deck_positioning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The original robot cycle still uses deck positioning and writes samples."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator(False)
        move_to = AsyncMock(wraps=api.move_to)
        with (
            patch.object(lifetime, "build_async_ot3_hardware_api", return_value=api),
            patch.object(api, "move_to", move_to),
        ):
            await lifetime._main(True, False, True, "robot", 1, 20, 0, 25, 6, "1_4")
        assert move_to.await_count == 2  # slot positioning and holding lift
        assert len(list(tmp_path.rglob("*.csv"))) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "overrides", [{"calibrate": True}, {"height": -1}, {"height": 10001}]
)
def test_invalid_rig_setup_does_not_home(overrides: dict[str, Any]) -> None:
    """Invalid options or travel do not cause cleanup to move unvalidated hardware."""

    async def run() -> None:
        api = await _simulator()
        kwargs: dict[str, Any] = dict(
            simulate=True,
            calibrate=False,
            fast=True,
            mode="rig",
            cycles=1,
            force=20,
            hold_time=0,
            height=25,
            slot=6,
            progress="1_4",
        )
        kwargs.update(overrides)
        try:
            with (
                patch.object(
                    lifetime, "build_async_ot3_hardware_api", return_value=api
                ),
                patch.object(api, "home", new_callable=AsyncMock) as home,
            ):
                with pytest.raises(ValueError):
                    await lifetime._main(**kwargs)
                home.assert_not_awaited()
        finally:
            await api.clean_up()

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["robot", "rig"])
def test_unlimited_stalls_recover_beyond_default_limit(
    mode: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Six consecutive stalls are logged and recovered before a successful cycle."""
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))

    async def run() -> None:
        api = await _simulator(mode == "rig")
        real_hold = lifetime._hold
        calls = 0

        async def hold(*args: Any, **kwargs: Any) -> None:
            nonlocal calls
            calls += 1
            if calls <= 6:
                raise StallOrCollisionDetectedError()
            await real_hold(*args, **kwargs)

        with (
            patch.object(lifetime, "build_async_ot3_hardware_api", return_value=api),
            patch.object(lifetime, "_hold", side_effect=hold),
            patch.object(
                lifetime, "_recover_from_stall", wraps=lifetime._recover_from_stall
            ) as recover,
        ):
            await lifetime._main(
                True, False, True, mode, 7, 20, 0, 25, 5, "1_4", max_stalls=0
            )
            assert recover.await_count == 6
            recover.assert_awaited_with(api, 6, mode, 5, 0)
        rows = next(tmp_path.rglob("*.csv")).read_text().splitlines()
        assert "Max Stalls,0" in rows
        assert sum(",Stall-Holding," in row for row in rows) == 6
        assert any(",7,SIMULATION,Dropping," in row for row in rows)

    asyncio.run(run())


def test_negative_max_stalls_rejected_before_hardware_setup() -> None:
    """Invalid recovery options cannot initialize hardware or move axes."""

    async def run() -> None:
        with patch.object(
            lifetime, "build_async_ot3_hardware_api", new_callable=AsyncMock
        ) as build:
            with pytest.raises(ValueError, match="Max stalls"):
                await lifetime._main(
                    True, False, True, "rig", 1, 20, 0, 25, 5, "1_4", max_stalls=-1
                )
            build.assert_not_awaited()

    asyncio.run(run())
