"""Current-setpoint motion checks for a stationary, empty 96-channel fixture."""

import argparse
import asyncio
import csv
import math
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from opentrons.hardware_control.backends.ot3simulator import OT3Simulator
from opentrons.hardware_control.backends.types import HWStopCondition
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, OT3Mount, TipStateType

from hardware_testing.scripts.rail_lifetime_data import plunger_position, save_json
from hardware_testing.scripts.rail_lifetime_recovery import record_exit
from . import test_jaws, test_plunger

# A controller-position consistency check only. Q has no independent encoder
# or separate left/right endstop readings in the OT3 backend.
Q_POSITION_TOLERANCE_MM = 0.1
PLAN = [
    (axis, current, speed)
    for axis, matrix in (
        (Axis.P_L, test_plunger.CURRENTS_SPEEDS),
        (Axis.Q, test_jaws.CURRENTS_SPEEDS),
    )
    for current in sorted(matrix, reverse=True)
    for speed in sorted(matrix[current])
]
FIELDS = [
    "utc_time",
    "axis",
    "run_current_setpoint_a",
    "speed_mm_s",
    "home_motor_mm",
    "home_encoder_mm",
    "retracted_motor_mm",
    "out_target_mm",
    "out_motor_mm",
    "out_encoder_mm",
    "return_target_mm",
    "return_motor_mm",
    "return_encoder_mm",
    "max_error_mm",
    "step",
    "motion_result",
    "error",
]


@asynccontextmanager
async def _settings(
    api: OT3API, axis: Axis, current: float, speed: float
) -> AsyncIterator[None]:
    """Allow the requested QC speed even above the normal motion profile."""
    # ByGantryLoad.__getitem__ returns a copy, so edit the live profile.
    limits = getattr(
        api.config.motion_settings.default_max_speed, api.gantry_load.value
    )
    kind = Axis.to_kind(axis)
    original = limits[kind]
    async with api.restore_system_constrants():
        try:
            limits[kind] = speed
            api._backend.update_constraints_for_gantry_load(api.gantry_load)
            async with api._backend.motor_current(run_currents={axis: current}):
                yield
        finally:
            limits[kind] = original


def _check(
    row: dict[str, Any],
    step: str,
    target: float,
    motor: float | None,
    encoder: float | None = None,
) -> float:
    row[f"{step}_motor_mm"] = motor
    if motor is None or not math.isfinite(motor):
        raise RuntimeError(f"Missing or invalid {step} motor position")
    error = abs(motor - target)
    tolerance = Q_POSITION_TOLERANCE_MM
    if encoder is not None:
        row[f"{step}_encoder_mm"] = encoder
        error = max(error, abs(encoder - motor), abs(encoder - target))
        tolerance = test_plunger.PLUNGER_MAX_SKIP_MM
    row["max_error_mm"] = max(row.get("max_error_mm", 0), error)
    if error >= tolerance:
        raise RuntimeError(f"{step} position error {error:.6f} mm >= {tolerance} mm")
    return motor


async def _plunger(api: OT3API, row: dict[str, Any]) -> None:
    axis = Axis.P_L
    pipette = api._pipette_handler.get_pipette(OT3Mount.LEFT)
    end = pipette.plunger_positions.blow_out
    low, high = api._backend.axis_bounds[axis]
    if not low <= 0 < end <= high:
        raise ValueError(f"Invalid plunger stroke to {end} mm")
    row["step"] = "home"
    home_current = pipette.config.plunger_homing_configurations.current
    async with api._backend.motor_current(run_currents={axis: home_current}):
        await api._backend.home([axis], api.gantry_load)
    if isinstance(api._backend, OT3Simulator):
        # Simulator.home resets only the motor, leaving the previous encoder value.
        api._backend._encoder_position[axis] = api._backend.home_position()[axis]
    motor = _check(row, "home", 0, *await plunger_position(api))
    speed = row["speed_mm_s"]
    async with _settings(api, axis, row["run_current_setpoint_a"], speed):
        for step, target in (("out", end), ("return", 0.0)):
            row["step"] = step
            row[f"{step}_target_mm"] = target
            await api._backend.move(
                {axis: motor}, {axis: target}, speed, HWStopCondition.none
            )
            motor = _check(row, step, target, *await plunger_position(api))


async def _jaws(api: OT3API, row: dict[str, Any]) -> None:
    backend = api._backend
    retract = test_jaws.RETRACT_MM
    end = retract + test_jaws.MAX_TRAVEL
    low, high = backend.axis_bounds[Axis.Q]
    if not low <= 0 < retract < end <= high:
        raise ValueError(f"Invalid Q stroke to {end} mm")
    row["step"] = "home"
    await backend.home_tip_motors(distance=50, velocity=5, back_off=False)
    # Simulator.home_tip_motors is a no-op.
    origin = 0.0 if isinstance(backend, OT3Simulator) else backend.gear_motor_position
    motor = _check(row, "home", 0, origin)
    speed = row["speed_mm_s"]
    row["step"] = "retracted"
    await backend.tip_action(motor, [(retract, speed)])
    motor = _check(row, "retracted", retract, backend.gear_motor_position)
    async with _settings(api, Axis.Q, row["run_current_setpoint_a"], speed):
        for step, target in (("out", end), ("return", retract)):
            row["step"] = step
            row[f"{step}_target_mm"] = target
            # Simulator adds distances, while OT3Controller plans absolute targets.
            command = target - motor if isinstance(backend, OT3Simulator) else target
            await backend.tip_action(motor, [(command, speed)])
            motor = _check(row, step, target, backend.gear_motor_position)
    row["step"] = "rehome"
    await backend.home_tip_motors(distance=50, velocity=5, back_off=True)


async def run_current_test(
    api: OT3API, directory: Path, args: argparse.Namespace
) -> None:
    """Fail closed on missing feedback, leaving completed lifetime data untouched."""
    directory.mkdir()
    summary = directory / "current_summary.json"
    print(f"Current test results: {directory}", flush=True)
    pipette = api._pipette_handler.get_pipette(OT3Mount.LEFT)
    result: dict[str, Any] = {
        "status": "running",
        "motion_result": "PENDING",
        "phase": "Precheck",
        "pipette_sn": pipette.pipette_id,
        "pipette": args.pipette,
        "fixture_id": args.fixture_id,
        "progress": args.progress,
        "simulate": api.is_simulator,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "planned_trials": len(PLAN),
        "passed_trials": 0,
        "current_source": "run_current_setpoint_a",
        "q_feedback": "controller_motor_position_only",
        "q_endstop_leds": "NOT_VERIFIED",
        "plunger_tolerance_mm": test_plunger.PLUNGER_MAX_SKIP_MM,
        "q_tolerance_mm": Q_POSITION_TOLERANCE_MM,
    }
    save_json(summary, result)
    try:
        with (directory / "current_results.csv").open(
            "w", newline="", encoding="utf-8"
        ) as output:
            writer = csv.DictWriter(output, FIELDS)
            writer.writeheader()
            output.flush()
            if pipette.has_tip or pipette.current_volume != 0:
                raise RuntimeError(
                    "Current test requires empty nozzles and zero volume"
                )
            tip = await asyncio.wait_for(
                api.get_tip_presence_status(OT3Mount.LEFT), args.action_timeout
            )
            result["tip_state"] = tip.name
            if tip != TipStateType.ABSENT:
                raise RuntimeError(
                    f"Expected no tip before current test, got {tip.name}"
                )
            for axis, current, speed in PLAN:
                row: dict[str, Any] = {
                    "utc_time": datetime.now(timezone.utc).isoformat(),
                    "axis": axis.name,
                    "run_current_setpoint_a": current,
                    "speed_mm_s": speed,
                    "motion_result": "FAIL",
                }
                result["phase"] = f"{axis.name} {current} A {speed} mm/s"
                print(f"Current test: {result['phase']}", flush=True)
                save_json(summary, result)
                try:
                    async with api._motion_lock:
                        test = _plunger if axis == Axis.P_L else _jaws
                        await asyncio.wait_for(test(api, row), args.action_timeout)
                except BaseException as exc:
                    row["error"] = f"{type(exc).__name__}: {exc}"
                    result["failed_step"] = row.get("step")
                    raise
                else:
                    row["motion_result"] = "PASS"
                    result["passed_trials"] += 1
                finally:
                    writer.writerow(row)
                    output.flush()
        result.update(status="completed", phase="Done", motion_result="PASS")
        print("Current motion tests passed. Q endstop LEDs not verified.", flush=True)
    except BaseException as exc:
        error = await record_exit(api, None, result, exc)
        result["motion_result"] = (
            "INTERRUPTED" if result["status"] == "interrupted" else "FAIL"
        )
        raise error
    finally:
        result["finished_utc"] = datetime.now(timezone.utc).isoformat()
        save_json(summary, result)
