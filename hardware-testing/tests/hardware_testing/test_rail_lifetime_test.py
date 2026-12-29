"""Exercise pipette motion reports and first-failure evidence on fixed rigs."""

import asyncio
import csv
import importlib
import json
import time
from contextlib import ExitStack
from copy import deepcopy
from pathlib import Path
from typing import Any
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.scripts.rail_lifetime_data import PlungerRecorder, z_position
from opentrons.config.robot_configs import build_config_ot3
from opentrons.hardware_control.types import Axis, OT3AxisKind, OT3Mount, TipStateType
from opentrons.types import Point
from opentrons_shared_data.errors.exceptions import StallOrCollisionDetectedError


MODELS = [
    ("eight_channel", 50),
    ("eight_channel", 1000),
    ("ninety_six", 200),
    ("ninety_six", 1000),
]


@pytest.mark.parametrize("stem,capacity", MODELS)
def test_protocol_preparation_and_system_dispense(
    stem: str, capacity: int, tmp_path: Path
) -> None:
    """Prepare both before/after pickup and before drop, and use system push-out."""
    module = importlib.import_module(
        f"hardware_testing.scripts.{stem}_rail_lifetime_test"
    )
    original_build = helpers_ot3.build_async_ot3_hardware_api
    original_prepare = module._prepare
    preparation: list[Any] = []
    dispense: list[Any] = []

    async def build(**kwargs: Any) -> Any:
        api = await original_build(**kwargs)
        original_plan = api._pipette_handler.plan_check_dispense

        def plan(mount: Any, volume: float, rate: float, **options: Any) -> Any:
            assert options == {"push_out": None, "is_full_dispense": True}
            instrument = api._pipette_handler.get_pipette(mount)
            assert instrument.current_volume == capacity
            spec = original_plan(mount, volume, rate, **options)
            dispense.append(spec)
            return spec

        api._pipette_handler.plan_check_dispense = plan
        return api

    async def prepare(api: Any, tolerance: float, motion: PlungerRecorder) -> None:
        instrument = api._pipette_handler.get_pipette(motion.mount)
        assert instrument.current_volume == 0
        preparation.append((motion.result["phase"], instrument.has_tip))
        await original_prepare(api, tolerance, motion)
        assert instrument.ready_to_aspirate == instrument.has_tip

    with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build), patch.object(
        module, "_prepare", prepare
    ):
        asyncio.run(module._main(_args(module, stem, capacity, tmp_path)))
    assert preparation == [("PickUp", False), ("Prepare", True), ("Eject", True)] * 3
    rows = _rows(next(tmp_path.rglob("plunger_moves.csv")))
    disp_rows = [row for row in rows if row["phase"] == "Dispense"]
    assert len(disp_rows) == len(dispense) == 3
    for row, spec in zip(disp_rows, dispense):
        assert float(row["target_mm"]) == spec.plunger_distance
        # Current native profiles include a push-out beyond bottom; drop prep
        # must return at aspirate speed, with conditional backlash takeup.
        assert spec.plunger_distance > spec.instr.plunger_positions.bottom
    drop_prep = [
        row for row in rows if row["phase"] == "Eject" and row["step"] == "BottomReturn"
    ]
    assert len(drop_prep) == 3
    takeup = [
        row
        for row in rows
        if row["phase"] == "Eject" and row["step"] == "BacklashTakeup"
    ]
    needs_takeup = (
        dispense[0].plunger_distance
        < dispense[0].instr.plunger_positions.bottom
        + dispense[0].instr.backlash_distance
    )
    assert len(takeup) == (3 if needs_takeup else 0)
    for row, spec in zip(drop_prep, dispense):
        expected_speed = spec.instr.aspirate_flow_rate / spec.instr.ul_per_mm(
            spec.instr.working_volume, "aspirate"
        )
        assert float(row["speed_mm_s"]) == pytest.approx(round(expected_speed, 6))
        assert float(row["target_mm"]) == spec.instr.plunger_positions.bottom


@pytest.mark.parametrize("capacity", [200, 1000])
@pytest.mark.parametrize("return_scale", [0.69, 0.71])
@pytest.mark.parametrize("connect_speed", [None, 10.0, 45.0])
def test_ninety_six_system_geometry_z_and_q_sequence(
    capacity: int, return_scale: float, connect_speed: float | None, tmp_path: Path
) -> None:
    """Use saved motion settings and native Q pickup/drop plans between Z moves."""
    from hardware_testing.scripts import ninety_six_rail_lifetime_test as module

    original = helpers_ot3.build_async_ot3_hardware_api
    config = build_config_ot3({})
    for load in (
        config.motion_settings.default_max_speed.high_throughput_1000,
        config.motion_settings.default_max_speed.high_throughput_200,
    ):
        load[OT3AxisKind.P] = 21.0
        load[OT3AxisKind.Z] = 37.0
    events: list[Any] = []
    captured: dict[str, Any] = {}
    plans: list[Any] = []

    async def build(**kwargs: Any) -> Any:
        assert kwargs["use_defaults"] is False
        api = await original(**kwargs)
        api._backend._present_axes = {Axis.Z_L, Axis.P_L}
        api._backend._motor_status.clear()
        instrument = api._pipette_handler.get_pipette(OT3Mount.LEFT)
        instrument._active_tip_settings = deepcopy(instrument.active_tip_settings)
        instrument.active_tip_settings.default_return_tip_height = return_scale
        instrument.aspirate_flow_rate = 111.0
        instrument.flow_acceleration = 234.0
        captured["pickup"] = api._pipette_handler.plan_ht_pick_up_tip(96)
        captured["drop"] = api._pipette_handler.plan_ht_drop_tip()
        original_move = api._backend.move
        original_q = api._tip_motor_action
        original_plan = api._pipette_handler.plan_check_aspirate

        async def move(
            origin: Any, target: Any, speed: float, *args: Any, **options: Any
        ) -> None:
            assert set(target) <= {Axis.Z_L, Axis.P_L}
            if Axis.Z_L in target:
                events.append(("Z", target[Axis.Z_L], speed))
            await original_move(origin, target, speed, *args, **options)

        async def q(mount: Any, moves: Any) -> None:
            events.append(("Q", moves))
            await original_q(mount, moves)

        def plan(mount: Any, volume: float, rate: float) -> Any:
            assert rate == 1
            spec = original_plan(mount, volume, rate)
            plans.append(spec)
            return spec

        api._backend.move = move
        api._tip_motor_action = q
        api._pipette_handler.plan_check_aspirate = plan
        return api

    with (
        patch.object(helpers_ot3, "load_ot3_config", return_value=config) as loader,
        patch.object(helpers_ot3, "build_async_ot3_hardware_api", build),
    ):
        args = _args(module, "ninety_six", capacity, tmp_path)
        args.connect_speed = connect_speed
        asyncio.run(module._main(args))
        loader.assert_called_once_with()
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    geometry = result["pickup_geometry"]
    assert geometry["adapter"] == "opentrons_flex_96_tiprack_adapter"
    assert geometry["support_height_mm"] == 11.0
    assert geometry["deck_top_mm"] == 110.0
    assert result["resolved_z_speed_mm_s"] == 37.0
    height = geometry["machine_z_mm"]
    connection = height - captured["pickup"].z_distance_to_tiprack
    liquid = geometry["safe_machine_z_mm"]
    return_height = geometry["eject_machine_z_mm"]
    assert liquid <= return_height < height < connection
    assert geometry["full_tip_clearance_required"] is False
    assert geometry["nozzle_above_rack_at_safe_height_mm"] >= 10
    assert geometry["tip_end_above_rack_at_safe_height_mm"] < 0
    if capacity == 1000:
        assert return_height == pytest.approx(
            122.486 if return_scale == 0.71 else 120.574
        )
        assert geometry["effective_tip_length_mm"] == pytest.approx(85.39)
        assert liquid == return_height
    # Native return-tip height is also the working height on the fixed fixture.
    per_cycle = [
        ("Z", height, 37.0),
        ("Z", connection, min(connect_speed or 37.0, 37.0)),
        ("Q", captured["pickup"].tip_action_moves),
        ("Z", liquid, 37.0),
    ]
    if liquid != return_height:
        per_cycle.append(("Z", return_height, 37.0))
    per_cycle.append(("Q", captured["drop"].tip_action_moves))
    if liquid != return_height:
        per_cycle.append(("Z", liquid, 37.0))
    assert events[0] == ("Z", liquid, 37.0)
    assert events[1:] == per_cycle * 3
    rows = _rows(run / "plunger_moves.csv")
    assert all(
        float(row["speed_mm_s"]) == 21.0 for row in rows if row["phase"] == "Prepare"
    )
    for row, spec in zip([r for r in rows if r["phase"] == "Aspirate"], plans):
        assert float(row["speed_mm_s"]) == spec.speed
        assert float(row["acceleration_mm_s2"]) == spec.acceleration
        assert float(row["run_current_setpoint_a"]) == spec.current
    samples = _rows(run / "samples.csv")
    assert all(
        float(row["z_motor_mm"]) == liquid
        for row in samples
        if row["phase"] == "Aspirate"
    )


@pytest.mark.parametrize(
    "invalid",
    ["missing_z", "stroke_out_of_bounds", "unsafe_height", "invalid_return_geometry"],
)
def test_ninety_six_rejects_invalid_fixture_before_home(
    invalid: str, tmp_path: Path
) -> None:
    """Do not home or move a missing lift or an invalid complete connection stroke."""
    from hardware_testing.scripts import ninety_six_rail_lifetime_test as module

    original = helpers_ot3.build_async_ot3_hardware_api
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        if invalid == "missing_z":
            api._backend._present_axes = {Axis.P_L}
        if invalid == "invalid_return_geometry":
            instrument = api._pipette_handler.get_pipette(OT3Mount.LEFT)
            instrument._versioned_tip_overlap_dictionary = {"v0": {"default": -1.0}}
        api.home = AsyncMock(wraps=api.home)
        api._backend.move = AsyncMock(wraps=api._backend.move)
        captured["api"] = api
        return api

    args = _args(module, "ninety_six", 1000, tmp_path)
    if invalid == "stroke_out_of_bounds":
        args.pickup_height = 10000.0
    if invalid == "unsafe_height":
        args.safe_height = 139.0
    with patch.object(
        helpers_ot3, "build_async_ot3_hardware_api", build
    ), pytest.raises((RuntimeError, ValueError)):
        asyncio.run(module._main(args))
    captured["api"].home.assert_not_awaited()
    captured["api"]._backend.move.assert_not_awaited()


@pytest.mark.parametrize("capacity", [50, 1000])
@pytest.mark.parametrize("left_present", [False, True])
def test_right_mount_cycles_never_move_or_home_left(
    capacity: int, left_present: bool, tmp_path: Path
) -> None:
    """Use right calibration, motion, feedback and sensor even with invalid left axes."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    original = helpers_ot3.build_async_ot3_hardware_api
    config = build_config_ot3({})
    original_offset = config.right_mount_offset
    config.right_mount_offset = (
        original_offset[0],
        original_offset[1],
        original_offset[2] + 5.0,
    )
    captured: dict[str, Any] = {}
    allowed = {Axis.Z_R, Axis.P_R}

    async def build(**kwargs: Any) -> Any:
        assert kwargs["pipette_right"] is not None and kwargs["pipette_left"] is None
        if left_present:
            kwargs["pipette_left"] = "p1000_multi_v3.4"
        api = await original(**kwargs)
        api._backend._present_axes = allowed | (
            {Axis.Z_L, Axis.P_L} if left_present else set()
        )
        api._backend._motor_status.clear()
        api._backend.move = AsyncMock(wraps=api._backend.move)
        api.home = AsyncMock(wraps=api.home)
        api.get_tip_presence_status = AsyncMock(wraps=api.get_tip_presence_status)
        captured["api"] = api
        return api

    args = _args(module, "eight_channel", capacity, tmp_path)
    args.mount = "right"
    with (
        patch.object(helpers_ot3, "load_ot3_config", return_value=config),
        patch.object(helpers_ot3, "build_async_ot3_hardware_api", build),
    ):
        asyncio.run(module._main(args))
    api = captured["api"]
    assert api.home.await_count == 1
    assert set(api.home.await_args.args[0]) == allowed
    assert all(
        set(call.args[0]) <= allowed and set(call.args[1]) <= allowed
        for call in api._backend.move.await_args_list
    )
    assert {
        axis for call in api._backend.move.await_args_list for axis in call.args[1]
    } == allowed
    assert api.get_tip_presence_status.await_count == 6
    assert all(
        call.args == (OT3Mount.RIGHT,)
        for call in api.get_tip_presence_status.await_args_list
    )
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    assert result["status"] == "completed" and result["completed_cycles"] == 3
    assert result["mount"] == result["parameters"]["mount"] == "right"
    assert result["z_axis"] == "Z_R" and result["plunger_axis"] == "P_R"
    assert "_right_progress-1_4" in run.name
    if capacity == 1000:
        assert result["pickup_geometry"]["machine_z_mm"] == pytest.approx(156.0)
    assert {row["axis"] for row in _rows(run / "plunger_moves.csv")} == {"P_R"}
    assert result["tip_checks"] == {"matched": 6, "mismatched": 0}


@pytest.mark.parametrize("missing", [Axis.Z_R, Axis.P_R])
def test_missing_right_axis_fails_before_any_motion(
    missing: Axis, tmp_path: Path
) -> None:
    """Never fall back to the left side if a right fixture motor is missing."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    original = helpers_ot3.build_async_ot3_hardware_api
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        api._backend._present_axes = {Axis.Z_R, Axis.P_R} - {missing}
        api.home = AsyncMock(wraps=api.home)
        api._backend.move = AsyncMock(wraps=api._backend.move)
        captured["api"] = api
        return api

    args = _args(module, "eight_channel", 1000, tmp_path)
    args.mount = "right"
    with patch.object(
        helpers_ot3, "build_async_ot3_hardware_api", build
    ), pytest.raises(RuntimeError, match=missing.name):
        asyncio.run(module._main(args))
    captured["api"].home.assert_not_awaited()
    captured["api"]._backend.move.assert_not_awaited()
    fault = json.loads(next(tmp_path.rglob("fault.json")).read_text())
    assert fault["mount"] == "right" and fault["plunger_axis"] == "P_R"


def test_right_plunger_fault_is_recorded_on_right(tmp_path: Path) -> None:
    """A right plunger failure keeps right feedback and stops without a left retry."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    original = helpers_ot3.build_async_ot3_hardware_api

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        original_move = api._backend.move

        async def move(origin: Any, target: Any, *args: Any, **options: Any) -> None:
            assert set(target) <= {Axis.Z_R, Axis.P_R}
            if Axis.P_R in target:
                raise StallOrCollisionDetectedError(detail={"node": "pipette_right"})
            await original_move(origin, target, *args, **options)

        api._backend.move = move
        return api

    args = _args(module, "eight_channel", 1000, tmp_path)
    args.mount = "right"
    with patch.object(
        helpers_ot3, "build_async_ot3_hardware_api", build
    ), pytest.raises(StallOrCollisionDetectedError):
        asyncio.run(module._main(args))
    run = next(tmp_path.iterdir())
    fault = json.loads((run / "fault.json").read_text())
    assert fault["mount"] == "right" and fault["plunger_axis"] == "P_R"
    assert fault["error_details"]["detail"]["node"] == "pipette_right"
    row = _rows(run / "plunger_moves.csv")[-1]
    assert row["axis"] == "P_R" and row["status"] == "FAIL"
    assert row["end_sample_available"] == "False" and row["last_known_motor_mm"] != ""


def test_right_fixture_rejects_attached_96_channel_before_homing(
    tmp_path: Path,
) -> None:
    """The native high-throughput home would add Q, so reject that configuration."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    original = helpers_ot3.build_async_ot3_hardware_api
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        kwargs["pipette_left"] = "p1000_96_v3.4"
        api = await original(**kwargs)
        api.home = AsyncMock(wraps=api.home)
        captured["api"] = api
        return api

    args = _args(module, "eight_channel", 1000, tmp_path)
    args.mount = "right"
    with patch.object(
        helpers_ot3, "build_async_ot3_hardware_api", build
    ), pytest.raises(ValueError, match="96-channel"):
        asyncio.run(module._main(args))
    captured["api"].home.assert_not_awaited()


@pytest.mark.parametrize("capacity", [50, 1000])
def test_eight_channel_uses_saved_system_and_pipette_settings(
    capacity: int, tmp_path: Path
) -> None:
    """Exercise nondefault system motion, pickup and aspiration settings."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    config = build_config_ot3({})
    config.motion_settings.default_max_speed.low_throughput[OT3AxisKind.P] = 23.0
    config.motion_settings.acceleration.low_throughput[OT3AxisKind.P] = 777.0
    original_build = helpers_ot3.build_async_ot3_hardware_api
    plans: list[Any] = []
    with ExitStack() as patches:
        loader = patches.enter_context(
            patch.object(helpers_ot3, "load_ot3_config", return_value=config)
        )
        pickup_moves = patches.enter_context(
            patch.object(module, "_move_z", AsyncMock(wraps=module._move_z))
        )
        captured: dict[str, Any] = {}

        async def build(**kwargs: Any) -> Any:
            assert kwargs["use_defaults"] is False
            api = await original_build(**kwargs)
            assert api.config is config
            instrument = api._pipette_handler.get_pipette(OT3Mount.LEFT)
            instrument.aspirate_flow_rate = 123.0
            instrument.flow_acceleration = 456.0
            patches.enter_context(
                patch.object(
                    instrument, "get_pick_up_speed_by_configuration", return_value=7.3
                )
            )
            patches.enter_context(
                patch.object(
                    instrument,
                    "get_pick_up_distance_by_configuration",
                    return_value=2.4,
                )
            )
            patches.enter_context(
                patch.object(
                    instrument,
                    "get_pick_up_current_by_configuration",
                    return_value=0.31,
                )
            )
            captured["currents"] = patches.enter_context(
                patch.object(
                    api._backend, "motor_current", wraps=api._backend.motor_current
                )
            )
            original_plan = api._pipette_handler.plan_check_aspirate

            def plan(mount: Any, volume: float, rate: float) -> Any:
                assert rate == 1
                assert instrument.aspirate_flow_rate == 123.0
                spec = original_plan(mount, volume, rate)
                plans.append(spec)
                return spec

            patches.enter_context(
                patch.object(api._pipette_handler, "plan_check_aspirate", plan)
            )
            return api

        patches.enter_context(
            patch.object(helpers_ot3, "build_async_ot3_hardware_api", build)
        )
        args = _args(module, "eight_channel", capacity, tmp_path)
        args.z_speed = 3.0
        asyncio.run(module._main(args))
        loader.assert_called_once_with()
        presses = [
            call
            for call in pickup_moves.await_args_list
            if call.kwargs.get("expect_stalls")
        ]
        assert presses and all(call.args[2] == 7.3 for call in presses)
        assert any(
            call.kwargs.get("run_currents") == {Axis.Z_L: 0.31}
            for call in captured["currents"].call_args_list
        )
    run = next(tmp_path.iterdir())
    moves = _rows(run / "plunger_moves.csv")
    preparation = [row for row in moves if row["phase"] == "Prepare"]
    assert all(float(row["speed_mm_s"]) == 23.0 for row in preparation)
    assert all(float(row["acceleration_mm_s2"]) == 777.0 for row in preparation)
    aspiration = [row for row in moves if row["phase"] == "Aspirate"]
    assert len(aspiration) == len(plans) == 3
    for row, spec in zip(aspiration, plans):
        assert float(row["speed_mm_s"]) == spec.speed
        assert float(row["acceleration_mm_s2"]) == spec.acceleration
        assert float(row["run_current_setpoint_a"]) == spec.current
        assert float(row["target_mm"]) == spec.plunger_distance


def _args(module: Any, stem: str, capacity: int, path: Path) -> Any:
    argv = [
        "--simulate",
        "--progress",
        "1_4",
        "--check-tip",
        "--cycles",
        "3",
        "--pipette",
        str(capacity),
        "--output-dir",
        str(path),
    ]
    return module._parser().parse_args(argv)


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open() as source:
        return list(csv.DictReader(source))


@pytest.mark.parametrize("stem,capacity", MODELS)
def test_full_volume_reports_without_other_fixture_axes(
    stem: str, capacity: int, tmp_path: Path
) -> None:
    """Preserve fixture motion scope and account for every submove at full volume."""
    module = importlib.import_module(
        f"hardware_testing.scripts.{stem}_rail_lifetime_test"
    )
    original = helpers_ot3.build_async_ot3_hardware_api
    allowed = {Axis.P_L, Axis.Z_L}
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        api._backend._present_axes = allowed.copy()
        api._backend._motor_status.clear()
        api.current_position_ot3 = AsyncMock(
            side_effect=AssertionError("robot positioning used")
        )
        api.move_to = AsyncMock(side_effect=AssertionError("robot positioning used"))
        api._backend.move = AsyncMock(wraps=api._backend.move)
        captured["api"] = api
        return api

    with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build):
        asyncio.run(module._main(_args(module, stem, capacity, tmp_path)))
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    assert result["status"] == "completed"
    assert result["completed_cycles"] == 3
    assert result["parameters"]["volume"] == capacity
    if stem == "eight_channel":
        geometry = result["pickup_geometry"]
        assert result["parameters"]["z_lift_every"] == 0
        assert geometry["full_clearance_at_liquid_height"] is False
        assert result.get("full_z_lifts", 0) == 0
        assert geometry["source"] == "system_geometry_standard_deck_plane"
        assert geometry["deck_top_mm"] == 99.0
        if capacity == 1000:
            assert geometry["machine_z_mm"] == pytest.approx(151.0)
    assert result["progress"] == result["parameters"]["progress"] == "1_4"
    assert run.name.endswith("_progress-1_4")
    assert not (run / "fault.json").exists()
    moves = _rows(run / "plunger_moves.csv")
    expected_steps = 9 if stem == "eight_channel" else 8 if capacity == 200 else 7
    assert len(moves) == 3 * expected_steps
    assert {row["axis"] for row in moves} == {"P_L"}
    assert all(row["status"] in {"OK", "SKIPPED"} for row in moves)
    assert all(
        float(row["speed_mm_s"]) > 0 and float(row["run_current_setpoint_a"]) > 0
        for row in moves
    )
    assert all(float(row["acceleration_mm_s2"]) > 0 for row in moves)
    assert all(row["end_sample_available"] == "True" for row in moves)
    assert all(
        set(call.args[1]) <= allowed
        for call in captured["api"]._backend.move.await_args_list
    )
    observed = sum(
        abs(float(row["end_encoder_mm"]) - float(row["start_encoder_mm"]))
        for row in moves
        if row["move_issued"] == "True"
    )
    assert result["plunger_motion"]["observed_encoder_travel_mm"] == pytest.approx(
        observed
    )
    assert result["plunger_motion"]["commanded_travel_mm"] == pytest.approx(
        sum(float(row["commanded_travel_mm"]) for row in moves)
    )
    assert result["plunger_motion"]["moves_without_valid_travel_feedback"] == 0
    aspirations = [row for row in moves if row["phase"] == "Aspirate"]
    assert all(float(row["baseline_encoder_delta_mm"]) == 0 for row in aspirations)
    assert all(row["baseline_duration_delta_s"] != "" for row in aspirations)
    samples = _rows(run / "samples.csv")
    assert len(samples) == 18
    geometry = result["pickup_geometry"]
    safe = geometry["safe_machine_z_mm"]
    returned = geometry["eject_machine_z_mm"]
    assert geometry["eject_height_source"] == "system_return_tip"
    assert safe <= returned < geometry["machine_z_mm"]
    # The tip ends are inserted into the wells; the nozzles stay above the rack.
    insertion = (
        returned + geometry["effective_tip_length_mm"] - geometry["machine_z_mm"]
    )
    assert insertion == pytest.approx(
        geometry["rack_tip_length_mm"] * geometry["return_tip_length_scale"]
    )
    if capacity == 1000 and stem == "eight_channel":
        assert returned == pytest.approx(143.462)
    if stem == "eight_channel":
        assert (
            safe + geometry["full_tip_length_mm"] + result["parameters"]["clearance"]
            <= geometry["machine_z_mm"] + 1e-6
        )
    else:
        assert safe + result["parameters"]["clearance"] <= geometry["machine_z_mm"]
        assert geometry["full_tip_clearance_required"] is False
    for row in samples:
        if row["phase"] in {
            "PickUp",
            "Prepare",
            "Aspirate",
            "Dispense",
            "Park",
        }:
            assert float(row["z_motor_mm"]) == pytest.approx(
                geometry["parking_machine_z_mm"]
                if row["phase"] == "Park"
                else geometry["liquid_machine_z_mm"]
            )
        elif row["phase"] == "Eject":
            assert float(row["z_motor_mm"]) == pytest.approx(returned)
    assert [row["phase"] for row in samples] == [
        "PickUp",
        "Prepare",
        "Aspirate",
        "Dispense",
        "Eject",
        "Park",
    ] * 3
    assert all(row["plunger_sample_source"] == "fresh_phase_end" for row in samples)
    assert all(
        float(row["volume_ul"]) == capacity
        for row in samples
        if row["phase"] == "Aspirate"
    )
    if stem == "eight_channel":
        assert result["parameters"]["z_speed"] is None
        assert result["resolved_z_speed_mm_s"] == 100.0
        z_speeds = [
            call.args[2]
            for call in captured["api"]._backend.move.await_args_list
            if set(call.args[1]) == {Axis.Z_L}
        ]
        assert 100.0 in z_speeds


@pytest.mark.parametrize("stem", ["eight_channel", "ninety_six"])
@pytest.mark.parametrize("sensor", ["ABSENT", "PRESENT", "READ_ERROR", "DISABLED"])
def test_tip_checks_warn_without_failing_motion(
    stem: str, sensor: str, tmp_path: Path
) -> None:
    """Continue on sensor mismatch while retaining hardware read error handling."""
    module = importlib.import_module(
        f"hardware_testing.scripts.{stem}_rail_lifetime_test"
    )
    original = helpers_ot3.build_async_ot3_hardware_api
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original(**kwargs)
        status = (
            AsyncMock(side_effect=RuntimeError("sensor communication failed"))
            if sensor == "READ_ERROR"
            else AsyncMock(
                return_value=TipStateType.PRESENT
                if sensor == "PRESENT"
                else TipStateType.ABSENT
            )
        )
        api.get_tip_presence_status = status
        api.verify_tip_presence = AsyncMock(
            side_effect=AssertionError("asserting tip check used")
        )
        captured["status"] = status
        return api

    args = _args(module, stem, 1000, tmp_path)
    # This test isolates optional aging reads. QC has a separate mandatory precheck.
    if stem == "ninety_six":
        args.skip_current_test = True
    args.check_tip = sensor != "DISABLED"
    with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build):
        if sensor == "READ_ERROR":
            with pytest.raises(RuntimeError, match="sensor communication"):
                asyncio.run(module._main(args))
        else:
            asyncio.run(module._main(args))
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    rows = _rows(run / "samples.csv")
    if sensor == "READ_ERROR":
        assert result["status"] == "failed"
        assert (run / "fault.json").exists()
        return
    assert result["status"] == "completed" and result["completed_cycles"] == 3
    assert not (run / "fault.json").exists()
    if sensor == "DISABLED":
        captured["status"].assert_not_awaited()
        assert result["tip_checks"] == {"matched": 0, "mismatched": 0}
        assert all(row["tip_check_result"] == "NOT_CHECKED" for row in rows)
        return
    assert captured["status"].await_count == 6
    assert result["tip_checks"] == {"matched": 3, "mismatched": 3}
    warnings = [row for row in rows if row["status"] == "WARN"]
    assert len(warnings) == 3
    expected_phase = "PickUp" if sensor == "ABSENT" else "Eject"
    assert all(
        row["phase"] == expected_phase
        and row["tip_check_result"] == "MISMATCH"
        and row["tip_actual"] == sensor
        for row in warnings
    )
    assert not any(row["status"] == "FAIL" for row in rows)


@pytest.mark.parametrize(
    "stem,failure",
    [
        (stem, failure)
        for stem in ("eight_channel", "ninety_six")
        for failure in ("timeout", "invalid_encoder")
    ]
    + [("eight_channel", "position"), ("eight_channel", "driver")],
)
def test_fault_preserves_feedback_and_stops_at_first_failed_cycle(
    stem: str, failure: str, tmp_path: Path
) -> None:
    """Keep measured errors or explicitly stale data without extra fault-time reads."""
    module = importlib.import_module(
        f"hardware_testing.scripts.{stem}_rail_lifetime_test"
    )
    original_build = helpers_ot3.build_async_ot3_hardware_api
    original_liquid = module._liquid
    captured: dict[str, Any] = {}

    async def build(**kwargs: Any) -> Any:
        api = await original_build(**kwargs)
        original_refresh = api.refresh_positions

        async def refresh(*args: Any, **kwargs: Any) -> None:
            assert not captured.get(
                "motion_failed"
            ), "Additional position read after motion fault"
            await original_refresh(*args, **kwargs)

        api.refresh_positions = refresh
        api.halt = AsyncMock(wraps=api.halt)
        captured["api"] = api
        return api

    async def liquid(
        api: Any, spec: Any, tolerance: float, motion: PlungerRecorder
    ) -> None:
        if (
            motion.result["attempted_cycles"] != 2
            or motion.result["phase"] != "Aspirate"
        ):
            await original_liquid(api, spec, tolerance, motion)
            return
        original_move = api._backend.move
        original_encoder = api._backend.update_encoder_position
        original_valid = api.encoder_status_ok
        moved = False

        async def move(*args: Any, **kwargs: Any) -> None:
            nonlocal moved
            if failure == "driver":
                raise StallOrCollisionDetectedError(
                    detail={"node": "pipette_left", "firmware_error": "injected-stall"}
                )
            if failure == "timeout":
                await asyncio.Event().wait()
            await original_move(*args, **kwargs)
            moved = True

        async def encoder() -> dict[Axis, float]:
            positions = dict(await original_encoder())
            if moved and failure == "position":
                positions[Axis.P_L] += 1.0
            return positions

        def valid(axis: Axis) -> bool:
            return (
                False
                if moved and failure == "invalid_encoder" and axis == Axis.P_L
                else original_valid(axis)
            )

        with (
            patch.object(api._backend, "move", move),
            patch.object(api._backend, "update_encoder_position", encoder),
            patch.object(api, "encoder_status_ok", valid),
            patch.object(
                api, "refresh_positions", AsyncMock(wraps=api.refresh_positions)
            ) as reads,
        ):
            try:
                await original_liquid(api, spec, tolerance, motion)
            finally:
                captured["fault_reads"] = reads.await_count
                captured["motion_failed"] = True

    args = _args(module, stem, 1000, tmp_path)
    args.action_timeout = 1.0
    with (
        patch.object(helpers_ot3, "build_async_ot3_hardware_api", build),
        patch.object(module, "_liquid", liquid),
        pytest.raises((RuntimeError, StallOrCollisionDetectedError, TimeoutError)),
    ):
        asyncio.run(module._main(args))
    run = next(tmp_path.iterdir())
    result = json.loads((run / "summary.json").read_text())
    fault = json.loads((run / "fault.json").read_text())
    assert result["status"] == "failed"
    assert result["completed_cycles"] == 1 and result["attempted_cycles"] == 2
    assert fault["phase"] == "Aspirate" and fault["cycle"] == 2
    assert fault["traceback"]
    captured["api"].halt.assert_awaited_once()
    row = _rows(run / "plunger_moves.csv")[-1]
    assert row["phase"] == "Aspirate" and row["status"] == "FAIL"
    assert row["last_known_motor_mm"] != ""
    assert row["move_duration_s"] != ""
    sample = _rows(run / "samples.csv")[-1]
    assert (
        sample["status"] == "FAIL" and sample["plunger_sample_source"] == "last_known"
    )
    if failure in {"position", "invalid_encoder"}:
        assert row["end_sample_available"] == "True"
        assert row["end_encoder_mm"] != ""
        assert captured["fault_reads"] == 2
        if failure == "position":
            assert float(row["end_error_mm"]) == pytest.approx(-1)
            assert float(row["end_max_position_error_mm"]) == pytest.approx(1)
        else:
            assert row["end_encoder_valid"] == "False"
            assert result["plunger_motion"]["moves_without_valid_travel_feedback"] == 1
    else:
        assert row["end_sample_available"] == "False"
        assert row["end_encoder_mm"] == ""
        assert result["plunger_motion"]["moves_without_valid_travel_feedback"] == 1
        assert captured["fault_reads"] == 1
        if failure == "driver":
            assert fault["error_details"]["code"] == "2003"
            assert (
                fault["error_details"]["detail"]["firmware_error"] == "injected-stall"
            )
        else:
            assert fault["error_details"]["type"] == "TimeoutError"
            assert json.loads(row["error_details_json"])["type"] == "CancelledError"


def test_ninety_six_aging_continues_with_position_error(tmp_path: Path) -> None:
    """Valid encoder offsets on Z and P warn throughout three full cycles."""
    from hardware_testing.scripts import ninety_six_rail_lifetime_test as module

    original_build = helpers_ot3.build_async_ot3_hardware_api

    async def build(**kwargs: Any) -> Any:
        api = await original_build(**kwargs)
        read_encoder = api._backend.update_encoder_position

        async def encoder() -> dict[Axis, float]:
            assert not api.hardware_feature_flags.stall_detection_enabled
            positions = dict(await read_encoder())
            positions[Axis.Z_L] += 1
            positions[Axis.P_L] += 1
            return positions

        api._backend.update_encoder_position = encoder
        return api

    args = _args(module, "ninety_six", 1000, tmp_path)
    args.skip_current_test = True
    with patch.object(helpers_ot3, "build_async_ot3_hardware_api", build):
        asyncio.run(module._main(args))
    run = next(tmp_path.iterdir())
    summary = json.loads((run / "summary.json").read_text())
    assert summary["completed_cycles"] == 3
    assert summary["fault_count"] == 0
    assert all(row["status"] == "WARN" for row in _rows(run / "plunger_moves.csv"))


def test_pickup_height_uses_offsets_and_rejects_unknown_xy_for_tilt(
    tmp_path: Path,
) -> None:
    """Resolve geometry without moving, honoring nozzle offsets and manual override."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    async def run() -> None:
        api = await helpers_ot3.build_async_ot3_hardware_api(
            is_simulating=True, pipette_left="p1000_multi_v3.4", use_defaults=True
        )
        try:
            nozzle = api.critical_point_for(OT3Mount.LEFT)
            with patch.object(api._backend, "move", AsyncMock()) as move:
                args = _args(module, "eight_channel", 1000, tmp_path)
                original = module._resolve_pickup_height(api, args)["machine_z_mm"]
                with patch.object(
                    api,
                    "critical_point_for",
                    return_value=Point(nozzle.x, nozzle.y, nozzle.z + 0.6),
                ):
                    args.pickup_height = None
                    adjusted = module._resolve_pickup_height(api, args)["machine_z_mm"]
                    assert adjusted == pytest.approx(original + 0.6)
                api._robot_calibration = deepcopy(api._robot_calibration)
                api._robot_calibration.deck_calibration.attitude[2][0] = 0.01
                args.pickup_height = None
                with pytest.raises(ValueError, match="known X/Y"):
                    module._resolve_pickup_height(api, args)
                args.pickup_height = 123.0
                args.safe_height = None
                geometry = module._resolve_pickup_height(api, args)
                assert geometry["source"] == "explicit_machine_height"
                assert geometry["machine_z_mm"] == 123.0
                assert geometry["safe_machine_z_mm"] + geometry[
                    "full_tip_length_mm"
                ] + args.clearance == pytest.approx(123.0)
                move.assert_not_awaited()
        finally:
            await api.clean_up()

    asyncio.run(run())


def test_stationary_plunger_is_not_counted_as_travel(tmp_path: Path) -> None:
    """A no-op must not inflate motion counts, reference timing, or lifetime travel."""

    async def run() -> None:
        api = await helpers_ot3.build_async_ot3_hardware_api(
            is_simulating=True, pipette_left="p1000_multi_v3.4"
        )
        result: dict[str, Any] = {"attempted_cycles": 1, "phase": "Prepare"}
        try:
            await api.home([Axis.P_L])
            target = (await api._backend.update_position())[Axis.P_L]
            with PlungerRecorder(tmp_path, time.monotonic(), result) as motion:
                with patch.object(
                    api._backend, "move", AsyncMock(wraps=api._backend.move)
                ) as move:
                    await motion.move(api, target, 10, 0.5, -100, 100, 1, 100, "NoOp")
                    move.assert_not_awaited()
                assert motion.stats["commanded_travel_mm"] == 0
                assert motion.stats["observed_encoder_travel_mm"] == 0
                assert "reference" not in motion.stats["steps"]["Prepare/NoOp"]
        finally:
            await api.clean_up()

    asyncio.run(run())
    assert _rows(tmp_path / "plunger_moves.csv")[0]["status"] == "SKIPPED"


@pytest.mark.parametrize("mount", [OT3Mount.LEFT, OT3Mount.RIGHT])
@pytest.mark.parametrize(
    "case",
    [
        "contact",
        "normal",
        "encoder_invalid",
        "nonfinite",
        "outside",
        "budget",
        "persistent",
        "outside_press",
        "no_contact",
    ],
)
def test_z_contact_resync_is_bounded_and_preserves_fault_evidence(
    mount: OT3Mount, case: str
) -> None:
    """Only expected contact with valid feedback may synchronize position once."""
    axis = Axis.by_mount(mount)
    valid = False
    encoder = (
        float("nan") if case == "nonfinite" else 301.0 if case == "outside" else 155.0
    )

    def assert_motor(axes: list[Axis]) -> None:
        assert axes == [axis]
        if not valid:
            raise RuntimeError("motor invalid")

    async def synchronize(axes: list[Axis]) -> None:
        nonlocal valid
        assert axes == [axis]
        valid = case != "persistent"

    api = SimpleNamespace(
        refresh_positions=AsyncMock(),
        motor_status_ok=lambda _: valid,
        encoder_status_ok=lambda _: case != "encoder_invalid",
        _assert_motor_ok=assert_motor,
        _update_position_estimation=AsyncMock(side_effect=synchronize),
        _backend=SimpleNamespace(
            axis_bounds={axis: (0, 300)},
            update_position=AsyncMock(
                side_effect=lambda: {axis: encoder if valid else 158.0}
            ),
            update_encoder_position=AsyncMock(return_value={axis: encoder}),
            move=AsyncMock(),
        ),
    )
    evidence: dict[str, Any] = {
        "z_contact_resync_count": 3 if case == "budget" else 0,
        "last_z_move": {
            "expected_contact": case != "no_contact",
            "issued": True,
            "start_motor_mm": 140,
            "target_mm": 150 if case == "outside_press" else 160,
            "tolerance_mm": 0.5,
        },
    }
    if case == "contact":
        motor, enc = asyncio.run(
            z_position(api, mount, evidence=evidence, allow_contact_resync=True)
        )
        assert motor == enc == 155
        assert evidence["z_contact_resync_count"] == 1
        assert evidence["last_z_contact_resync"]["motor_valid"] is False
        assert evidence["last_z_position"]["motor_valid"] is True
    else:
        with pytest.raises(RuntimeError):
            asyncio.run(
                z_position(
                    api, mount, evidence=evidence, allow_contact_resync=case != "normal"
                )
            )
    assert api._update_position_estimation.await_count == int(
        case in {"contact", "persistent"}
    )
    api._backend.move.assert_not_awaited()
    assert evidence["last_z_position"]["axis"] == axis.name


@pytest.mark.parametrize("capacity", [50, 1000])
@pytest.mark.parametrize("interval", [0, 1, 2])
def test_eight_channel_periodic_full_lift_only_after_tip_ejection(
    capacity: int, interval: int, tmp_path: Path
) -> None:
    """Compact cycles stay near the rack; periodic full lifts carry no tips or liquid."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    original_pickup, original_park = module._pickup, module._park
    pickups, parks = [], []

    async def pickup(api: Any, args: Any, motion: Any) -> None:
        await original_pickup(api, args, motion)
        position = (await api._backend.update_position())[Axis.by_mount(motion.mount)]
        pickups.append((position, args.work_height, args.safe_height))

    async def park(api: Any, args: Any, motion: Any) -> None:
        pipette = api._pipette_handler.get_pipette(motion.mount)
        assert not pipette.has_tip
        assert pipette.current_volume == 0
        await original_park(api, args, motion)
        position = (await api._backend.update_position())[Axis.by_mount(motion.mount)]
        parks.append((position, motion.result["last_park_full_lift"]))

    args = _args(module, "eight_channel", capacity, tmp_path)
    args.z_lift_every = interval
    with patch.object(module, "_pickup", pickup), patch.object(module, "_park", park):
        asyncio.run(module._main(args))
    assert len(pickups) == len(parks) == 3
    for cycle, ((actual, work, full), (parked, lifted)) in enumerate(
        zip(pickups, parks), 1
    ):
        assert actual == pytest.approx(work)
        expected_lift = interval > 0 and cycle % interval == 0
        assert lifted is expected_lift
        assert parked == pytest.approx(full if expected_lift else work)
        if interval == 1:
            assert work == full
        else:
            assert work > full
    summary = json.loads(next(tmp_path.rglob("summary.json")).read_text())
    assert summary["status"] == "completed"
    assert (
        summary["full_z_lifts"] == 3 // interval
        if interval
        else summary.get("full_z_lifts", 0) == 0
    )
    assert summary["pickup_geometry"]["z_lift_every_cycles"] == interval


def test_eight_channel_rejects_negative_lift_interval() -> None:
    """Invalid lift counts fail before any connection or movement."""
    from hardware_testing.scripts import eight_channel_rail_lifetime_test as module

    args = module._parser().parse_args(["--z-lift-every", "-1"])
    with pytest.raises(ValueError, match="z-lift-every"):
        module._validate(args)
