"""Age a Flex 8-channel pipette on a fixed tip/liquid fixture.

Cycle: pre-pick plunger positioning -> Z press-fit pickup/retract ->
post-pick aspirate preparation -> aspirate -> system full dispense ->
pre-drop plunger positioning -> return to rack -> plunger ejection -> retract/park.
The selected mount uses Z_L/P_L (left) or Z_R/P_R (right); X/Y, Q and other mount motors are never moved or
homed. An 8-channel pipette needs a Z drive to press tips on; unlike the
96-channel pipette, it has no internal Q pickup mechanism.

Without --pickup-height, use the matching official Flex tiprack definition on
the standard OT-3 deck-height plane, with no adapter or riser. Convert its well
top through system mount/nozzle offsets and the robot coordinate transform.
The fixed fixture needs no slot mapping; a tilt correction that couples X/Y
into Z requires an explicit measured --pickup-height instead.
--pickup-height overrides the selected machine Z position at the top of the fixture's
tips (mm down from home, not deck Z). The native press-fit profile
moves further down at its configured current, allowing contact stalls, then
retracts to the fixture working height. By default tips remain in their rack
holes; --z-lift-every 1 enables full-tip clearance each cycle instead.
The fixture must supply a liquid path at the working height. Tips return to their
original rack using system return-tip geometry before ejection.
There is no XY travel to a reservoir.
--clearance is the nozzle-to-rack gap in compact mode, or the extra gap above
the full tip in full-clearance mode. --safe-height overrides the startup/periodic
lift machine Z; lower numbers mean higher positions. The supplied
height and full press-fit stroke must fit the actual fixture clearance.

Volume is per channel and defaults to the selected pipette's maximum capacity.
Motor completion does not verify liquid transfer.
Use --check-tip to record attachment/removal sensor status; mismatches warn
and continue. On the first motion or hardware fault,
save the phase and completed cycles, stop and exit without automatic recovery.
Requires the existing OT-3 controller, CAN, Head, rear panel and emergency stop.
Loads saved system robot settings. Pickup presses/current/speed and liquid
motion parameters come from the detected pipette's native system planners.
--z-speed controls only fixture approach/parking; --rate defaults to 1 so
aspiration uses the system flow rate without scaling.

Simulation example::

    python -m hardware_testing.scripts.eight_channel_rail_lifetime_test \
        --pipette 1000 --cycles 10 --simulate
"""

import argparse
import asyncio
import csv
import json
import logging
import math
import time
from copy import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable
from uuid import uuid4

from hardware_testing import data
from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.scripts.rail_lifetime_data import (
    PlungerRecorder,
    error_details,
    plunger_position as _plunger_position,
    progress_label,
    resolve_pickup_height,
    resolve_safe_height,
    move_z as _move_z,
    z_position as _z_position,
)
from opentrons.config.types import GantryLoad
from opentrons.hardware_control.backends.ot3simulator import OT3Simulator
from opentrons.hardware_control.instruments.ot3.pipette_handler import LiquidActionSpec
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, OT3Mount, TipStateType


HEADER = [
    "utc_time",
    "elapsed_s",
    "cycle",
    "phase",
    "plunger_motor_mm",
    "plunger_encoder_mm",
    "plunger_error_mm",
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
    parser.add_argument(
        "--mount",
        choices=["left", "right"],
        default="left",
        help="Pipette mount to test (default: left)",
    )
    parser.add_argument("--pipette", type=int, choices=[50, 1000], default=1000)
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
        help="Override selected machine Z in mm down from home (default: system geometry for official Flex tiprack on standard deck-height plane)",
    )
    parser.add_argument(
        "--safe-height",
        type=float,
        default=None,
        help="Override safe machine Z, mm down from home; 0 allowed (default: pickup height minus full system tip length and clearance)",
    )
    parser.add_argument(
        "--clearance",
        type=_positive,
        default=10,
        help="Nozzle-to-rack gap in compact mode; extra full-tip clearance at the high lift, mm (default: 10)",
    )
    parser.add_argument(
        "--z-speed",
        type=_positive,
        default=None,
        help="Override approach/retract speed in mm/s (default: system Z speed)",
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
        "--z-lift-every",
        type=int,
        default=0,
        help="Full-clearance Z lift: 0 disabled (default), 1 each cycle, N every N completed cycles after ejection; other cycles use a short fixture stroke",
    )
    parser.add_argument(
        "--position-tolerance",
        type=_positive,
        default=0.5,
        help="Motion stop threshold in mm; not a validated rail acceptance limit",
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
    return parser


def _mount(args: argparse.Namespace) -> OT3Mount:
    """Resolve the selected mount without changing module-wide state."""
    return OT3Mount.RIGHT if args.mount == "right" else OT3Mount.LEFT


def _validate(args: argparse.Namespace) -> None:
    if args.volume is None:
        args.volume = float(args.pipette)
    if args.cycles < 1:
        raise ValueError("Cycles must be positive")
    if args.z_lift_every < 0:
        raise ValueError("z-lift-every must be nonnegative")
    for name in ("hold_time", "cycle_delay"):
        value = getattr(args, name)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and nonnegative")
    if args.volume > args.pipette:
        raise ValueError("Volume exceeds pipette capacity")
    if args.pickup_height is not None and args.pickup_height < args.clearance:
        raise ValueError("Pickup height must be at least the parking clearance")


def _resolve_pickup_height(api: OT3API, args: argparse.Namespace) -> dict[str, Any]:
    """Resolve standard tiprack geometry on the selected fixture mount."""
    mount = _mount(args)
    geometry = resolve_pickup_height(api, args, mount)
    geometry.update(resolve_safe_height(api, args, mount))
    args.work_height = args.safe_height
    if args.z_lift_every != 1:
        compact = copy(args)
        compact.safe_height = None
        compact_geometry = resolve_safe_height(api, compact, mount, clear_tips=False)
        args.work_height = compact.safe_height
        geometry.update(
            liquid_machine_z_mm=args.work_height,
            parking_machine_z_mm=args.work_height,
            compact_height_source=compact_geometry["safe_height_source"],
            tip_end_above_rack_at_work_height_mm=args.pickup_height
            - args.work_height
            - args.effective_tip_length,
        )
    geometry["z_lift_every_cycles"] = args.z_lift_every
    geometry["full_clearance_at_liquid_height"] = args.z_lift_every == 1
    return geometry


def _validate_fixture(api: OT3API, args: argparse.Namespace) -> None:
    """Validate the complete pickup stroke before homing or moving."""
    if api.gantry_load in (
        GantryLoad.HIGH_THROUGHPUT_1000,
        GantryLoad.HIGH_THROUGHPUT_200,
    ):
        raise ValueError(
            "Remove the 96-channel pipette before running an 8-channel fixture test"
        )
    mount = _mount(args)
    z_axis = Axis.by_mount(mount)
    plunger_axis = Axis.of_main_tool_actuator(mount)
    for axis in (z_axis, plunger_axis):
        if not api.axis_is_present(axis):
            raise RuntimeError(f"Missing fixture motor {axis.name}")
    instrument = api._pipette_handler.get_pipette(mount)
    spec = api._pipette_handler.plan_lt_pick_up_tip(
        mount, instrument.nozzle_manager.current_configuration.tip_count, None, None
    )
    target = args.pickup_height
    targets = [target, target - args.clearance]
    for move in spec.tip_action_moves:
        target -= move.distance  # deck-relative up is machine-axis negative
        targets.append(target)
    targets.append(args.safe_height)
    targets.append(args.work_height)
    targets.append(args.return_height)
    low, high = api._backend.axis_bounds[z_axis]
    if any(not low <= target <= high for target in targets):
        raise ValueError(f"Pickup stroke exceeds {z_axis.name} range [{low}, {high}]")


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
    """Issue and record one selected-plunger-only move in machine coordinates."""
    mount = motion.mount
    plunger_axis = motion.plunger_axis
    instrument = api._pipette_handler.get_pipette(mount)
    low = min(instrument.plunger_positions.top, instrument.plunger_positions.bottom)
    high = max(
        instrument.plunger_positions.blow_out,
        instrument.plunger_positions.bottom,
        instrument.plunger_positions.drop_tip,
    )
    axis_low, axis_high = api._backend.axis_bounds[plunger_axis]
    settings = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(
        api, plunger_axis
    )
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
    mount = motion.mount
    plunger_axis = motion.plunger_axis
    async with api._backend.motor_current(run_currents={plunger_axis: spec.current}):
        async with api.restore_system_constrants():
            await api.set_system_constraints_for_plunger_acceleration(
                mount, spec.acceleration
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
    mount = motion.mount
    z_axis = Axis.by_mount(mount)
    instrument = api._pipette_handler.get_pipette(mount)
    await _prepare(api, args.position_tolerance, motion)
    spec = api._pipette_handler.plan_lt_pick_up_tip(
        mount, instrument.nozzle_manager.current_configuration.tip_count, None, None
    )
    system_z_speed = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(
        api, z_axis
    ).max_speed
    await _move_z(
        api,
        args.pickup_height,
        args.z_speed,
        args.position_tolerance,
        mount=mount,
        evidence=motion.result,
    )
    previous_contact = False
    for index, move in enumerate(spec.tip_action_moves):
        motion.result["pickup_substep"] = f"press-profile-{index + 1}"
        motor, _ = await _z_position(
            api, mount, evidence=motion.result, allow_contact_resync=previous_contact
        )
        async with api._backend.motor_current(run_currents=move.currents):
            await _move_z(
                api,
                motor - move.distance,
                move.speed if move.speed is not None else system_z_speed,
                args.position_tolerance,
                expect_stalls=move.distance < 0,
                mount=mount,
                evidence=motion.result,
            )
        previous_contact = move.distance < 0
    # Compact fixture mode keeps tips in the original rack holes for liquid work.
    await _move_z(
        api,
        args.work_height,
        args.z_speed,
        args.position_tolerance,
        mount=mount,
        evidence=motion.result,
    )
    if isinstance(api._backend, OT3Simulator):
        api._backend._update_tip_state(mount, True)
    if args.check_tip:
        await motion.observe_tip(api, TipStateType.PRESENT)
    api.add_tip(mount, args.effective_tip_length)
    instrument.set_current_volume(0)
    instrument.ready_to_aspirate = False


async def _eject(
    api: OT3API, args: argparse.Namespace, motion: PlungerRecorder
) -> None:
    mount = motion.mount
    plunger_axis = motion.plunger_axis
    await _prepare(api, args.position_tolerance, motion)
    await _move_z(
        api,
        args.return_height,
        args.z_speed,
        args.position_tolerance,
        mount=mount,
        evidence=motion.result,
    )
    spec = api._pipette_handler.plan_lt_drop_tip(mount)
    speed = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(
        api, plunger_axis
    ).max_speed
    for index, move in enumerate(spec.tip_action_moves):
        if move.currents is None or plunger_axis not in move.currents:
            raise RuntimeError("Missing plunger current in eject configuration")
        async with api._backend.motor_current(run_currents=move.currents):
            await _move_plunger(
                api,
                move.distance,
                move.speed or speed,
                args.position_tolerance,
                motion,
                "EjectPress" if index == 0 else "EjectReturn",
                move.currents[plunger_axis],
            )
    if isinstance(api._backend, OT3Simulator):
        api._backend._update_tip_state(mount, False)
    if args.check_tip:
        await motion.observe_tip(api, TipStateType.ABSENT)
    api.remove_tip(mount)


async def _park(api: OT3API, args: argparse.Namespace, motion: PlungerRecorder) -> None:
    """Park only after tip ejection completes."""
    mount = motion.mount
    cycle = motion.result["attempted_cycles"]
    full_lift = args.z_lift_every > 0 and cycle % args.z_lift_every == 0
    await _move_z(
        api,
        args.safe_height if full_lift else args.work_height,
        args.z_speed,
        args.position_tolerance,
        mount=mount,
        evidence=motion.result,
    )
    motion.result["last_park_full_lift"] = full_lift
    if full_lift:
        motion.result["full_z_lifts"] = motion.result.get("full_z_lifts", 0) + 1


async def _cycle(
    api: OT3API,
    args: argparse.Namespace,
    stage: Callable[[str, Awaitable[None]], Awaitable[None]],
    motion: PlungerRecorder,
) -> None:
    mount = motion.mount
    instrument = api._pipette_handler.get_pipette(mount)
    await stage("PickUp", _pickup(api, args, motion))
    await stage("Prepare", _prepare(api, args.position_tolerance, motion))

    async def aspirate() -> None:
        spec = api._pipette_handler.plan_check_aspirate(mount, args.volume, args.rate)
        if spec is None:
            raise RuntimeError("Empty aspiration plan")
        await _liquid(api, spec, args.position_tolerance, motion)
        instrument.add_current_volume(spec.volume)

    async def reset() -> None:
        spec = api._pipette_handler.plan_check_dispense(
            mount, args.volume, args.rate, push_out=None, is_full_dispense=True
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


async def _main(args: argparse.Namespace) -> None:
    mount = _mount(args)
    z_axis = Axis.by_mount(mount)
    plunger_axis = Axis.of_main_tool_actuator(mount)
    _validate(args)
    root = (
        args.output_dir
        or data.get_testing_data_directory() / "eight_channel_rail_lifetime_test"
    )
    progress_tag = f"_progress-{args.progress}" if args.progress else ""
    run_path = (
        root / f"{data.create_run_id()}-{uuid4().hex[:8]}_{args.mount}{progress_tag}"
    )
    run_path.mkdir(parents=True, exist_ok=False)
    result: dict[str, Any] = {
        "parameters": {
            k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()
        },
        "status": "initializing",
        "attempted_cycles": 0,
        "completed_cycles": 0,
        "phase": "Setup",
        "mount": args.mount,
        "z_axis": z_axis.name,
        "plunger_axis": plunger_axis.name,
        "progress": args.progress,
        "report_schema_version": 4,
        "error": "",
    }
    summary = run_path / "summary.json"
    _save(summary, result)
    print(f"Results: {run_path}", flush=True)
    print(
        f"Mount: {args.mount}; Progress: {args.progress or 'UNSPECIFIED'}; cycles: {args.cycles}; volume: {args.volume} uL/channel",
        flush=True,
    )
    api = None
    motion = None
    started = time.monotonic()
    try:
        with (run_path / "samples.csv").open(
            "w", newline="", encoding="utf-8"
        ) as output, PlungerRecorder(run_path, started, result, mount=mount) as motion:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            model = "p1000_multi_v3.4" if args.pipette == 1000 else "p50_multi_v3.3"
            api = await helpers_ot3.build_async_ot3_hardware_api(
                is_simulating=args.simulate,
                use_defaults=False,
                stall_detection_enable=True,
                pipette_left=model if mount == OT3Mount.LEFT else None,
                pipette_right=model if mount == OT3Mount.RIGHT else None,
            )
            instrument = api._pipette_handler.get_pipette(mount)
            if (
                instrument.config.channels != 8
                or instrument.working_volume != args.pipette
            ):
                raise ValueError(
                    f"Expected the selected 8-channel model on {mount.name} mount"
                )
            result["pipette_sn"] = instrument.pipette_id
            if (
                args.expected_sn is not None
                and args.expected_sn != instrument.pipette_id
            ):
                raise ValueError("Pipette SN mismatch")
            result["pickup_geometry"] = _resolve_pickup_height(api, args)
            if args.z_speed is None:
                args.z_speed = helpers_ot3.get_gantry_load_per_axis_motion_settings_ot3(
                    api, z_axis
                ).max_speed
            if not math.isfinite(args.z_speed) or args.z_speed <= 0:
                raise ValueError("System Z speed must be finite and positive")
            result["resolved_z_speed_mm_s"] = args.z_speed
            print(f"Approach/retract Z speed: {args.z_speed} mm/s", flush=True)
            _validate(args)
            print(
                f"Pickup geometry: {json.dumps(result['pickup_geometry'])}", flush=True
            )
            _save(summary, result)
            _validate_fixture(api, args)
            result["phase"] = "Home"
            _save(summary, result)
            await asyncio.wait_for(
                api.home([z_axis, plunger_axis]), args.action_timeout
            )
            await asyncio.wait_for(
                _move_z(
                    api,
                    args.safe_height,
                    args.z_speed,
                    args.position_tolerance,
                    mount=mount,
                ),
                args.action_timeout,
            )
            result["status"] = "running"

            async def stage(phase: str, action: Awaitable[None]) -> None:
                result["phase"] = phase
                motion.tip_observation = {}
                _save(summary, result)
                phase_started = time.monotonic()
                error = ""
                details: dict[str, Any] = {}
                motor = encoder = None
                try:
                    await asyncio.wait_for(action, args.action_timeout)
                    motor, encoder = await asyncio.wait_for(
                        _plunger_position(api, motion), args.action_timeout
                    )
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
                            (await api._backend.update_position())[z_axis]
                            if not error
                            else "",
                            instrument.current_volume,
                            "ENABLED" if args.check_tip else "NOT_CHECKED",
                            "FAIL"
                            if error
                            else "WARN"
                            if motion.tip_observation.get("result") == "MISMATCH"
                            else "OK",
                            error,
                            "last_known"
                            if error and snapshot
                            else "unavailable"
                            if error
                            else "fresh_phase_end",
                            snapshot.get("elapsed_s"),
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

            for cycle in range(1, args.cycles + 1):
                result["attempted_cycles"] = cycle
                _save(summary, result)
                await _cycle(api, args, stage, motion)
                result["completed_cycles"] = cycle
                _save(summary, result)
                print(f"Cycle {cycle}/{args.cycles} completed", flush=True)
                await asyncio.sleep(args.cycle_delay)
            result["status"] = "completed"
    except BaseException as exc:
        result["status"] = (
            "interrupted"
            if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError))
            else "failed"
        )
        result["error"] = f"{type(exc).__name__}: {exc}"
        if api is not None:
            try:
                await api.halt()
            except Exception as halt_error:
                result["halt_error"] = str(halt_error)
        result["error_details"] = error_details(exc)
        if motion is not None:
            motion.save_fault(exc)
        raise
    finally:
        try:
            if api is not None:
                await api.clean_up()
        except BaseException as cleanup_error:
            result["cleanup_error"] = str(cleanup_error)
            if result["status"] == "completed":
                result["status"] = "failed"
                raise
        finally:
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
    asyncio.run(_main(arguments))
