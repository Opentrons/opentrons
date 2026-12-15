"""Gripper Lifetime Test.

Repeatedly picks, holds, and drops with the OT-3 gripper while logging jaw state
and displacement to CSV. Optionally calibrates the gripper against a deck slot
before the cycle loop ("robot" mode).

Stall recovery requires a fixture that always supports the object: open the jaws
before homing and reposition before continuing. Failed recovery, excessive stalls,
or other interruptions abort without further motion or jaw release.

Use --mode rig for a fixed fixture with only G (jaw) and Z_G (lift) motors.
The rig still uses the standard robot electronics, Head tool detection, rear
panel and emergency stop. It does not require X/Y or pipette motors. Rig height
is machine-axis travel down from home, without deck calibration compensation.

Pass --progress 1_4 to append the test progress label and gripper SN to the
original CSV filename. The CSV contents and test cycle behavior are unchanged.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import re
import time
from logging.config import dictConfig
from pathlib import Path
from typing import Dict, Optional, cast

from hardware_testing import data
from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.opentrons_api.helpers_ot3 import build_async_ot3_hardware_api
from opentrons.hardware_control.backends.ot3controller import OT3Controller
from opentrons.hardware_control.backends.types import HWStopCondition
from opentrons.hardware_control.motion_utilities import target_position_from_relative
from opentrons.hardware_control.ot3_calibration import (
    calibrate_gripper,
    calibrate_gripper_jaw,
)
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, GripperProbe, OT3Mount
from opentrons.types import Point
from opentrons_hardware.hardware_control.gripper_settings import set_error_tolerance
from opentrons_shared_data.deck import get_calibration_square_position_in_slot
from opentrons_shared_data.errors.exceptions import StallOrCollisionDetectedError


LOG_CONFIG = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "basic": {"format": "%(asctime)s %(name)s %(levelname)s %(message)s"}
    },
    "handlers": {
        "file_handler": {
            "class": "logging.handlers.RotatingFileHandler",
            "formatter": "basic",
            "filename": "/data/logs/gripper-lifetime.log",
            "maxBytes": 5000000,
            "level": logging.DEBUG,
            "backupCount": 3,
        },
    },
    "loggers": {
        "": {
            "handlers": ["file_handler"],
            "level": logging.DEBUG,
        },
    },
}

# Written once at the top of the CSV with run + gripper Z motion settings
TEST_DETAILS_HEADER = [
    "Robot Name",
    "Test Mode",
    "Grip Force (N)",
    "Hold Time (s)",
    "Slot",
    "Grip Height (mm)",
    "Axis",
    "Max Speed (mm/s)",
    "Acceleration (mm^2/s)",
    "Hold Current (A)",
    "Run Current (A)",
    "Max Speed Discontinuity",
    "Direction Change Speed Discontinuity",
]

# Per pick/hold/drop sample rows
HEADER = [
    "Time",
    "Cycle",
    "Gripper",
    "State",
    "Jaw State",
    "Jaw Displacement",
    "Encoder Position",
    "Stall",
    "Total Stalls",
]

# Gripper mount Z is the only jaw-adjacent axis with gantry motion/current settings.
# Axis.G (jaw) uses duty-cycle force control, not these motion tables.
MOTION_AXES = [Axis.Z_G]
GRIPPER_AXES = [Axis.G, Axis.Z_G]
MAX_STALLS = 3
GRIPPER_PROBES = {
    "Front": GripperProbe.FRONT,
    "Rear": GripperProbe.REAR,
}


def get_robot_name() -> str:
    """Read PRETTY_HOSTNAME from /etc/machine-info on the robot."""
    try:
        with open("/etc/machine-info", "r") as file:
            robot_name = file.read()
        for d in robot_name.split():
            if d.startswith("PRETTY_HOSTNAME"):
                return d.split("=")[1]
        return robot_name.strip() or "UNKNOWN"
    except OSError:
        return "SIMULATION"


def _progress_label(value: str) -> str:
    """Accept a filename progress label such as 1_4."""
    if value not in {"1", "2", "3"} and not re.fullmatch(r"[0-9]+_[0-9]+", value):
        raise argparse.ArgumentTypeError("Progress must be a label such as 1_4 or 1")
    return value


def _batch_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]{1,32}", value):
        raise argparse.ArgumentTypeError("Batch ID must contain 1–32 letters, digits or hyphens")
    return value


def _file_setup(
    grip_force: float, gripper_id: str, progress: str, batch_id: Optional[str] = None
) -> tuple[str, str, str, Path]:
    """Create the CSV run folder/file (header written later after test details)."""
    test_name = "gripper_lifetime_test"
    test_id = data.create_run_id()
    serial = gripper_id
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", serial):
        serial = re.sub(r"[^A-Za-z0-9._-]+", "-", serial).strip("-_.") or "UNKNOWN"
    batch = f"_batch-{_batch_id(batch_id)}" if batch_id is not None else ""
    test_file = data.create_file_name(
        test_name, test_id, f"force_{grip_force}_SN-{serial}_progress-{progress}{batch}_life"
    )
    test_path = data.create_folder_for_test_data(test_name)
    run_path = data.create_folder_for_test_data(test_path / test_id).resolve()
    print(f"FILE PATH = {run_path}")
    print(f"FILE NAME = {test_file}")
    return test_name, test_id, test_file, run_path / test_file


def _write_result_manifest(
    manifest: Path, csv_path: Path, run_id: str, gripper_id: str, progress: str, cycles: int
) -> None:
    """Publish the completed CSV and its checksum in one atomic update."""
    digest = hashlib.sha256()
    size = 0
    with csv_path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    result = {
        "path": str(csv_path),
        "run_id": run_id,
        "sn": gripper_id,
        "progress": progress,
        "cycles": cycles,
        "size": size,
        "sha256": digest.hexdigest(),
    }
    temporary = manifest.with_name(manifest.name + ".tmp")
    temporary.write_text(json.dumps(result), encoding="utf-8")
    temporary.replace(manifest)


def _get_gripper_motion_parameters(api: OT3API) -> Dict[str, list]:
    """Read Z_G motion/current settings for the active gantry load."""
    load = api.gantry_load
    return {
        "max_speed": [
            helpers_ot3.get_gantry_per_axis_setting_ot3(
                api.config.motion_settings.default_max_speed, axis, load
            )
            for axis in MOTION_AXES
        ],
        "accel": [
            helpers_ot3.get_gantry_per_axis_setting_ot3(
                api.config.motion_settings.acceleration, axis, load
            )
            for axis in MOTION_AXES
        ],
        "hold_current": [
            helpers_ot3.get_gantry_per_axis_setting_ot3(
                api.config.current_settings.hold_current, axis, load
            )
            for axis in MOTION_AXES
        ],
        "run_current": [
            helpers_ot3.get_gantry_per_axis_setting_ot3(
                api.config.current_settings.run_current, axis, load
            )
            for axis in MOTION_AXES
        ],
        "max_discontinuity": [
            helpers_ot3.get_gantry_per_axis_setting_ot3(
                api.config.motion_settings.max_speed_discontinuity, axis, load
            )
            for axis in MOTION_AXES
        ],
        "direction_change_discontinuity": [
            helpers_ot3.get_gantry_per_axis_setting_ot3(
                api.config.motion_settings.direction_change_speed_discontinuity,
                axis,
                load,
            )
            for axis in MOTION_AXES
        ],
    }


def _record_test_details(
    test_name: str,
    test_id: str,
    test_file: str,
    robot_name: str,
    mode: str,
    force: float,
    hold_time: float,
    slot: int,
    grip_height_mm: float,
    motion: Dict[str, list],
) -> None:
    """Write run parameters and gripper Z motion settings at the top of the CSV."""
    rows = [
        [TEST_DETAILS_HEADER[0], robot_name],
        [TEST_DETAILS_HEADER[1], mode],
        [TEST_DETAILS_HEADER[2], str(force)],
        [TEST_DETAILS_HEADER[3], str(hold_time)],
        [TEST_DETAILS_HEADER[4], str(slot)],
        [TEST_DETAILS_HEADER[5], str(grip_height_mm)],
        [TEST_DETAILS_HEADER[6]] + [str(Axis.to_kind(axis)) for axis in MOTION_AXES],
        [TEST_DETAILS_HEADER[7]] + [str(v) for v in motion["max_speed"]],
        [TEST_DETAILS_HEADER[8]] + [str(v) for v in motion["accel"]],
        [TEST_DETAILS_HEADER[9]] + [str(v) for v in motion["hold_current"]],
        [TEST_DETAILS_HEADER[10]] + [str(v) for v in motion["run_current"]],
        [TEST_DETAILS_HEADER[11]] + [str(v) for v in motion["max_discontinuity"]],
        [TEST_DETAILS_HEADER[12]]
        + [str(v) for v in motion["direction_change_discontinuity"]],
    ]
    for row in rows:
        data.append_data_to_file(
            test_name=test_name,
            run_id=test_id,
            file_name=test_file,
            data=",".join(row) + "\n",
        )
    print(
        f"Gripper Z motion — max_speed: {motion['max_speed']}, "
        f"accel: {motion['accel']}, hold: {motion['hold_current']}, "
        f"run: {motion['run_current']}\n"
    )


def _record_data(
    api: OT3API,
    test_name: str,
    test_id: str,
    test_file: str,
    gripper_id: str,
    start_time: float,
    cycle: int,
    state: str,
    stall: int = 0,
    total_stalls: int = 0,
) -> None:
    """Append one pick/hold/drop (or stall) sample row to the CSV."""
    try:
        gripper = api._gripper_handler.get_gripper()
        jaw_state = str(gripper.state).split(".")[1]
        jaw_disp = str(gripper.current_jaw_displacement)
    except Exception:
        jaw_state = "UNKNOWN"
        jaw_disp = "UNKNOWN"
    row = [
        str(round((time.time() - start_time) / 60, 3)),
        str(cycle),
        str(gripper_id),
        state,
        jaw_state,
        jaw_disp,
        "(0.0;0.0;0.0)",  # encoder logging not enabled
        str(stall),
        str(total_stalls),
    ]
    data.append_data_to_file(test_name, test_id, test_file, ",".join(row) + "\n")


async def _recover_from_stall(
    api: OT3API, total_stalls: int, mode: str, slot: int, max_stalls: int = MAX_STALLS
) -> None:
    """Unload onto the supporting fixture before any lift or gantry recovery."""
    if max_stalls < 0:
        raise ValueError("Max stalls must be nonnegative (0 means unlimited)")
    if max_stalls and total_stalls > max_stalls:
        raise RuntimeError(f"Total stalls exceeded {max_stalls}")
    print("--STALL RECOVERY: opening jaws onto supporting fixture--")
    # Do not home G/Z_G together: home() lifts Z_G before opening G.
    # home_gripper_jaw() also works when jaw state is not ready for ungrip().
    await api.home_gripper_jaw()
    if mode == "robot":
        # Full homing changes X/Y; restore the test slot before the next pick.
        await _move_above_slot(api, OT3Mount.GRIPPER, slot)
    else:
        await api.home([Axis.Z_G])


async def _move_above_slot(api: OT3API, mount: OT3Mount, slot: int) -> None:
    """Home, then move above the calibration-square center of the test slot."""
    await api.home()
    nominal_center = Point(*get_calibration_square_position_in_slot(slot))
    current_position = await api.gantry_position(mount)
    await api.move_to(mount, nominal_center._replace(z=current_position.z))


async def _get_test_z(api: OT3API, mode: str) -> float:
    """Read lift position without checking absent X/Y motors on a rig."""
    if mode == "rig":
        await api.refresh_positions()
        api._assert_motor_ok([Axis.Z_G])
        return (await api._backend.update_position())[Axis.Z_G]
    pos = await api.current_position_ot3(OT3Mount.GRIPPER, refresh=True)
    return pos[Axis.Z_G]


async def _move_rig_z(api: OT3API, target_z: float) -> None:
    """Move only the lift in machine coordinates, retaining backend protections."""
    low, high = api._backend.axis_bounds[Axis.Z_G]
    if not math.isfinite(target_z) or not low <= target_z <= high:
        raise ValueError(f"Rig Z_G target {target_z} is outside [{low}, {high}] mm")
    # The generic move APIs require X/Y or apply deck attitude compensation.
    # A fixture must never issue X/Y motion, even when their boards are present.
    async with api._motion_lock:
        await api.refresh_positions(acquire_lock=False)
        api._assert_motor_ok([Axis.Z_G])
        if not api._backend.check_encoder_status([Axis.Z_G]):
            raise RuntimeError("Rig Z_G must be homed before moving")
        position = await api._backend.update_position()
        origin = {Axis.Z_G: position[Axis.Z_G]}
        try:
            await api._backend.move(
                origin, {Axis.Z_G: target_z}, 400.0, HWStopCondition.none
            )
        except BaseException:
            api._current_position.clear()
            raise
        await api.refresh_positions(acquire_lock=False)


async def _pick(
    api: OT3API,
    mount: OT3Mount,
    grip_height: Point,
    grip_force: float,
    fast: bool,
    mode: str = "robot",
) -> None:
    """Descend to grip height and close jaws."""
    if mode == "rig":
        await _move_rig_z(api, await _get_test_z(api, mode) - grip_height.z)
    else:
        target = target_position_from_relative(
            mount, grip_height, api._current_position
        )
        await api._move(target)
    if not fast:
        time.sleep(1.0)
    await api.grip(grip_force)


async def _hold(
    api: OT3API,
    mount: OT3Mount,
    hold_time: float,
    fast: bool,
    home_z: float,
    mode: str = "robot",
) -> None:
    """Lift Z to the pre-pick home height while gripping, then optionally wait.

    Move without homing so the jaws stay closed under load. A rig uses only
    the lift's machine coordinate; robot mode uses deck coordinates.
    """
    if mode == "rig":
        await _move_rig_z(api, home_z)
    else:
        pos = await api.current_position_ot3(mount, refresh=True)
        await api.move_to(mount, Point(pos[Axis.X], pos[Axis.Y], home_z))
    if not fast:
        time.sleep(hold_time)


async def _drop(
    api: OT3API,
    mount: OT3Mount,
    grip_height: Point,
    fast: bool,
    mode: str = "robot",
) -> None:
    """Descend to grip height and open jaws."""
    if mode == "rig":
        await _move_rig_z(api, await _get_test_z(api, mode) - grip_height.z)
    else:
        target = target_position_from_relative(
            mount, grip_height, api._current_position
        )
        await api._move(target)
    if not fast:
        time.sleep(1.0)
    await api.ungrip()


async def _calibrate_slot(api: OT3API, slot: int) -> None:
    """Run front/rear jaw probe calibration for the given slot."""
    await api.home()
    offsets: Dict[str, Optional[Point]] = {"Front": None, "Rear": None}
    for position, probe in GRIPPER_PROBES.items():
        await api.home_z()
        input(
            f"Add calibration probe to gripper {position.upper()}, then press ENTER: "
        )
        offsets[position] = await calibrate_gripper_jaw(api, probe, slot)

    front, rear = offsets["Front"], offsets["Rear"]
    assert front is not None and rear is not None
    offset = await calibrate_gripper(api, front, rear)
    print(f"New Gripper Offset: {offset}")
    await api.home_z()
    input("Remove calibration probe, then press ENTER: ")


async def _home_gripper(api: OT3API) -> None:
    await api.home(GRIPPER_AXES)


def _validate_gripper_setup(api: OT3API, mode: str, grip_height: Point) -> None:
    """Reject missing fixture motors and excessive travel before any motion."""
    if not api.has_gripper():
        raise RuntimeError("No gripper detected; check Head and gripper connections")
    if mode == "rig":
        missing = [axis.name for axis in GRIPPER_AXES if not api.axis_is_present(axis)]
        if missing:
            raise RuntimeError(f"Rig requires motors: {', '.join(missing)}")
        low, high = api._backend.axis_bounds[Axis.Z_G]
        home_z = api._backend.home_position()[Axis.Z_G]
        if not low <= home_z - grip_height.z <= high:
            raise ValueError(
                f"Rig height exceeds Z_G machine travel [{low}, {high}] mm"
            )


async def _finish(api: OT3API, completed: bool) -> None:
    """Home only after success; abort without moving or releasing a load."""
    try:
        if completed:
            await _home_gripper(api)
    except BaseException:
        try:
            await api.clean_up()
        except Exception:
            logging.getLogger(__name__).exception(
                "Controller cleanup failed after final homing failed"
            )
        raise
    else:
        await api.clean_up()


async def _main(
    simulate: bool,
    calibrate: bool,
    fast: bool,
    mode: str,
    cycles: int,
    force: float,
    hold_time: float,
    height: int,
    slot: int,
    progress: str,
    expected_sn: Optional[str] = None,
    result_manifest: Optional[Path] = None,
    batch_id: Optional[str] = None,
    max_stalls: int = MAX_STALLS,
) -> None:
    """Set up HW API / CSV, optionally calibrate, then run pick→hold→drop cycles."""
    api: Optional[OT3API] = None
    total_stalls = 0
    completed = False

    if mode == "rig" and calibrate:
        raise ValueError("Deck calibration is only supported in robot mode")
    if height < 0:
        raise ValueError("Height must be zero (mode default) or positive")
    if cycles < 1:
        raise ValueError("Cycles must be positive")
    if max_stalls < 0:
        raise ValueError("Max stalls must be nonnegative (0 means unlimited)")

    try:
        api = await build_async_ot3_hardware_api(
            is_simulating=simulate,
            use_defaults=True,
            stall_detection_enable=True,
            gripper="GRPV1120230327A01" if simulate else None,
        )
        mount = OT3Mount.GRIPPER
        default_height = 125 if mode == "robot" else 100
        grip_height = Point(0, 0, -(height or default_height))
        _validate_gripper_setup(api, mode, grip_height)
        gripper_id = (
            "SIMULATION" if simulate else api._gripper_handler.get_gripper().gripper_id
        )
        if expected_sn is not None and gripper_id != expected_sn:
            raise ValueError(
                f"Gripper SN mismatch: expected {expected_sn}, found {gripper_id}"
            )
        if not simulate:
            await set_error_tolerance(
                cast(OT3Controller, api._backend)._messenger, 15, 15
            )

        test_name, test_id, test_file, csv_path = _file_setup(force, gripper_id, progress, batch_id)

        # Test-details preamble (run params + Z_G motion), then cycle column header
        motion = _get_gripper_motion_parameters(api)
        _record_test_details(
            test_name=test_name,
            test_id=test_id,
            test_file=test_file,
            robot_name=get_robot_name(),
            mode=mode,
            force=force,
            hold_time=hold_time,
            slot=slot,
            grip_height_mm=abs(grip_height.z),
            motion=motion,
        )
        data.append_data_to_file(
            test_name, test_id, test_file, f"Max Stalls,{max_stalls}\n"
        )
        data.append_data_to_file(test_name, test_id, test_file, ",".join(HEADER) + "\n")

        print("\nStarting Gripper Lifetime Test!\n")
        print(f"Stall recovery limit: {max_stalls or 'unlimited'}")
        start_time = time.time()

        if mode == "robot":
            if calibrate:
                await _calibrate_slot(api, slot)
            try:
                await _move_above_slot(api, mount, slot)
            except StallOrCollisionDetectedError:
                total_stalls += 1
                print(f"--STALL moving above slot; total stalls: {total_stalls}--\n")
                await _recover_from_stall(api, total_stalls, mode, slot, max_stalls)

        for cycle in range(1, cycles + 1):
            print(f"\n-> Starting Test Cycle {cycle}/{cycles}")
            phase = "Home"
            try:
                await _home_gripper(api)
                home_z = await _get_test_z(api, mode)

                phase = "Picking"
                await _pick(api, mount, grip_height, force, fast, mode)
                _record_data(
                    api,
                    test_name,
                    test_id,
                    test_file,
                    gripper_id,
                    start_time,
                    cycle,
                    phase,
                    stall=0,
                    total_stalls=total_stalls,
                )
                await api.refresh_positions()
                pick_jaw_disp = (
                    api._gripper_handler.get_gripper().current_jaw_displacement
                )

                phase = "Holding"
                await _hold(api, mount, hold_time, fast, home_z, mode)
                _record_data(
                    api,
                    test_name,
                    test_id,
                    test_file,
                    gripper_id,
                    start_time,
                    cycle,
                    phase,
                    stall=0,
                    total_stalls=total_stalls,
                )
                await api.refresh_positions()
                hold_jaw_disp = (
                    api._gripper_handler.get_gripper().current_jaw_displacement
                )
                if abs(pick_jaw_disp - hold_jaw_disp) > 0.5:
                    raise Exception("Gripper Labware Drop Error")

                phase = "Dropping"
                await _drop(api, mount, grip_height, fast, mode)
                _record_data(
                    api,
                    test_name,
                    test_id,
                    test_file,
                    gripper_id,
                    start_time,
                    cycle,
                    phase,
                    stall=0,
                    total_stalls=total_stalls,
                )
            except StallOrCollisionDetectedError:
                total_stalls += 1
                print(
                    f"--STALL during {phase} (cycle {cycle}); "
                    f"total stalls: {total_stalls}--\n"
                )
                _record_data(
                    api,
                    test_name,
                    test_id,
                    test_file,
                    gripper_id,
                    start_time,
                    cycle,
                    f"Stall-{phase}",
                    stall=1,
                    total_stalls=total_stalls,
                )
                await _recover_from_stall(api, total_stalls, mode, slot, max_stalls)
                # This failed attempt remains in the CSV; start the next cycle.
                continue
        completed = True
    except KeyboardInterrupt:
        print("Test Cancelled!")
        raise
    finally:
        print(f"\nExiting... (total stalls: {total_stalls})")
        if api is not None:
            if not completed:
                print(
                    "Test aborted; no automatic homing or jaw release. "
                    "Support the load before manual recovery."
                )
            try:
                await _finish(api, completed)
            except Exception:
                if completed:
                    raise
                logging.getLogger(__name__).exception(
                    "Controller cleanup failed while aborting test"
                )
    if result_manifest is not None:
        _write_result_manifest(
            result_manifest, csv_path, test_id, gripper_id, progress, cycles
        )
    print("Test Completed!")


if __name__ == "__main__":
    print("\nOT-3 Gripper Lifetime Test\n")
    parser = argparse.ArgumentParser(description="OT-3 Gripper Lifetime Test")
    parser.add_argument(
        "--progress",
        type=_progress_label,
        required=True,
        help="Test progress label for the filename, for example 1_4",
    )
    parser.add_argument('--batch-id', type=_batch_id, help='Shared life/cap/force batch ID')
    parser.add_argument(
        "--expected-sn", help="Serial number expected on the mounted Gripper"
    )
    parser.add_argument(
        "--result-manifest", type=Path, help="Write completed result metadata to this path"
    )
    parser.add_argument(
        "-m",
        "--mode",
        choices=["robot", "rig"],
        default="robot",
        help="robot: deck positioning; rig: fixed fixture with G/Z_G motors only",
    )
    parser.add_argument(
        "-a", "--calibrate", action="store_true", help="Calibrate gripper before cycles"
    )
    parser.add_argument("-c", "--cycles", type=int, default=1, help="Number of cycles")
    parser.add_argument(
        "--max-stalls", type=int, default=MAX_STALLS,
        help="Maximum cumulative stalls before aborting (default: 3; 0: unlimited)",
    )
    parser.add_argument(
        "-f", "--force", type=int, default=20, help="Grip force in Newtons"
    )
    parser.add_argument(
        "-t", "--time", type=int, default=10, help="Hold time in seconds"
    )
    parser.add_argument(
        "-g",
        "--height",
        type=int,
        default=0,
        help="Travel down from home in mm (rig default: 100; robot default: 125)",
    )
    parser.add_argument("-o", "--slot", type=int, default=6, help="Deck slot number")
    parser.add_argument(
        "-z", "--fast", action="store_true", help="Skip hold/settle sleeps"
    )
    parser.add_argument("-s", "--simulate", action="store_true", help="Simulate")
    args = parser.parse_args()
    if args.simulate:
        logging.basicConfig(level=logging.WARNING)
    else:
        dictConfig(LOG_CONFIG)

    asyncio.run(
        _main(
            simulate=args.simulate,
            calibrate=args.calibrate,
            fast=args.fast,
            mode=args.mode,
            cycles=args.cycles,
            force=args.force,
            hold_time=args.time,
            height=args.height,
            slot=args.slot,
            progress=args.progress,
            expected_sn=args.expected_sn,
            result_manifest=args.result_manifest,
            batch_id=args.batch_id,
            max_stalls=args.max_stalls,
        )
    )
