"""Age a fixed 96-channel fixture using tip pickup and aspiration cycles.

Each cycle: prepare plunger -> pick up tips -> aspirate -> dispense/reset ->
eject tips. The fixture supplies the aligned tip rack and liquid path. This
script moves only P_L and the internal Q mechanism, never X/Y/Z. It retains
standard 96-channel pickup, ejection and liquid-motion configurations, omitting
robot approach/retract motions because the fixture positions the components.

Aspirate volume is per channel and defaults to the selected pipette's maximum
capacity. Liquid is only aspirated if the fixture puts
liquid at the tips; motion completion alone does not verify liquid transfer.
Use --check-tip to record physical tip attachment/removal with the tip sensor;
state mismatches warn and continue.
Repeated pickup requires a fixture that retains/repositions the ejected tips.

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
)
from opentrons.hardware_control.backends.ot3simulator import OT3Simulator
from opentrons.hardware_control.instruments.ot3.pipette_handler import LiquidActionSpec
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, OT3Mount, TipStateType


MOUNT = OT3Mount.LEFT
HEADER = [
    "utc_time",
    "elapsed_s",
    "cycle",
    "phase",
    "plunger_motor_mm",
    "plunger_encoder_mm",
    "plunger_error_mm",
    "tip_motor_mm",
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
        "--cycles", type=int, default=65000, help="Number of cycles (default: 65000)"
    )
    parser.add_argument(
        "--progress",
        type=progress_label,
        default=None,
        help="Lifetime stage for results, for example 1_4, 1_2, 3_4, or 1_1",
    )
    parser.add_argument(
        "--volume",
        type=_positive,
        default=None,
        help="uL per channel (default: selected pipette's maximum capacity)",
    )
    parser.add_argument(
        "--rate", type=_positive, default=1, help="Flow-rate multiplier"
    )
    parser.add_argument(
        "--hold-time", type=float, default=0, help="Seconds after aspiration"
    )
    parser.add_argument("--cycle-delay", type=float, default=0)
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


def _validate(args: argparse.Namespace) -> None:
    if args.volume is None:
        args.volume = float(args.pipette)
    if args.cycles < 1:
        raise ValueError("Cycles must be positive")
    for name in ("hold_time", "cycle_delay"):
        value = getattr(args, name)
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and nonnegative")
    if args.volume > args.pipette:
        raise ValueError("Volume exceeds pipette capacity")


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
    instrument = api._pipette_handler.get_pipette(MOUNT)
    config = instrument.config.plunger_homing_configurations
    bottom = instrument.plunger_positions.bottom
    # Preserve the normal prepare-for-aspirate backlash compensation.
    async with api._backend.motor_current(run_currents={Axis.P_L: config.current}):
        await _move_plunger(
            api,
            bottom + instrument.backlash_distance,
            config.speed,
            tolerance,
            motion,
            "BacklashTakeup",
            config.current,
        )
        await _move_plunger(
            api, bottom, config.speed, tolerance, motion, "BottomReturn", config.current
        )
    instrument.ready_to_aspirate = True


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
    api: OT3API, tip_length: float, check_tip: bool, motion: PlungerRecorder
) -> None:
    instrument = api._pipette_handler.get_pipette(MOUNT)
    spec = api._pipette_handler.plan_ht_pick_up_tip(96)
    # Deliberately use only the internal cam sequence; the fixed fixture replaces
    # spec.z_distance_to_tiprack and spec.ending_z_retract_distance positioning.
    async with api._motion_lock:
        await api._tip_motor_action(MOUNT, spec.tip_action_moves)
    if isinstance(api._backend, OT3Simulator):
        api._backend._update_tip_state(MOUNT, True)
    if check_tip:
        await motion.observe_tip(api, TipStateType.PRESENT)
    api.add_tip(MOUNT, tip_length)
    instrument.set_current_volume(0)
    instrument.ready_to_aspirate = True


async def _eject(api: OT3API, check_tip: bool, motion: PlungerRecorder) -> None:
    spec = api._pipette_handler.plan_ht_drop_tip()
    async with api._motion_lock:
        await api._tip_motor_action(MOUNT, spec.tip_action_moves)
    if isinstance(api._backend, OT3Simulator):
        api._backend._update_tip_state(MOUNT, False)
    if check_tip:
        await motion.observe_tip(api, TipStateType.ABSENT)
    api.remove_tip(MOUNT)


async def _cycle(
    api: OT3API,
    args: argparse.Namespace,
    stage: Callable[[str, Awaitable[None]], Awaitable[None]],
    motion: PlungerRecorder,
) -> None:
    instrument = api._pipette_handler.get_pipette(MOUNT)
    await stage("Prepare", _prepare(api, args.position_tolerance, motion))
    await stage(
        "PickUp",
        _pickup(
            api,
            instrument.active_tip_settings.default_tip_length,
            args.check_tip,
            motion,
        ),
    )

    async def aspirate() -> None:
        spec = api._pipette_handler.plan_check_aspirate(MOUNT, args.volume, args.rate)
        if spec is None:
            raise RuntimeError("Empty aspiration plan")
        await _liquid(api, spec, args.position_tolerance, motion)
        instrument.add_current_volume(spec.volume)

    async def reset() -> None:
        spec = api._pipette_handler.plan_check_dispense(
            MOUNT, args.volume, args.rate, push_out=0, is_full_dispense=True
        )
        if spec is None:
            raise RuntimeError("Empty dispense plan")
        await _liquid(api, spec, args.position_tolerance, motion)
        instrument.remove_current_volume(spec.volume)

    await stage("Aspirate", aspirate())
    await asyncio.sleep(args.hold_time)
    await stage("DispenseReset", reset())
    await stage("Eject", _eject(api, args.check_tip, motion))


def _save(path: Path, result: dict[str, Any]) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(result, indent=2, allow_nan=False), encoding="utf-8"
    )
    temporary.replace(path)


async def _main(args: argparse.Namespace) -> None:
    _validate(args)
    root = (
        args.output_dir
        or data.get_testing_data_directory() / "ninety_six_rail_lifetime_test"
    )
    progress_tag = f"_progress-{args.progress}" if args.progress else ""
    run_path = root / f"{data.create_run_id()}-{uuid4().hex[:8]}{progress_tag}"
    run_path.mkdir(parents=True, exist_ok=False)
    result: dict[str, Any] = {
        "parameters": {
            k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()
        },
        "status": "initializing",
        "attempted_cycles": 0,
        "completed_cycles": 0,
        "phase": "Setup",
        "progress": args.progress,
        "report_schema_version": 2,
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
    started = time.monotonic()
    try:
        with (run_path / "samples.csv").open(
            "w", newline="", encoding="utf-8"
        ) as output, PlungerRecorder(run_path, started, result) as motion:
            writer = csv.writer(output)
            writer.writerow(HEADER)
            api = await helpers_ot3.build_async_ot3_hardware_api(
                is_simulating=args.simulate,
                use_defaults=True,
                stall_detection_enable=True,
                pipette_left="p1000_96_v3.4"
                if args.pipette == 1000
                else "p200_96_v3.1",
            )
            instrument = api._pipette_handler.get_pipette(MOUNT)
            if (
                instrument.config.channels != 96
                or instrument.working_volume != args.pipette
            ):
                raise ValueError("Expected the selected 96-channel model on LEFT mount")
            result["pipette_sn"] = instrument.pipette_id
            if (
                args.expected_sn is not None
                and args.expected_sn != instrument.pipette_id
            ):
                raise ValueError("Pipette SN mismatch")
            # P_L and Q share the left pipette CAN node. The simulator only
            # lists P_L as present; Q availability is established by its home.
            if not api.axis_is_present(Axis.P_L):
                raise RuntimeError("Missing left pipette motor node")
            result["phase"] = "Home"
            _save(summary, result)
            # The 96-channel home flow may also home Q; both P_L and Q are
            # fixture test axes. No mount axis or gantry axis is requested.
            await asyncio.wait_for(api.home([Axis.P_L]), args.action_timeout)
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
                            api._backend.gear_motor_position,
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
