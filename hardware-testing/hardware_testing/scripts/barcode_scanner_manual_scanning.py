"""Y-axis barcode scanning test.

Homes the Flex, moves the selected mount to a start pose above deck slot 2,
then disengages the Y axis so an operator can slide the gantry by hand. While
Y is free, the attached barcode scanner is polled and each read is printed
with the mount's encoder position (not the last commanded gantry target).

A CSV under /data/barcode_data/ records the start pose, the camera pose for
the chosen mount height, and column headers. --mount-height picks which
camera offset is used (tall, short, or really_short).
"""

import argparse
import asyncio
import sys
from typing import AsyncIterator, Awaitable, List, Optional, Sequence, TextIO
from datetime import datetime
from pathlib import Path

from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import OT3Mount, Axis, CriticalPoint
from opentrons.types import Point
from hardware_testing.opentrons_api import helpers_ot3
from opentrons_shared_data.deck import get_calibration_square_position_in_slot
import termios
import tty
import csv
import os
import select


# Added to the slot-2 calibration-square center to place the mount where the
# operator begins the hand-swept Y travel.
# STARTING_POSITION_OFFSET = Point(x=5, y=95, z=0) For slot 2 vertical capture
STARTING_POSITION_OFFSET = Point(x=0, y=0, z=-55) # for slot 7 horizontal capture
GRIPPER_STARTING_POSITION_OFFSET = Point(x=0, y=0, z=-22.5)

# Last successful read and the encoder pose captured with it.
SCANNED_BARCODES = {
    "Barcode": None,
    "X": None,
    "Y": None,
    "Z": None
}

# Camera / scanner poses relative to the same slot center, one per mount height.
CAMERA_POS_OFFSET = {
    "tall": Point(x=5, y=60, z=245),
    "short": Point(x=5, y=60, z=180),
    "really_short": Point(x=5, y=60, z=135),
    "horizontal": Point(x=0, y=0, z=194)
}

def getch() -> str:
    """Read one raw keypress from stdin without waiting for Enter.

    Terminal settings are restored before the character is returned.
    """
    ch = ""
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
    return ch

def _quit_key_pressed() -> bool:
    """Return True if the operator has pressed 'q', without waiting for a key.

    Requires stdin in cbreak mode (set in `continuous_scan`). Reads the byte
    with os.read so it is not held in Python's stdin buffer.
    """
    fd = sys.stdin.fileno()
    readable, _, _ = select.select([fd], [], [], 0)
    if readable:
        return os.read(fd, 1).lower() == b"q"
    return False


async def _scan_barcode(api: OT3API) -> Optional[str]:  # noqa: ANN001
    """Trigger one scan on the first attached peripheral (the barcode scanner)."""
    scanner = api.attached_peripherals[0]
    return await scanner.scan_barcode()


async def _read_encoder_point(api: OT3API, mount: OT3Mount) -> Point:
    """Return the mount's nozzle encoder position in deck coordinates.

    `api.encoder_current_position_ot3` cannot be used while Y is disengaged: it
    asserts the motor-ok flag of X, Y and the mount's Z axis, and the firmware
    clears that flag when a motor is disabled (PositionUnknownError). This
    refreshes the cached encoder positions and reads them directly instead.
    """
    if mount == OT3Mount.GRIPPER:
        cp = CriticalPoint.GRIPPER_JAW_CENTER
    else:
        cp = CriticalPoint.NOZZLE
    await api.refresh_positions()
    position = api._effector_pos_from_carriage_pos(
        mount, api._encoder_position, cp
    )
    return Point(
        x=position[Axis.X], y=position[Axis.Y], z=position[Axis.by_mount(mount)]
    )


async def get_slot_center(api: OT3API, mount: OT3Mount, slot: int, position: float) -> Point:
    """Return the calibration-square center of `slot` at the given Z."""
    nominal_center = Point(*get_calibration_square_position_in_slot(slot))
    return Point(x=nominal_center.x, y=nominal_center.y, z=position)


async def find_start_position(api: OT3API, writer: csv.writer, datafile: TextIO) -> Point:
    """Poll the scanner until a barcode is read, storing encoder XYZ with it.

    Not called from `_main`. Kept as an earlier "scan until we see a code"
    approach; the live test uses `continuous_scan` instead.
    """
    scan_not_complete = True
    while scan_not_complete:
        barcode = await api.scan_barcode(api)
        
        
        await api._cache_encoder_position()
        print(f"encoder position: {api._current_encoder_position}")
        # Encoder position tracks where the mount physically is after a hand move.
        encoder_position = await api.encoder_current_position_ot3(mount=OT3Mount.LEFT,
                                                                critical_point=CriticalPoint.NOZZLE,
                                                                refresh=True)
        print(f"encoder position: {encoder_position}")
        encoder_point = Point(x=encoder_position[Axis.X], 
                                y=encoder_position[Axis.Y], 
                                z=encoder_position[Axis.Z_L])
        SCANNED_BARCODES["Barcode"] = barcode
        SCANNED_BARCODES["X"] = encoder_point.x
        SCANNED_BARCODES["Y"] = encoder_point.y
        SCANNED_BARCODES["Z"] = encoder_point.z
        print(f"Barcode: {barcode}, encoder position: {encoder_point}")
        if barcode is not None:
            scan_not_complete = False

async def continuous_scan(api: OT3API, writer: csv.writer, datafile: TextIO, mount: OT3Mount):
    """Scan until the operator presses 'q', printing each barcode and encoder pose.

    stdin is put in cbreak mode so a keypress is seen without pressing Enter.
    Terminal settings are always restored on the way out, including on Ctrl+C.
    """
    scanned_barcodes = []
    current_barcode = ""
    # Bind the module-level helper so each iteration can call api.scan_barcode.
    api.scan_barcode = _scan_barcode
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)

    print("\nBarcode scanner ACTIVE")
    print("Scan barcodes continuously.")
    print("Press 'q' to stop scanning.\n")

    try:
        tty.setcbreak(fd)

        while True:
            # Check the keyboard first so 'q' stops the loop between scans.
            if _quit_key_pressed():
                print("\nStopping scanner...")
                break

            # One peripheral scan, then the nozzle encoder pose at that moment.
            barcode = await api.scan_barcode(api)
            encoder_point = await _read_encoder_point(api, mount)
            SCANNED_BARCODES["Barcode"] = barcode
            SCANNED_BARCODES["X"] = encoder_point.x
            SCANNED_BARCODES["Y"] = encoder_point.y
            SCANNED_BARCODES["Z"] = encoder_point.z
            print(f"Barcode: {barcode}, encoder position: {encoder_point}")
            writer.writerow([encoder_point.x, encoder_point.y, encoder_point.z, barcode])
            datafile.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

    print(f"\nTotal barcodes scanned: {len(scanned_barcodes)}")

    return scanned_barcodes

async def find_zero_position(api: OT3API) -> Point:
    """Find the zero position of the Y axis."""
    while True:
        barcode = await api.scan_barcode(api)
        encoder_position = await api.encoder_current_position(mount=OT3Mount.LEFT,
                                                                critical_point=CriticalPoint.NOZZLE)
        encoder_point = Point(x=encoder_position[Axis.X], 
                                y=encoder_position[Axis.Y], 
                                z=encoder_position[Axis.Z_L])
        SCANNED_BARCODES["Barcode"] = barcode
        SCANNED_BARCODES["X"] = encoder_point.x
        SCANNED_BARCODES["Y"] = encoder_point.y
        SCANNED_BARCODES["Z"] = encoder_point.z
        print(f"Barcode: {barcode}, encoder position: {encoder_point}")
        if barcode is not None:
            scan_not_complete = False

async def _main() -> None:
    """Home, move to the start pose, release Y, and scan while the operator sweeps."""
    increment = args.increment
    which_barcode_mount = args.mount_height
    api = await helpers_ot3.build_async_ot3_hardware_api(
        is_simulating=args.simulate, use_defaults=True
    )
    await api.cache_instruments()
    await api.home()
    await api._cache_encoder_position()
    print(f"encoder position: {api._encoder_position}")

    checked_mount = OT3Mount.from_mount(mount)
    # Z of the homed mount is reused as the slot-center height before offsets.
    home_pos = await api.gantry_position(mount=checked_mount, 
                                            refresh=True)
    print(f"home position = {home_pos}")
    deck_slot_center = await get_slot_center(api, 
                                                mount, 
                                                slot=8, 
                                                position=home_pos.z)
    
    camera_pos = deck_slot_center + CAMERA_POS_OFFSET[which_barcode_mount]
    # On-robot log directory. Filename includes mount, timestamp, and angle.
    directory = "/data/barcode_data/"
    timestamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    file_name = f"barcode_data_{args.mount}_mount_{timestamp}_angle_{args.angle}.csv"
    result_file_path = Path(directory) / file_name
    if mount == OT3Mount.GRIPPER:
        cp = CriticalPoint.GRIPPER_JAW_CENTER
        starting_position = deck_slot_center + STARTING_POSITION_OFFSET
        
        grip_location = deck_slot_center + Point(x=0, y=0, z=-160.5)
        print(f"starting position: {starting_position}")
        await api.ungrip()
        await api.move_to(mount=OT3Mount.GRIPPER, 
                 abs_position = deck_slot_center,
                 critical_point=cp)
        await api.move_to(mount=OT3Mount.GRIPPER, 
                 abs_position = grip_location,
                 critical_point=cp)
        await api.grip()
        new_starting_position  = deck_slot_center + GRIPPER_STARTING_POSITION_OFFSET
        await api.move_to(mount=mount, 
                 abs_position = new_starting_position,
                 critical_point=cp)
    else:
        cp = CriticalPoint.NOZZLE
        starting_position = deck_slot_center + STARTING_POSITION_OFFSET
        print(f"starting position: {starting_position}")
        await api.move_to(mount=mount, 
                 abs_position = starting_position,
                 critical_point=cp)

    with open(result_file_path, "w", newline="") as datafile:
        writer = csv.writer(datafile)
        writer.writerow([f"starting position = {starting_position}"])
        writer.writerow([f"camera position = {camera_pos}"])
        writer.writerow(["X", "Y", "Z", "barcode"])
        writer.writerow(["X", "Y", "Z", "Barcode"])
        datafile.flush()
        while True:
            # Drop Y holding torque so the gantry can be pushed along Y by hand.
            await api.disengage_axes([Axis.X, Axis.Y])
            # Scan prints to the console; rows are not written to the CSV yet.
            await continuous_scan(api, writer, datafile, mount)
            await api.engage_axes([Axis.X, Axis.Y])
            await api.home([Axis.X, Axis.Y, Axis.Z_G])
            z_position = float(input("Enter Z axis position to move from current position: "))
            new_position = Point(x=starting_position.x, 
                                y=starting_position.y, 
                                z=starting_position.z + z_position)
            await api.move_to(mount=mount, 
                                abs_position = new_position,
                                critical_point=cp)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--mount", choices=["left", "right", "gripper"], default="left")
    parser.add_argument(
        "--increment",
        type=float,
        default=1.0,
        help=f"increment to move in mm (default 1.0)",
    )
    parser.add_argument(
        "--angle",
        type=float,
        default=0.0,
        help=f"angle of the mount (default 0.0)",
    )
    parser.add_argument(
        "--travel-mm",
        type=float,
        default=10.0,
        dest="travel_mm",
        help=f"total up travel after sheath contact (default 10.0)",
    )
    parser.add_argument(
        "--mount-height",
        choices=["tall", "short", "really_short", "horizontal"],
        default="horizontal",
        help=f"height of the mount (default tall)",
    )
    
    args = parser.parse_args()
    if args.mount == "gripper":
        mount = OT3Mount.GRIPPER
    else:
        mount = OT3Mount.from_mount(args.mount)
    asyncio.run(_main())
