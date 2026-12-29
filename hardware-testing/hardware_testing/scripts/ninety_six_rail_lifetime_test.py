"""Age a fixed 96-channel fixture using tip pickup and aspiration cycles.

Each cycle: pre-pick plunger positioning -> approach/connect/Q pickup ->
Z retract to return-tip height -> post-pick aspirate preparation -> aspirate -> system full dispense
-> pre-drop plunger positioning -> return to rack -> Q eject -> retract/park. Only Z_L, P_L and the internal Q mechanism
are used; X/Y and other mount axes are never moved or homed.

Default pickup height is calculated from the official Flex tiprack on the
standard 96-channel tiprack adapter at the OT-3 deck-height plane. Override
--pickup-height for other fixture geometry (machine mm down from home).
The fixture supplies liquid at the system return-tip height. Attached tips may
remain inside their aligned rack wells; full tip clearance is not required.
The same position is used for liquid handling, ejection and parking by default.
An explicit --safe-height changes liquid/parking height, not return-tip geometry.
There is no XY movement to a reservoir.
Loads saved system settings; Q and liquid motions use native pipette plans.
--z-speed defaults to the system Z speed; --rate defaults to 1 (unscaled).

Aspirate volume is per channel and defaults to the selected pipette's maximum
capacity. Liquid is only aspirated if the fixture puts
liquid at the tips; motion completion alone does not verify liquid transfer.
Use --check-tip to record physical tip attachment/removal with the tip sensor;
state mismatches warn and continue. During aging, stall detection is disabled
and valid Z/plunger feedback outside the position tolerance warns and continues.
On hardware, optional sampling timeouts warn and continue by default. Known
plunger faults trigger bounded recovery; uncertain motion faults pause for review.
Repeated pickup requires the rack to remain aligned with all nozzles.

After successful aging, run unattended P_L and Q current-setpoint checks.
Use --current-test-only on a parked, empty fixture to run them separately.

Simulation example::

    python -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
        --pipette 1000 --cycles 10 --simulate
"""

import argparse
import asyncio
import csv
import json
import logging
import math
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

from hardware_testing import data
from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.production_qc.ninety_six_assembly_qc_ot3.unattended import (
    run_current_test,
)
from hardware_testing.scripts.rail_lifetime_data import (
    PlungerRecorder,
    error_details,
    plunger_position as _plunger_position,
    progress_label,
    resolve_pickup_height,
    resolve_safe_height,
    move_z as _move_z,
)
from hardware_testing.scripts.rail_lifetime_recovery import (
    add_arguments as add_recovery_arguments,
    fixture_lock,
    install_read_retries,
    observe_tip,
    pause_for_recovery,
    record_event,
    record_exit,
    save_motion_fault,
    run_cycles,
    tip_action,
    warn_read,
    with_shutdown,
)
from opentrons.hardware_control.backends.ot3simulator import OT3Simulator
from opentrons.hardware_control.instruments.ot3.pipette_handler import LiquidActionSpec
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, OT3Mount, TipStateType
from opentrons_shared_data.errors.exceptions import (
    CommandTimedOutError,
    StallOrCollisionDetectedError,
)


MOUNT = OT3Mount.LEFT
TIPRACK_ADAPTER = "opentrons_flex_96_tiprack_adapter"
HEADER = [
    "utc_time",
    "elapsed_s",
    "cycle",
    "phase",
    "plunger_motor_mm",
    "plunger_encoder_mm",
    "plunger_error_mm",
    "tip_motor_mm",
    "z_motor_mm",
    "volume_ul",
    "tip_check",
    "status",
    "error",
    "plunger_sample_source",
    "plunger_sample_elapsed_s",
    "phase_duration_s",
    "error_details_json",
    "tip_expected",
    "tip_actual",
    "tip_check_result",
]


def _positive(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("Must be finite and positive")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pipette", type=int, choices=[200, 1000], default=1000)
    parser.add_argument(
        "--cycles", type=int, default=10000, help="Number of cycles (default: 10000)"
    )
    parser.add_argument(
        "--progress",
        type=progress_label,
        default="1_4",
        help="Lifetime stage for results: 1_4, 1_2, 3_4, or 1_1 (default: 1_4)",
    )
    parser.add_argument(
        "--pickup-height",
        type=_positive,
        default=None,
        help="Override machine Z_L at tiprack top, mm down from home (default: official tiprack and 96CH adapter system geometry)",
    )
    parser.add_argument(
        "--safe-height",
        type=float,
        default=None,
        help="Override working/parking machine Z, mm down from home; 0 allowed (default: system return-tip height, subject to minimum nozzle clearance)",
    )
    parser.add_argument(
        "--clearance",
        type=_positive,
        default=10,
        help="Minimum nozzle-to-rack gap at working/parking height, mm; tips may remain in wells (default: 10)",
    )
    parser.add_argument(
        "--z-speed",
        type=_positive,
        default=None,
        help="Override Z speed, mm/s (default: system Z speed)",
    )
    parser.add_argument(
        "--connect-speed",
        type=_positive,
        default=None,
        help="Limit only the final Z descent from rack top to Q engagement (mm/s)",
    )
    parser.add_argument(
        "--volume",
        type=_positive,
        default=None,
        help="uL per channel (default: selected pipette's maximum capacity)",
    )
    parser.add_argument(
        "--rate",
        type=_positive,
        default=1,
        help="System flow-rate multiplier (default: 1, unscaled)",
    )
    parser.add_argument(
        "--hold-time", type=float, default=0, help="Seconds after aspiration"
    )
    parser.add_argument("--cycle-delay", type=float, default=0)
    parser.add_argument(
        "--position-tolerance",
        type=_positive,
        default=0.5,
        help="Warn when Z or plunger position error exceeds this many mm",
    )
    parser.add_argument("--action-timeout", type=_positive, default=60, help="Seconds")
    parser.add_argument(
        "--check-tip",
        action="store_true",
        help="Record tip sensor status; mismatches warn and continue",
    )
    parser.add_argument("--expected-sn", default=None, help="Expected pipette SN")
    parser.add_argument("--fixture-id", default="UNKNOWN")
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument(
        "--home-interval",
        type=int,
        default=50,
        help="Home Z and pipette after this many completed cycles; 0 disables (default: 50)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--current-test-only",
        action="store_true",
        help="Run only the P_L and Q current checks on a parked fixture",
    )
    mode.add_argument(
        "--skip-current-test",
        action="store_true",
        help="Finish after aging without running current checks",
    )
    add_recovery_arguments(parser)
    return parser


def _validate(args: argparse.Namespace) -> None:
    if args.fault_policy is None:
        args.fault_policy = "stop" if args.simulate else "continue"
    if args.volume is None:
        args.volume = float(args.pipette)
    if args.cycles < 1:
        raise ValueError("Cycles must be positive")
    if args.home_interval < 0:
        raise ValueError("Home interval must be nonnegative")
    if args.read_retries < 0:
        raise ValueError("Read retries must be nonnegative")
    if args.max_auto_recoveries < 0:
        raise ValueError("Maximum automatic recoveries must be nonnegative")
    if not math.isfinite(args.recovery_delay) or args.recovery_delay < 0:
        raise ValueError("Recovery delay must be finite and nonnegative")
    for name in ("hold_time", "cycle_delay"):
        value = getattr(args, name)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and nonnegative")
    if args.pickup_height is not None and args.pickup_height < args.clearance:
        raise ValueError("Pickup height must be at least the parking clearance")
    if args.volume > args.pipette:
        raise ValueError("Volume exceeds pipette capacity")


def _resolve_pickup_height(api: OT3API, args: argparse.Namespace) -> dict[str, Any]:
    """Use the official 96CH adapter stack and the system nozzle transform."""
    geometry = resolve_pickup_height(api, args, MOUNT, adapter=TIPRACK_ADAPTER)
    geometry.update(resolve_safe_height(api, args, MOUNT, clear_tips=False))
    return geometry


def _validate_fixture(api: OT3API, args: argparse.Namespace) -> dict[str, float]:
    """Check motors and every planned Z endpoint before any movement."""
    for axis in (Axis.Z_L, Axis.P_L):
        if not api.axis_is_present(axis):
            raise RuntimeError(f"Missing fixture motor {axis.name}")
    instrument = api._pipette_handler.get_pipette(MOUNT)
    spec = api._pipette_handler.plan_ht_pick_up_tip(
        instrument.nozzle_manager.current_configuration.tip_count
    )
    connection = args.pickup_height - (spec.z_distance_to_tiprack or 0.0)
    liquid = args.safe_height
    targets = (
        args.pickup_height,
        connection,
        liquid,
        args.safe_height,
        args.return_height,
    )
    low, high = api._backend.axis_bounds[Axis.Z_L]
    if any(
        not math.isfinite(target) or not low <= target <= high for target in targets
    ):
        raise ValueError(f"Pickup stroke exceeds Z_L range [{low}, {high}]")
    return {
        "connection_machine_z_mm": connection,
        "liquid_machine_z_mm": liquid,
        "parking_machine_z_mm": args.safe_height,
    }


async def _fixture_z(api: OT3API, args: argparse.Namespace, target: float) -> None:
    """Move the fixture lift without involving gantry positioning APIs."""
    await _move_z(
        api, target, args.z_speed, args.position_tolerance, warn_on_position_error=True
    )


async def _move_plunger(
    api: OT3API,
    target: float,
    speed: float,
    tolerance: float,
    motion: PlungerRecorder,
    step: str,
    current: float,
    acceleration: float | None = None,
) -> None:
    """Issue and record one P_L-only move in machine coordinates."""
    instrument = api._pipette_handler.get_pipette(MOUNT)
    low = min(instrument.plunger_positions.top, instrument.plunger_positions.bottom)
    high = max(
        instrument.plunger_positions.blow_out, instrument.plunger_positions.bottom
    )
    axis_low, axis_high = api._backend.axis_bounds[Axis.P_L]
    settings = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(api, Axis.P_L)
    await motion.move(
        api,
        target,
        speed,
        tolerance,
        max(axis_low, low),
        min(axis_high, high),
        current,
        settings.acceleration if acceleration is None else acceleration,
        step,
    )


async def _prepare(api: OT3API, tolerance: float, motion: PlungerRecorder) -> None:
    """Match native plunger-bottom/backlash preparation on the fixture axis."""
    mount = motion.mount
    plunger_axis = motion.plunger_axis
    instrument = api._pipette_handler.get_pipette(mount)
    if instrument.current_volume > 0:
        raise RuntimeError("Cannot prepare plunger while holding liquid")
    config = instrument.config.plunger_homing_configurations
    speed = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(
        api, plunger_axis
    ).max_speed
    motor, _ = await _plunger_position(api, motion)
    bottom = instrument.plunger_positions.bottom
    speed_up = (
        api._pipette_handler.plunger_speed(
            instrument, instrument.aspirate_flow_rate, "aspirate"
        )
        if instrument.has_tip_length and motor > bottom
        else speed
    )
    async with api._backend.motor_current(run_currents={plunger_axis: config.current}):
        if motor < bottom + instrument.backlash_distance:
            await _move_plunger(
                api,
                bottom + instrument.backlash_distance,
                speed,
                tolerance,
                motion,
                "BacklashTakeup",
                config.current,
            )
        await _move_plunger(
            api, bottom, speed_up, tolerance, motion, "BottomReturn", config.current
        )
    instrument.ready_to_aspirate = instrument.has_tip


async def _liquid(
    api: OT3API, spec: LiquidActionSpec, tolerance: float, motion: PlungerRecorder
) -> None:
    async with api._backend.motor_current(run_currents={Axis.P_L: spec.current}):
        async with api.restore_system_constrants():
            await api.set_system_constraints_for_plunger_acceleration(
                MOUNT, spec.acceleration
            )
            await _move_plunger(
                api,
                spec.plunger_distance,
                spec.speed,
                tolerance,
                motion,
                "LiquidStroke",
                spec.current,
                spec.acceleration,
            )


async def _pickup(
    api: OT3API, args: argparse.Namespace, motion: PlungerRecorder
) -> None:
    instrument = api._pipette_handler.get_pipette(MOUNT)
    await _prepare(api, args.position_tolerance, motion)
    spec = api._pipette_handler.plan_ht_pick_up_tip(
        instrument.nozzle_manager.current_configuration.tip_count
    )
    connection = args.pickup_height - (spec.z_distance_to_tiprack or 0.0)
    liquid = args.safe_height
    for step, target, speed in (
        ("Approach", args.pickup_height, args.z_speed),
        ("Connect", connection, args.connect_speed),
    ):
        motion.result["pickup_substep"] = step
        await _move_z(
            api,
            target,
            speed,
            args.position_tolerance,
            evidence=motion.result,
            warn_on_position_error=True,
        )
    motion.result["pickup_substep"] = "Q"
    async with api._motion_lock:
        await tip_action(api, spec.tip_action_moves, motion)
    motion.result["pickup_substep"] = "Retract"
    await _move_z(
        api,
        liquid,
        args.z_speed,
        args.position_tolerance,
        evidence=motion.result,
        warn_on_position_error=True,
    )
    motion.result.pop("pickup_substep")
    if isinstance(api._backend, OT3Simulator):
        api._backend._update_tip_state(MOUNT, True)
    if args.check_tip:
        await observe_tip(api, args, motion, TipStateType.PRESENT)
    api.add_tip(MOUNT, args.effective_tip_length)
    instrument.set_current_volume(0)
    instrument.ready_to_aspirate = False


async def _eject(
    api: OT3API, args: argparse.Namespace, motion: PlungerRecorder
) -> None:
    await _prepare(api, args.position_tolerance, motion)
    await _fixture_z(api, args, args.return_height)
    spec = api._pipette_handler.plan_ht_drop_tip()
    async with api._motion_lock:
        await tip_action(api, spec.tip_action_moves, motion)
    if isinstance(api._backend, OT3Simulator):
        api._backend._update_tip_state(MOUNT, False)
    if args.check_tip:
        await observe_tip(api, args, motion, TipStateType.ABSENT)
    api.remove_tip(MOUNT)


async def _park(api: OT3API, args: argparse.Namespace, motion: PlungerRecorder) -> None:
    """Park only after tip ejection completes."""
    await _fixture_z(api, args, args.safe_height)


async def _recover_fixture(api: OT3API, args: argparse.Namespace) -> None:
    """Rehome only after the operator confirms empty nozzles and a clear fixture."""
    instrument = api._pipette_handler.get_pipette(MOUNT)
    await api._execution_manager.reset()
    if instrument.has_tip:
        api.remove_tip(MOUNT)
    instrument.set_current_volume(0)
    instrument.ready_to_aspirate = False
    await asyncio.wait_for(api.home([Axis.Z_L, Axis.P_L]), args.action_timeout)
    await asyncio.wait_for(_fixture_z(api, args, args.safe_height), args.action_timeout)


async def _auto_recover_fixture(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    *,
    check_attachment: bool = False,
) -> None:
    """Home with known tip attachment, then release tips only at their rack height."""
    instrument = api._pipette_handler.get_pipette(MOUNT)
    await api._execution_manager.reset()
    # A completed native Q pickup already includes Q homing while tips stay
    # latched. Keep attachment state through home; do not pretend tips are gone.
    await asyncio.wait_for(api.home([Axis.Z_L, Axis.P_L]), args.action_timeout)
    await asyncio.wait_for(
        _fixture_z(api, args, args.return_height), args.action_timeout
    )
    instrument.set_current_volume(0)
    instrument.ready_to_aspirate = False
    if check_attachment:
        attached = await asyncio.wait_for(
            api.get_tip_presence_status(MOUNT), args.action_timeout
        )
        if attached == TipStateType.PRESENT and not instrument.has_tip:
            api.add_tip(MOUNT, args.effective_tip_length)
        elif attached == TipStateType.ABSENT and instrument.has_tip:
            api.remove_tip(MOUNT)
    if instrument.has_tip:
        await asyncio.wait_for(_eject(api, args, motion), args.action_timeout)
    await asyncio.wait_for(_park(api, args, motion), args.action_timeout)


async def _recover_collision(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    exc: StallOrCollisionDetectedError,
) -> None:
    """Reestablish fixture state if firmware aborts a move despite the stall flag."""
    result = motion.result
    while True:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError() from exc
        if not await save_motion_fault(api, motion, exc):
            raise RuntimeError("Could not halt the interrupted move") from exc
        record_event(motion, "collision_recovery", error=error_details(exc))
        result.update(status="recovering", phase="AutoRecovery", error=str(exc))
        result["auto_recovery_attempts"] += 1
        _save(motion.path / "summary.json", result)
        await asyncio.sleep(args.recovery_delay)
        try:
            await _auto_recover_fixture(api, args, motion, check_attachment=True)
        except StallOrCollisionDetectedError as recovery_collision:
            exc = recovery_collision
            continue
        result["auto_recovery_count"] += 1
        result["recovery_count"] += 1
        result.update(status="running", error="")
        record_event(motion, "auto_recovered")
        return


async def _periodic_home(api: OT3API, args: argparse.Namespace) -> None:
    """Home the fixture only after a complete cycle has released its tips."""
    instrument = api._pipette_handler.get_pipette(MOUNT)
    if instrument.has_tip or instrument.current_volume != 0:
        raise RuntimeError("Periodic home requires the completed tip-ejection cycle")
    await asyncio.wait_for(api.home([Axis.Z_L, Axis.P_L]), args.action_timeout)
    instrument.ready_to_aspirate = False
    await asyncio.wait_for(_fixture_z(api, args, args.safe_height), args.action_timeout)


async def _cycle(
    api: OT3API,
    args: argparse.Namespace,
    stage: Callable[[str, Awaitable[None]], Awaitable[None]],
    motion: PlungerRecorder,
) -> None:
    instrument = api._pipette_handler.get_pipette(MOUNT)
    await stage("PickUp", _pickup(api, args, motion))
    await stage("Prepare", _prepare(api, args.position_tolerance, motion))

    async def aspirate() -> None:
        spec = api._pipette_handler.plan_check_aspirate(MOUNT, args.volume, args.rate)
        if spec is None:
            raise RuntimeError("Empty aspiration plan")
        await _liquid(api, spec, args.position_tolerance, motion)
        instrument.add_current_volume(spec.volume)

    async def reset() -> None:
        spec = api._pipette_handler.plan_check_dispense(
            MOUNT, args.volume, args.rate, push_out=None, is_full_dispense=True
        )
        if spec is None:
            raise RuntimeError("Empty dispense plan")
        await _liquid(api, spec, args.position_tolerance, motion)
        instrument.remove_current_volume(spec.volume)

    await stage("Aspirate", aspirate())
    await asyncio.sleep(args.hold_time)
    await stage("Dispense", reset())
    await stage("Eject", _eject(api, args, motion))
    await stage("Park", _park(api, args, motion))


def _save(path: Path, result: dict[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    temporary.replace(path)


async def _initial_home(
    api: OT3API, args: argparse.Namespace, motion: PlungerRecorder, summary: Path
) -> bool:
    """Keep a failed initial home at cycle zero until recovery is confirmed."""
    result = motion.result
    # The 96-channel home flow may also home Q; both P_L and Q are
    # fixture test axes. Only the left lift and pipette axes are requested.
    try:
        await asyncio.wait_for(api.home([Axis.Z_L, Axis.P_L]), args.action_timeout)
        await asyncio.wait_for(
            _fixture_z(api, args, args.safe_height),
            args.action_timeout,
        )
    except StallOrCollisionDetectedError as exc:
        await _recover_collision(api, args, motion, exc)
    except Exception as exc:
        if args.fault_policy != "continue":
            raise
        return await pause_for_recovery(
            api,
            motion,
            exc,
            lambda: _recover_fixture(api, args),
            lambda: _save(summary, result),
        )
    return True


async def _build_api(args: argparse.Namespace) -> OT3API:
    api = await helpers_ot3.build_async_ot3_hardware_api(
        is_simulating=args.simulate,
        use_defaults=False,
        pipette_left="p1000_96_v3.4" if args.pipette == 1000 else "p200_96_v3.1",
    )
    api.hardware_feature_flags = replace(
        api.hardware_feature_flags, stall_detection_enabled=args.current_test_only
    )
    return api


def _check_pipette(api: OT3API, args: argparse.Namespace) -> None:
    instrument = api._pipette_handler.get_pipette(MOUNT)
    if instrument.config.channels != 96 or instrument.working_volume != args.pipette:
        raise ValueError("Expected the selected 96-channel model on LEFT mount")
    if args.expected_sn is not None and args.expected_sn != instrument.pipette_id:
        raise ValueError("Pipette SN mismatch")


def _resolve_speeds(
    api: OT3API, args: argparse.Namespace, result: dict[str, Any]
) -> None:
    if args.z_speed is None:
        args.z_speed = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(
            api, Axis.Z_L
        ).max_speed
    if not math.isfinite(args.z_speed) or args.z_speed <= 0:
        raise ValueError("System Z speed must be finite and positive")
    result["resolved_z_speed_mm_s"] = args.z_speed
    args.connect_speed = min(args.connect_speed or args.z_speed, args.z_speed)
    result["resolved_connect_speed_mm_s"] = args.connect_speed


async def _main(args: argparse.Namespace) -> None:
    _validate(args)
    root = (
        args.output_dir
        or data.get_testing_data_directory() / "ninety_six_rail_lifetime_test"
    )
    progress_tag = f"_progress-{args.progress}" if args.progress else ""
    run_path = root / f"{data.create_run_id()}-{uuid4().hex[:8]}{progress_tag}"
    run_path.mkdir(parents=True, exist_ok=False)
    api: OT3API | None
    if args.current_test_only:
        api = await _build_api(args)
        try:
            _check_pipette(api, args)
            await run_current_test(api, run_path / "current_test", args)
        finally:
            await api.clean_up()
        return
    result: dict[str, Any] = {
        "parameters": {
            k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()
        },
        "status": "initializing",
        "attempted_cycles": 0,
        "completed_cycles": 0,
        "phase": "Setup",
        "mount": "left",
        "z_axis": "Z_L",
        "plunger_axis": "P_L",
        "progress": args.progress,
        "report_schema_version": 8,
        "periodic_home_count": 0,
        "fault_count": 0,
        "recovery_count": 0,
        "position_read_retries": 0,
        "read_warning_count": 0,
        "auto_recovery_count": 0,
        "auto_recovery_attempts": 0,
        "error": "",
    }
    summary = run_path / "summary.json"
    _save(summary, result)
    print(f"Results: {run_path}", flush=True)
    print(
        f"Progress: {args.progress or 'UNSPECIFIED'}; cycles: {args.cycles}; volume: {args.volume} uL/channel",
        flush=True,
    )
    api = None
    motion = None
    aging_finalized = False
    started = time.monotonic()
    try:
        with (run_path / "samples.csv").open(
            "w", newline="", encoding="utf-8"
        ) as output, PlungerRecorder(
            run_path, started, result, warn_on_position_error=True
        ) as motion:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            api = await _build_api(args)
            instrument = api._pipette_handler.get_pipette(MOUNT)
            result["pipette_sn"] = instrument.pipette_id
            _check_pipette(api, args)
            result["pickup_geometry"] = _resolve_pickup_height(api, args)
            _resolve_speeds(api, args, result)
            refresh_positions = api.refresh_positions
            get_tip_status = api._backend.get_tip_status
            install_read_retries(api, args, motion)
            _validate(args)
            result["pickup_geometry"].update(_validate_fixture(api, args))
            print(
                f"Pickup geometry: {json.dumps(result['pickup_geometry'])}", flush=True
            )
            print(f"Approach/retract Z speed: {args.z_speed} mm/s", flush=True)
            print(f"Final connection Z speed: {args.connect_speed} mm/s", flush=True)
            result["phase"] = "Home"
            _save(summary, result)
            if not await _initial_home(api, args, motion, summary):
                return
            result["status"] = "running"

            async def stage(phase: str, action: Awaitable[None]) -> None:
                result["phase"] = phase
                motion.tip_observation = {}
                _save(summary, result)
                phase_started = time.monotonic()
                error = ""
                details: dict[str, Any] = {}
                motor = encoder = z_motor = None
                sample_missing = False
                try:
                    await asyncio.wait_for(action, args.action_timeout)
                    # The action already verified its own motion. Only this
                    # additional report sample may be missing on a timeout.
                    try:
                        motor, encoder = await asyncio.wait_for(
                            _plunger_position(api, motion), args.action_timeout
                        )
                        positions = await asyncio.wait_for(
                            api._backend.update_position(), args.action_timeout
                        )
                        z_motor = positions[Axis.Z_L]
                    except (TimeoutError, CommandTimedOutError) as exc:
                        if args.fault_policy != "continue":
                            raise
                        warn_read(motion, "phase_sample", exc)
                        sample_missing = True
                        details = error_details(exc)
                except BaseException as exc:
                    error = f"{type(exc).__name__}: {exc}"
                    details = error_details(exc)
                    raise
                finally:
                    # On faults use only already acquired feedback; do not delay halt.
                    snapshot = motion.last_position
                    if error:
                        motor = snapshot.get("motor_mm")
                        encoder = snapshot.get("encoder_mm")
                    tip_result = motion.tip_observation.get("result")
                    warning = sample_missing or tip_result in ("MISMATCH", "READ_ERROR")
                    if not details:
                        details = motion.tip_observation.get("error", {})
                    writer.writerow(
                        [
                            datetime.now(timezone.utc).isoformat(),
                            round(time.monotonic() - started, 3),
                            result["attempted_cycles"],
                            phase,
                            motor,
                            encoder,
                            motor - encoder
                            if motor is not None and encoder is not None
                            else "",
                            api._backend.gear_motor_position,
                            z_motor,
                            instrument.current_volume,
                            "ENABLED" if args.check_tip else "NOT_CHECKED",
                            "FAIL" if error else "WARN" if warning else "OK",
                            error,
                            "last_known"
                            if error and snapshot
                            else "unavailable"
                            if motor is None
                            else "fresh_phase_end",
                            snapshot.get("elapsed_s") if motor is not None else "",
                            round(time.monotonic() - phase_started, 6),
                            json.dumps(details, ensure_ascii=False),
                            motion.tip_observation.get("expected", ""),
                            motion.tip_observation.get("actual", ""),
                            motion.tip_observation.get(
                                "result",
                                "NOT_SAMPLED" if args.check_tip else "NOT_CHECKED",
                            ),
                        ]
                    )
                    output.flush()
                    _save(summary, result)

            async def periodic_home() -> None:
                try:
                    await _periodic_home(api, args)
                except StallOrCollisionDetectedError as exc:
                    await _recover_collision(api, args, motion, exc)

            completed = await run_cycles(
                api,
                args,
                motion,
                lambda: _cycle(api, args, stage, motion),
                lambda: _recover_fixture(api, args),
                lambda: _save(summary, result),
                auto_recover=lambda: _auto_recover_fixture(api, args, motion),
                periodic_home=periodic_home,
                recover_collision=lambda exc: _recover_collision(
                    api, args, motion, exc
                ),
            )
            if completed:
                result["status"] = "completed"
    except BaseException as exc:
        raise await record_exit(api, motion, result, exc)
    else:
        if completed and not args.skip_current_test:
            # Close the aging files and detach retry accounting before QC.
            result["elapsed_s"] = round(time.monotonic() - started, 3)
            _save(summary, result)
            aging_finalized = True
            api.hardware_feature_flags = replace(
                api.hardware_feature_flags, stall_detection_enabled=True
            )
            api.refresh_positions = refresh_positions  # type: ignore[method-assign]
            api._backend.get_tip_status = get_tip_status  # type: ignore[method-assign]
            await run_current_test(api, run_path / "current_test", args)
    finally:
        try:
            if api is not None:
                await api.clean_up()
        except BaseException as cleanup_error:
            if aging_finalized:
                raise
            result["cleanup_error"] = str(cleanup_error)
            if result["status"] == "completed":
                result["status"] = "failed"
                raise
        finally:
            if not aging_finalized:
                result["elapsed_s"] = round(time.monotonic() - started, 3)
                _save(summary, result)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING)
    parser = _parser()
    arguments = parser.parse_args()
    try:
        _validate(arguments)
    except ValueError as exc:
        parser.error(str(exc))
    try:
        with fixture_lock(arguments.simulate):
            asyncio.run(with_shutdown(_main(arguments)))
    except (KeyboardInterrupt, asyncio.CancelledError):
        print(
            "Stopped by operator; progress and interruption evidence saved.", flush=True
        )
    except Exception as exc:
        print(
            f"Test stopped: {exc}. See the corresponding lifetime or current test report.",
            flush=True,
        )
        raise SystemExit(1) from None
