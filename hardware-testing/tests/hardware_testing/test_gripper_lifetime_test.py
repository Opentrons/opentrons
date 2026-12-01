"""Regression tests for a fixed gripper fixture without gantry motors."""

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


@pytest.mark.parametrize("stage", ["recover", "finish"])
def test_rig_stall_never_falls_back_to_full_home(stage: str) -> None:
    """A failed fixture home propagates without attempting other motors."""

    async def run() -> None:
        api = await _simulator()
        error = StallOrCollisionDetectedError()
        with (
            patch.object(
                api, "home", new_callable=AsyncMock, side_effect=error
            ) as home,
            patch.object(api, "clean_up", new_callable=AsyncMock) as clean_up,
        ):
            with pytest.raises(StallOrCollisionDetectedError):
                if stage == "recover":
                    await lifetime._recover_from_stall(api, 1, "rig")
                else:
                    await lifetime._finish(api, "rig", True)
            home.assert_awaited_once_with(lifetime.GRIPPER_AXES)
            if stage == "finish":
                clean_up.assert_awaited_once()
        await api.clean_up()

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
