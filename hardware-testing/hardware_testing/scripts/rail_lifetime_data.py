"""Pipette-only motion evidence for fixed-fixture lifetime tests."""

import argparse
import csv
import json
import logging
import math
import time
import traceback
from functools import partial
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from opentrons.hardware_control.backends.types import HWStopCondition
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.motion_utilities import (
    machine_from_deck,
    target_position_from_absolute,
)
from opentrons.types import Point
from opentrons.protocol_engine.resources.pipette_data_provider import (
    get_latest_tip_overlap_before_version,
    validate_and_default_tip_overlap_version,
)
from opentrons_shared_data.labware import load_definition
from opentrons.hardware_control.types import Axis, CriticalPoint, OT3Mount, TipStateType


MOVE_HEADER = [
    "utc_time",
    "elapsed_s",
    "cycle",
    "phase",
    "step",
    "axis",
    "direction",
    "target_mm",
    "start_motor_mm",
    "start_encoder_mm",
    "start_motor_valid",
    "start_encoder_valid",
    "end_motor_mm",
    "end_encoder_mm",
    "end_motor_valid",
    "end_encoder_valid",
    "end_error_mm",
    "end_max_position_error_mm",
    "last_known_motor_mm",
    "last_known_encoder_mm",
    "last_known_elapsed_s",
    "end_sample_available",
    "move_issued",
    "move_duration_s",
    "duration_s",
    "speed_mm_s",
    "acceleration_mm_s2",
    "run_current_setpoint_a",
    "position_tolerance_mm",
    "commanded_travel_mm",
    "observed_encoder_travel_mm",
    "cumulative_commanded_travel_mm",
    "cumulative_observed_encoder_travel_mm",
    "baseline_encoder_delta_mm",
    "baseline_duration_delta_s",
    "status",
    "error",
    "error_details_json",
]


def progress_label(value: str) -> str:
    """Accept the same lifetime stage labels as the gantry tests."""
    if value not in {"1_4", "1_2", "3_4", "1_1", "1"}:
        raise argparse.ArgumentTypeError("Progress must be 1_4, 1_2, 3_4, or 1_1")
    return "1_1" if value == "1" else value


def save_json(path: Path, value: dict[str, Any]) -> None:
    """Replace a JSON report atomically."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def error_details(exc: BaseException, depth: int = 0) -> dict[str, Any]:
    """Keep API codes, firmware details and nested exceptions when supplied."""
    code = getattr(exc, "code", None)
    result: dict[str, Any] = {
        "type": type(exc).__name__,
        "message": str(exc),
        "code": getattr(getattr(code, "value", None), "code", None),
        "code_name": getattr(code, "name", None),
        "detail": getattr(exc, "detail", {}),
    }
    if depth < 8:
        result["wrapping"] = [
            error_details(e, depth + 1) for e in getattr(exc, "wrapping", [])
        ]
        cause = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
        if cause is not None:
            result["cause"] = error_details(cause, depth + 1)
    # Preserve unfamiliar detail payloads without breaking the fault report.
    return json.loads(json.dumps(result, default=str))


async def plunger_position(
    api: OT3API, recorder: "PlungerRecorder | None" = None
) -> tuple[float, float]:
    """Save fresh position feedback before checking its validity."""
    await api.refresh_positions(acquire_lock=False)
    axis = recorder.plunger_axis if recorder is not None else Axis.P_L
    motor = (await api._backend.update_position())[axis]
    encoder = (await api._backend.update_encoder_position())[axis]
    if recorder is not None:
        recorder.last_position = {
            "motor_mm": motor if math.isfinite(motor) else None,
            "encoder_mm": encoder if math.isfinite(encoder) else None,
            "motor_valid": api.motor_status_ok(axis),
            "encoder_valid": api.encoder_status_ok(axis),
            "elapsed_s": time.monotonic() - recorder.started,
        }
    api._assert_motor_ok([axis])
    if not api.encoder_status_ok(axis):
        raise RuntimeError("Plunger encoder position invalid")
    if not math.isfinite(motor) or not math.isfinite(encoder):
        raise RuntimeError("Nonfinite plunger position")
    return motor, encoder


def resolve_safe_height(
    api: OT3API,
    args: argparse.Namespace,
    mount: OT3Mount,
    *,
    clear_tips: bool = True,
) -> dict[str, Any]:
    """Resolve carry clearance and native return-to-rack geometry before movement."""
    instrument = api._pipette_handler.get_pipette(mount)
    length = instrument.active_tip_settings.default_tip_length
    if not math.isfinite(length) or length <= 0:
        raise ValueError("System tip length must be finite and positive")
    name = f"opentrons_flex_96_tiprack_{args.pipette}ul"
    definition = load_definition(name, 1)
    rack_length = definition["parameters"]["tipLength"]
    version = validate_and_default_tip_overlap_version(None)
    overlaps = get_latest_tip_overlap_before_version(instrument.tip_overlap, version)
    overlap = overlaps.get(f"opentrons/{name}/1", overlaps["default"])
    effective_length = rack_length - overlap
    scale = instrument.active_tip_settings.default_return_tip_height
    # Protocol Engine returns the tip end to well.top(-rack_length * scale).
    # Convert that tip-end location back to a nozzle-only machine Z target.
    args.effective_tip_length = effective_length
    args.return_height = args.pickup_height - effective_length + rack_length * scale
    maximum = args.pickup_height - (length if clear_tips else 0.0) - args.clearance
    source = "explicit_machine_height"
    if args.safe_height is None:
        args.safe_height = maximum if clear_tips else min(args.return_height, maximum)
        source = (
            "full_tip_clearance"
            if clear_tips
            else "system_return_tip_with_nozzle_clearance"
        )
    low, high = api._backend.axis_bounds[Axis.by_mount(mount)]
    if not math.isfinite(args.safe_height) or not max(
        0.0, low
    ) <= args.safe_height <= min(high, maximum):
        raise ValueError(
            f"Safe Z {args.safe_height} violates fixture clearance; must be within [{max(0.0, low)}, {min(high, maximum)}] mm"
        )
    if (
        not all(math.isfinite(v) for v in (effective_length, scale, args.return_height))
        or not 0 < effective_length <= rack_length
        or not 0 < scale < 1
        or not low <= args.return_height < min(high, args.pickup_height)
    ):
        raise ValueError(
            "Invalid system return-tip geometry; nozzle must remain above the rack"
        )
    return {
        "safe_machine_z_mm": args.safe_height,
        "safe_height_source": source,
        "full_tip_clearance_required": clear_tips,
        "nozzle_above_rack_at_safe_height_mm": args.pickup_height - args.safe_height,
        "tip_end_above_rack_at_safe_height_mm": args.pickup_height
        - args.safe_height
        - effective_length,
        "liquid_machine_z_mm": args.safe_height,
        "eject_machine_z_mm": args.return_height,
        "eject_height_source": "system_return_tip",
        "return_tip_length_scale": scale,
        "tip_overlap_version_limit": version,
        "tip_overlap_mm": overlap,
        "effective_tip_length_mm": effective_length,
        "rack_tip_length_mm": rack_length,
        "parking_machine_z_mm": args.safe_height,
        "full_tip_length_mm": length,
        "minimum_tip_clearance_mm": args.clearance if clear_tips else None,
        "minimum_nozzle_clearance_mm": args.clearance if not clear_tips else None,
    }


def resolve_pickup_height(
    api: OT3API, args: argparse.Namespace, mount: OT3Mount, adapter: str | None = None
) -> dict[str, Any]:
    """Convert official tiprack well top to the selected Z axis without homing or moving X/Y."""
    z_axis = Axis.by_mount(mount)
    if args.pickup_height is not None:
        return {"source": "explicit_machine_height", "machine_z_mm": args.pickup_height}
    attitude = api._robot_calibration.deck_calibration.attitude
    if any(not math.isclose(attitude[2][i], 0.0, abs_tol=1e-9) for i in (0, 1)):
        raise ValueError(
            "System deck tilt requires a known X/Y location; supply a measured --pickup-height for this fixed fixture"
        )
    name = f"opentrons_flex_96_tiprack_{args.pipette}ul"
    definition = load_definition(name, 1)
    well = definition["wells"]["A1"]
    top = definition["cornerOffsetFromSlot"]["z"] + well["z"] + well["depth"]
    support_height = 0.0
    if adapter is not None:
        support = load_definition(adapter, 1)
        support_height = (
            support["cornerOffsetFromSlot"]["z"]
            + support["dimensions"]["zDimension"]
            - definition["stackingOffsetWithLabware"][adapter]["z"]
        )
        top += support_height
    target = target_position_from_absolute(
        mount,
        Point(0, 0, top),
        partial(api.critical_point_for, cp_override=CriticalPoint.NOZZLE),
        Point(*api.config.left_mount_offset),
        Point(*api.config.right_mount_offset),
        Point(*api.config.gripper_mount_offset),
    )
    machine = machine_from_deck(
        target, attitude, api._robot_calibration.carriage_offset, "OT-3 Standard"
    )
    height = machine[z_axis]
    if not math.isfinite(height) or height <= 0:
        raise ValueError(f"Invalid system pickup height: {height}")
    args.pickup_height = height
    return {
        "source": "system_geometry_standard_deck_plane",
        "tiprack": name,
        "adapter": adapter,
        "support_height_mm": support_height,
        "definition_version": 1,
        "well": "A1",
        "deck_top_mm": top,
        "machine_z_mm": height,
    }


async def z_position(
    api: OT3API,
    mount: OT3Mount = OT3Mount.LEFT,
    *,
    evidence: dict[str, Any] | None = None,
    allow_contact_resync: bool = False,
) -> tuple[float, float]:
    """Read and validate the selected fixture lift feedback."""
    z_axis = Axis.by_mount(mount)
    await api.refresh_positions(acquire_lock=False)
    motor = (await api._backend.update_position())[z_axis]
    encoder = (await api._backend.update_encoder_position())[z_axis]
    snapshot = {
        "axis": z_axis.name,
        "motor_mm": motor if math.isfinite(motor) else None,
        "encoder_mm": encoder if math.isfinite(encoder) else None,
        "motor_valid": api.motor_status_ok(z_axis),
        "encoder_valid": api.encoder_status_ok(z_axis),
        "utc_time": datetime.now(timezone.utc).isoformat(),
    }
    if evidence is not None:
        evidence["last_z_position"] = snapshot
    if not api.encoder_status_ok(z_axis):
        raise RuntimeError("Z encoder position invalid")
    if not math.isfinite(motor) or not math.isfinite(encoder):
        raise RuntimeError("Nonfinite Z position")
    if (
        allow_contact_resync
        and not api.motor_status_ok(z_axis)
        and evidence is not None
    ):
        low, high = api._backend.axis_bounds[z_axis]
        contact = evidence.get("last_z_move", {})
        start, target = contact.get("start_motor_mm"), contact.get("target_mm")
        margin = contact.get("tolerance_mm", 0.0)
        within_press = (
            contact.get("expected_contact")
            and contact.get("issued")
            and start is not None
            and target is not None
            and min(start, target) - margin <= encoder <= max(start, target) + margin
        )
        if (
            within_press
            and low <= encoder <= high
            and evidence.get("z_contact_resync_count", 0) < 3
        ):
            # Only the caller's immediately preceding successful contact press
            # permits this. Never replay motion or home an axis after a fault.
            evidence["z_contact_resync_count"] = (
                evidence.get("z_contact_resync_count", 0) + 1
            )
            evidence["last_z_contact_resync"] = dict(snapshot)
            print(
                f"Z contact position resync: {z_axis.name}; count={evidence['z_contact_resync_count']}",
                flush=True,
            )
            await api._update_position_estimation([z_axis])
            return await z_position(api, mount, evidence=evidence)
    api._assert_motor_ok([z_axis])
    return motor, encoder


async def move_z(
    api: OT3API,
    target: float,
    speed: float,
    tolerance: float,
    expect_stalls: bool = False,
    mount: OT3Mount = OT3Mount.LEFT,
    *,
    evidence: dict[str, Any] | None = None,
    warn_on_position_error: bool = False,
) -> None:
    """Move only the selected lift in machine coordinates with position checks."""
    z_axis = Axis.by_mount(mount)
    if evidence is not None:
        evidence["last_z_move"] = {
            "target_mm": target,
            "speed_mm_s": speed,
            "expected_contact": expect_stalls,
            "axis": z_axis.name,
            "tolerance_mm": tolerance,
            "issued": False,
        }
    low, high = api._backend.axis_bounds[z_axis]
    if not math.isfinite(target) or not low <= target <= high:
        raise ValueError(f"Z target {target} outside [{low}, {high}]")
    async with api._motion_lock:
        motor, _ = await z_position(api, mount, evidence=evidence)
        if evidence is not None:
            evidence["last_z_move"]["start_motor_mm"] = motor
        if not math.isclose(motor, target, abs_tol=1e-9):
            if evidence is not None:
                evidence["last_z_move"]["issued"] = True
            await api._backend.move(
                {z_axis: motor},
                {z_axis: target},
                speed,
                HWStopCondition.stall if expect_stalls else HWStopCondition.none,
            )
        if expect_stalls:
            # Contact stalls are part of native press-fit pickup. Restore the
            # motor estimate from the encoder before commanding the retract.
            await api._update_position_estimation([z_axis])
        motor, encoder = await z_position(
            api, mount, evidence=evidence, allow_contact_resync=expect_stalls
        )
        if (
            not expect_stalls
            and max(abs(motor - encoder), abs(target - encoder), abs(target - motor))
            > tolerance
        ):
            message = (
                f"Z position error: target={target}, motor={motor}, encoder={encoder}"
            )
            if not warn_on_position_error:
                raise RuntimeError(message)
            logging.getLogger(__name__).warning(message)


class PlungerRecorder:
    """Write each selected-plunger submove and keep bounded per-step reference statistics."""

    def __init__(
        self,
        path: Path,
        started: float,
        result: dict[str, Any],
        mount: OT3Mount = OT3Mount.LEFT,
        *,
        warn_on_position_error: bool = False,
    ) -> None:
        """Initialize run-local references and travel counters."""
        self.path = path
        self.started = started
        self.result = result
        self.warn_on_position_error = warn_on_position_error
        self.mount = mount
        self.plunger_axis = Axis.of_main_tool_actuator(mount)
        result["mount"] = mount.name.lower()
        result["plunger_axis"] = self.plunger_axis.name
        self.last_position: dict[str, Any] = {}
        self.tip_observation: dict[str, Any] = {}
        self.tip_counts = {"matched": 0, "mismatched": 0}
        result["tip_checks"] = self.tip_counts
        self.output: TextIO | None = None
        self.writer: Any = None
        self.stats: dict[str, Any] = {
            "scope": f"{self.plunger_axis.name} commanded submoves; excludes homing, Z and Q",
            "reference_kind": "first successful issued move per step; not a validated healthy baseline",
            "position_tolerance_kind": (
                "motion warning threshold"
                if warn_on_position_error
                else "motion stop threshold; not a validated rail acceptance limit"
            ),
            "commanded_travel_mm": 0.0,
            "observed_encoder_travel_mm": 0.0,
            "moves_without_valid_travel_feedback": 0,
            "steps": {},
        }
        result["plunger_motion"] = self.stats

    def __enter__(self) -> "PlungerRecorder":
        """Open and flush the submove report header."""
        self.output = (self.path / "plunger_moves.csv").open(
            "w", newline="", encoding="utf-8"
        )
        self.writer = csv.DictWriter(self.output, fieldnames=MOVE_HEADER)
        self.writer.writeheader()
        self.output.flush()
        return self

    def __exit__(self, *args: Any) -> None:
        """Close the submove report even when a motion fails."""
        if self.output is not None:
            self.output.close()

    def save_fault(self, exc: BaseException) -> None:
        """Persist known evidence without requesting more CAN feedback."""
        fault = {
            "utc_time": datetime.now(timezone.utc).isoformat(),
            "cycle": self.result["attempted_cycles"],
            "phase": self.result["phase"],
            "mount": self.mount.name.lower(),
            "plunger_axis": self.plunger_axis.name,
            "last_known_plunger_position": self.last_position,
            "error_details": error_details(exc),
            "traceback": "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            ),
            "last_plunger_move": self.result.get("last_plunger_move"),
            "last_z_position": self.result.get("last_z_position"),
            "last_z_move": self.result.get("last_z_move"),
            "pickup_substep": self.result.get("pickup_substep"),
            "z_contact_resync_count": self.result.get("z_contact_resync_count", 0),
            "last_z_contact_resync": self.result.get("last_z_contact_resync"),
        }
        self.result["error_details"] = fault["error_details"]
        save_json(self.path / "fault.json", fault)

    async def observe_tip(self, api: OT3API, expected: TipStateType) -> None:
        """Record sensor mismatches as warnings; retain hardware error handling."""
        actual = await api.get_tip_presence_status(self.mount)
        matches = actual == expected
        self.tip_observation = {
            "expected": expected.name,
            "actual": actual.name,
            "result": "MATCH" if matches else "MISMATCH",
        }
        self.tip_counts["matched" if matches else "mismatched"] += 1
        print(
            f"Tip check {'OK' if matches else 'WARNING'}: cycle={self.result['attempted_cycles']} "
            f"phase={self.result['phase']} expected={expected.name} actual={actual.name}",
            flush=True,
        )

    async def move(
        self,
        api: OT3API,
        target: float,
        speed: float,
        tolerance: float,
        low: float,
        high: float,
        current: float,
        acceleration: float,
        step: str,
    ) -> None:
        """Record a move, including partial evidence on failure or cancellation."""
        started = time.monotonic()
        row: dict[str, Any] = {
            "cycle": self.result["attempted_cycles"],
            "phase": self.result["phase"],
            "step": step,
            "axis": self.plunger_axis.name,
            "target_mm": target,
            "speed_mm_s": speed,
            "acceleration_mm_s2": acceleration,
            "run_current_setpoint_a": current,
            "position_tolerance_mm": tolerance,
            "move_issued": False,
            "end_sample_available": False,
            "commanded_travel_mm": 0.0,
            "observed_encoder_travel_mm": None,
            "status": "FAIL",
            "error": "",
        }
        details: dict[str, Any] = {}
        move_duration = None
        try:
            if not math.isfinite(target) or not low <= target <= high:
                raise ValueError(
                    f"Plunger target {target} outside pipette travel [{low}, {high}]"
                )
            async with api._motion_lock:
                motor, encoder = await plunger_position(api, self)
                row.update(
                    start_motor_mm=motor,
                    start_encoder_mm=encoder,
                    start_motor_valid=self.last_position["motor_valid"],
                    start_encoder_valid=self.last_position["encoder_valid"],
                )
                delta = target - motor
                row["direction"] = (
                    "positive"
                    if delta > 1e-9
                    else "negative"
                    if delta < -1e-9
                    else "stationary"
                )
                if not math.isclose(motor, target, abs_tol=1e-9):
                    row["move_issued"] = True
                    row["commanded_travel_mm"] = abs(delta)
                    self.stats["commanded_travel_mm"] += abs(delta)
                    move_started = time.monotonic()
                    try:
                        await api._backend.move(
                            {self.plunger_axis: motor},
                            {self.plunger_axis: target},
                            speed,
                            HWStopCondition.none,
                        )
                    finally:
                        move_duration = time.monotonic() - move_started
                before_feedback = self.last_position
                try:
                    motor, encoder = await plunger_position(api, self)
                finally:
                    if self.last_position is not before_feedback:
                        row["end_sample_available"] = True
                        row["end_motor_mm"] = self.last_position["motor_mm"]
                        row["end_encoder_mm"] = self.last_position["encoder_mm"]
                        row["end_motor_valid"] = self.last_position["motor_valid"]
                        row["end_encoder_valid"] = self.last_position["encoder_valid"]
                error = max(
                    abs(motor - encoder), abs(target - encoder), abs(target - motor)
                )
                row["end_max_position_error_mm"] = error
                row["status"] = "OK" if row["move_issued"] else "SKIPPED"
                if error > tolerance:
                    message = f"Plunger position error: target={target}, motor={motor}, encoder={encoder}"
                    if not self.warn_on_position_error:
                        raise RuntimeError(message)
                    row.update(status="WARN", error=message)
                    logging.getLogger(__name__).warning(message)
        except BaseException as exc:
            row["status"] = "FAIL"
            row["error"] = f"{type(exc).__name__}: {exc}"
            details = error_details(exc)
            raise
        finally:
            end_motor, end_encoder = row.get("end_motor_mm"), row.get("end_encoder_mm")
            if end_motor is not None and end_encoder is not None:
                row["end_error_mm"] = end_motor - end_encoder
                row["end_max_position_error_mm"] = max(
                    abs(end_motor - end_encoder),
                    abs(target - end_encoder),
                    abs(target - end_motor),
                )
            if row["move_issued"]:
                if (
                    end_encoder is not None
                    and row.get("start_encoder_valid")
                    and row.get("end_encoder_valid")
                ):
                    travel = abs(end_encoder - row["start_encoder_mm"])
                    row["observed_encoder_travel_mm"] = travel
                    self.stats["observed_encoder_travel_mm"] += travel
                else:
                    self.stats["moves_without_valid_travel_feedback"] += 1
            row.update(
                utc_time=datetime.now(timezone.utc).isoformat(),
                elapsed_s=round(time.monotonic() - self.started, 6),
                duration_s=time.monotonic() - started,
                move_duration_s=move_duration,
                last_known_motor_mm=self.last_position.get("motor_mm"),
                last_known_encoder_mm=self.last_position.get("encoder_mm"),
                last_known_elapsed_s=self.last_position.get("elapsed_s"),
                cumulative_commanded_travel_mm=self.stats["commanded_travel_mm"],
                cumulative_observed_encoder_travel_mm=self.stats[
                    "observed_encoder_travel_mm"
                ],
                error_details_json=json.dumps(details, ensure_ascii=False),
            )
            self._update_reference(row)
            self.result["last_plunger_move"] = row
            self.writer.writerow(row)
            assert self.output is not None
            self.output.flush()

    def _update_reference(self, row: dict[str, Any]) -> None:
        """Compare like-for-like submoves with this run's first successful move."""
        steps = self.stats["steps"]
        key = f"{row['phase']}/{row['step']}"
        stats = steps.setdefault(
            key, {"successful_moves": 0, "failed_moves": 0, "skipped_moves": 0}
        )
        if row.get("end_max_position_error_mm") is not None:
            stats["end_max_position_error_mm"] = max(
                stats.get("end_max_position_error_mm", 0.0),
                row["end_max_position_error_mm"],
            )
        if row["status"] == "FAIL":
            stats["failed_moves"] += 1
        elif row["status"] == "WARN":
            stats["warning_moves"] = stats.get("warning_moves", 0) + 1
        elif row["status"] == "SKIPPED":
            stats["skipped_moves"] += 1
        else:
            stats["successful_moves"] += 1
            reference = stats.setdefault(
                "reference",
                {
                    "cycle": row["cycle"],
                    "start_encoder_mm": row["start_encoder_mm"],
                    "end_encoder_mm": row["end_encoder_mm"],
                    "target_mm": row["target_mm"],
                    "speed_mm_s": row["speed_mm_s"],
                    "acceleration_mm_s2": row["acceleration_mm_s2"],
                    "run_current_setpoint_a": row["run_current_setpoint_a"],
                    "move_duration_s": row["move_duration_s"],
                },
            )
            # Only compare timing when travel and commanded settings match.
            same_conditions = all(
                math.isclose(row[field], reference[field], abs_tol=1e-6)
                for field in (
                    "start_encoder_mm",
                    "target_mm",
                    "speed_mm_s",
                    "acceleration_mm_s2",
                    "run_current_setpoint_a",
                )
            )
            row["baseline_encoder_delta_mm"] = (
                row["end_encoder_mm"] - reference["end_encoder_mm"]
            )
            if same_conditions:
                row["baseline_duration_delta_s"] = (
                    row["move_duration_s"] - reference["move_duration_s"]
                )
