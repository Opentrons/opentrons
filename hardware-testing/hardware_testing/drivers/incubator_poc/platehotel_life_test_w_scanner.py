"""Plate Hotel life test for the Incubator POC, with barcode scanner presence checks.

Shuttles 14 labware plates between the three racks (1 -> 2 -> 3 -> 1) in a random
slot order every cycle. The barcode scanner checks for labware before and after
each retrieve and place, and every move is logged to a timestamped CSV file.

Axes:
    X - shuttle (extends into a rack to pick up / drop off a plate)
    Z - lift (selects the rack slot height and lifts the plate off the shelf)
    L - theta (rotates the shuttle to face a rack), in degrees

Run from the ``hardware-testing`` folder:

    python -m hardware_testing.drivers.incubator_poc.platehotel_life_test_w_scanner --cycles 10
"""

import argparse
import asyncio
import csv
import datetime
import os
import random
import time
import traceback
from typing import Any, List, Optional, TextIO

import serial.tools.list_ports

from opentrons.drivers.barcode_scanner.rtscanner_driver import RTScanner
from hardware_testing.drivers.barcode_scanner import barcode_scanner_helpers
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.types import IncubatorPocAxis, Direction
from hardware_testing.drivers.incubator_poc.platehotel_config import (
    load_settings,
    PlateHotelSettings,
)

# All motion, current and position settings come from PlateHotelSettings.json
# (see platehotel_config.py). Notes on the position values:
#   - Rack angles are absolute theta (L) degrees from the L home switch. Never 0:
#     that is where the switch triggers, and moving onto it caused the tracked
#     L position to drift out of sync.
#   - X homes toward the EXTEND switch (X = 0); negative X moves into the rack.
#   - Only max speeds are applied; acceleration and discontinuity values come
#     from the board's current settings via get_motion_params().

# USB IDs used to find the Plate Hotel and barcode scanner serial ports.
PLATEHOTEL_PID = 61220
PLATEHOTEL_VID = 1155
BARCODE_SCANNER_PID = 61220
BARCODE_SCANNER_VID = 7851

# Positions in a transfer_details list:
#   [cycle, plate, source_rack, source_slot, dest_rack, dest_slot, start_time]
# start_time is replaced with the elapsed time when a CSV row is written.
SOURCE_RACK = 2
SOURCE_SLOT = 3
DEST_RACK = 4
DEST_SLOT = 5
START_TIME = 6

ALL_AXES = [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z]


def write_to_csv(writer: Any, csvfile: TextIO, data: List[Any]) -> None:
    """Write one row and flush, so the log survives a crash mid-test."""
    writer.writerow(data)
    csvfile.flush()


def log_step(
    driver: IncubatorPocDriver,
    writer: Any,
    csvfile: TextIO,
    transfer_details: List[Any],
    barcode_result: Optional[List[Any]] = None,
) -> None:
    """Log one move: transfer details, elapsed time, axis travel and barcode results.

    barcode_result fills the 4 status columns, in order: slot retrieval, arm
    retrieval, arm placement, slot store. Moves without a scan log 0s.
    """
    if barcode_result is None:
        barcode_result = [0, 0, 0, 0]
    data = transfer_details + axis_distances(driver) + barcode_result
    data[START_TIME] = round(time.time() - transfer_details[START_TIME], 2)
    print(f"Data: {data}")
    write_to_csv(writer, csvfile, data)


# Set the run and hold motor currents for the axes
async def set_motor_currents(
    driver: IncubatorPocDriver,
    settings: PlateHotelSettings,
    axes: list[IncubatorPocAxis],
) -> None:
    for axis in axes:
        await driver.set_run_current(axis, settings.axes[axis].run_current)
        await driver.set_ihold_current(axis, settings.axes[axis].hold_current)


# Home the axes. Homing sets each axis's tracked position to 0, which every
# absolute move_to_position() call is measured from.
async def home(driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]) -> None:
    for axis in axes:
        if axis == IncubatorPocAxis.L or axis == IncubatorPocAxis.Z:
            await driver.home_axis(axis, Direction.RETRACT)
        else:
            # The X home switch is on the extend side.
            await driver.home_axis(axis, Direction.EXTEND)


# Disable stallguard for the axes
async def disable_stallguard(
    driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]
) -> None:
    for axis in axes:
        await driver.set_stallguard_threshold(axis, False, 0)


async def check_barcode_presence(
    scanner: RTScanner, rack_number: str, step: str
) -> tuple:
    """Scan and return (label, labware_present, step).

    A known rack/slot label being readable means the slot is empty; anything
    else (including no read) counts as labware present.
    """
    barcode = await scanner.scan_barcode()
    print(f"Barcode: {barcode}")
    label, present = barcode_scanner_helpers.evaluate_barcode(barcode, rack_number)
    if present:
        print(f"Labware present in rack {rack_number} in {step}")
    else:
        print(f"Labware not present ({label}) in rack {rack_number} in {step}")
    return (label, present, step)


# Pick up the plate in the given rack slot and bring it back onto the shuttle.
async def retrieve_labware(
    driver: IncubatorPocDriver,
    scanner: RTScanner,
    settings: PlateHotelSettings,
    transfer_details: List[Any],
    writer: Any,
    csvfile: TextIO,
) -> None:
    rack_number = transfer_details[SOURCE_RACK]
    x_speed = settings.axes[IncubatorPocAxis.X].max_speed
    z_speed = settings.axes[IncubatorPocAxis.Z].max_speed
    l_speed = settings.axes[IncubatorPocAxis.L].max_speed
    slot_height = settings.rack_plate_locations[transfer_details[SOURCE_SLOT]]
    # Read the board's current motion params so only max_speed is overridden.
    x_current = await driver.get_motion_params(IncubatorPocAxis.X)
    z_current = await driver.get_motion_params(IncubatorPocAxis.Z)
    l_current = await driver.get_motion_params(IncubatorPocAxis.L)

    # Rotate theta to face the source rack
    await driver.move_to_position(
        IncubatorPocAxis.L,
        settings.rack_location_angular_degrees[rack_number],
        l_current.update(max_speed=l_speed),
    )
    log_step(driver, writer, csvfile, transfer_details)
    print(f"Theta position: {driver.get_current_position(IncubatorPocAxis.L)}")
    # Move Z to the slot height so the shuttle passes under the plate
    await driver.move_to_position(
        IncubatorPocAxis.Z, slot_height, z_current.update(max_speed=z_speed)
    )
    # Plate should be in the source slot before we pick it up
    results = await check_barcode_presence(
        scanner, rack_number, "before retrieval step"
    )
    log_step(driver, writer, csvfile, transfer_details, [results, 0, 0, 0])
    # Extend the shuttle under the plate
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.shuttle_max_extension_mm,
        x_current.update(max_speed=x_speed),
    )
    log_step(driver, writer, csvfile, transfer_details)
    # Lift the plate off the rack shelf
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        slot_height + settings.shuttle_lift_clearance_mm,
        z_current.update(max_speed=z_speed),
    )
    log_step(driver, writer, csvfile, transfer_details)
    # Retract the shuttle (with the plate) to just short of home
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.retract_distance_mm,
        x_current.update(max_speed=x_speed),
    )
    # Check the plate came out with the shuttle
    results = await check_barcode_presence(scanner, rack_number, "after retrieval step")
    log_step(driver, writer, csvfile, transfer_details, [0, results, 0, 0])
    # Re-home X so its tracked position is reset to 0 every transfer
    await driver.home_axis(IncubatorPocAxis.X, Direction.EXTEND)


# Put the plate on the shuttle into the given rack slot.
async def place_labware(
    driver: IncubatorPocDriver,
    scanner: RTScanner,
    settings: PlateHotelSettings,
    transfer_details: List[Any],
    writer: Any,
    csvfile: TextIO,
) -> None:
    rack_number = transfer_details[DEST_RACK]
    x_speed = settings.axes[IncubatorPocAxis.X].max_speed
    z_speed = settings.axes[IncubatorPocAxis.Z].max_speed
    l_speed = settings.axes[IncubatorPocAxis.L].max_speed
    slot_height = settings.rack_plate_locations[transfer_details[DEST_SLOT]]
    # Read the board's current motion params so only max_speed is overridden.
    x_current = await driver.get_motion_params(IncubatorPocAxis.X)
    z_current = await driver.get_motion_params(IncubatorPocAxis.Z)
    l_current = await driver.get_motion_params(IncubatorPocAxis.L)
    # Rotate theta to face the destination rack
    await driver.move_to_position(
        IncubatorPocAxis.L,
        settings.rack_location_angular_degrees[rack_number],
        l_current.update(max_speed=l_speed),
    )
    log_step(driver, writer, csvfile, transfer_details)
    # Move Z to the destination slot height
    await driver.move_to_position(
        IncubatorPocAxis.Z, slot_height, z_current.update(max_speed=z_speed)
    )
    # Check the destination slot before placing
    results = await check_barcode_presence(
        scanner, rack_number, "before placement step"
    )
    log_step(driver, writer, csvfile, transfer_details, [0, 0, results, 0])
    # Extend the shuttle (with the plate) into the rack
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.shuttle_max_extension_mm,
        x_current.update(max_speed=x_speed),
    )
    # Check the plate is in the destination slot
    results = await check_barcode_presence(scanner, rack_number, "after placement step")
    log_step(driver, writer, csvfile, transfer_details, [0, 0, 0, results])
    # Lower Z so the plate rests on the rack shelf and the shuttle drops clear.
    # For slot 1 this targets below the Z home switch (0 - clearance).
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        slot_height - settings.shuttle_lift_clearance_mm,
        z_current.update(max_speed=z_speed),
    )
    log_step(driver, writer, csvfile, transfer_details)
    # Retract the empty shuttle to just short of home
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.retract_distance_mm,
        x_current.update(max_speed=x_speed),
    )
    # Re-home X so its tracked position is reset to 0 every transfer
    await driver.home_axis(IncubatorPocAxis.X, Direction.EXTEND)


def transfer_randomized(source_rack, dest_rack, source_name, dest_name):
    """Plan moving every plate from source_rack into random slots of dest_rack.

    Plates are taken from the source in slot order (1-14) and each one goes to a
    random, unused destination slot. Updates both rack lists in place and returns
    the moves as (plate, source_name, source_slot, dest_name, dest_slot) tuples,
    with 1-based slot numbers. No motion happens here.
    """
    # random.sample() generates every slot index in a random order with no repeats
    slots = len(source_rack)
    source_slots = random.sample(range(slots), slots)
    dest_slots = random.sample(range(slots), slots)
    labware_move_sequence = []
    for source_idx, dest_idx in zip(source_slots, dest_slots):
        plate = source_rack[source_idx]
        dest_rack[dest_idx] = plate
        source_rack[source_idx] = None  # Clear the source slot after moving
        # Log using 1-based slot numbers (1 to 14)
        labware_move_sequence.append(
            (plate, source_name, source_idx + 1, dest_name, dest_idx + 1)
        )
    return labware_move_sequence


def axis_distances(driver: IncubatorPocDriver) -> list[float]:
    """Cumulative travel as [X mm, Z mm, L degrees] for the CSV log."""
    traveled = driver.get_distance_traveled()
    return [
        round(traveled[IncubatorPocAxis.X], 2),
        round(traveled[IncubatorPocAxis.Z], 2),
        round(traveled[IncubatorPocAxis.L], 2),
    ]


def scan_port(vid: int, pid: int) -> Optional[str]:
    """Return the serial port of the first USB device matching vid/pid, else None."""
    for port in serial.tools.list_ports.comports():
        if port.vid == vid and port.pid == pid:
            return port.device
    return None


async def transfer_rack(
    driver: IncubatorPocDriver,
    scanner: RTScanner,
    settings: PlateHotelSettings,
    writer: Any,
    csvfile: TextIO,
    cycle: int,
    start_time: float,
    source_rack_number: str,
    dest_rack_number: str,
) -> None:
    """Move every plate from the source rack into random slots of the dest rack.

    The source rack is modeled as full in slot order and the dest rack as empty.
    This doesn't change where the plates physically are.
    """
    slots = settings.slots
    source_rack = [f"Labware_{slot}" for slot in range(1, slots + 1)]
    dest_rack = [None] * slots
    moves = transfer_randomized(
        source_rack, dest_rack, source_rack_number, dest_rack_number
    )
    for plate, _, source_idx, _, dest_idx in moves:
        print(
            f"Moving {plate} from {source_rack_number} (Slot {source_idx}) to {dest_rack_number} (Slot {dest_idx})"
        )
        # Settings keys are strings, so the rack and slot numbers are too.
        transfer_details = [
            cycle,
            plate,
            source_rack_number,
            str(source_idx),
            dest_rack_number,
            str(dest_idx),
            start_time,
        ]
        await retrieve_labware(
            driver, scanner, settings, transfer_details, writer, csvfile
        )
        await place_labware(
            driver, scanner, settings, transfer_details, writer, csvfile
        )


async def main(args: argparse.Namespace, settings: PlateHotelSettings) -> None:
    # Find and connect to the Plate Hotel and barcode scanner over USB serial
    port = scan_port(vid=PLATEHOTEL_VID, pid=PLATEHOTEL_PID)
    scanner_port = scan_port(vid=BARCODE_SCANNER_VID, pid=BARCODE_SCANNER_PID)
    scanner = await RTScanner.create(scanner_port)
    driver = await IncubatorPocDriver.create(port=port, loop=asyncio.get_event_loop())
    print("Connected to Platehotel")
    print(f"Slots: {settings.slots}")
    info = await driver.get_device_info()
    print(f"Device info: {info}")
    # Configure motors, then home every axis to establish position 0
    await disable_stallguard(driver, ALL_AXES)
    await set_motor_currents(driver, settings, ALL_AXES)
    await home(driver, ALL_AXES)
    # One CSV row per logged move
    csvfile_name = f"PlateHoltel_life_testinglog_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    start_time = time.time()
    csvfile = open(csvfile_name, "w", newline="")
    writer = csv.writer(csvfile)
    writer.writerow(
        [
            "Cycle",
            "Plate",
            "Rack Source",
            "Rack Source Index",
            "Rack Destination",
            "Rack Destination Index",
            "Elapsed Time (s)",
            "X Total (mm)",
            "Z Total (mm)",
            "L Total (deg)",
            "Slot Retrieval Status",
            "Arm Retrieval Status",
            "Arm Placement Status",
            "Slot Store Status",
        ]
    )
    try:
        # Each cycle moves all 14 plates rack 1 -> 2, then 2 -> 3, then 3 -> 1,
        # so the plates end back in rack 1 ready for the next cycle.
        for cycle in range(1, args.cycles + 1):
            print(f"Cycle {cycle}")
            for source_rack_number, dest_rack_number in [
                ("1", "2"),
                ("2", "3"),
                ("3", "1"),
            ]:
                await transfer_rack(
                    driver,
                    scanner,
                    settings,
                    writer,
                    csvfile,
                    cycle,
                    start_time,
                    source_rack_number,
                    dest_rack_number,
                )
    except Exception:
        traceback.print_exc()
    except KeyboardInterrupt:
        print("Keyboard interrupt")
    finally:
        csvfile.close()
        print(f"Closing log file: {csvfile_name}")
        x_total, z_total, l_total = axis_distances(driver)
        print(f"Total travel: X={x_total} mm, Z={z_total} mm, L={l_total} deg")
        # Always release the serial port, even if a move fails mid-test
        await driver.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--settings_file", type=str, default="PlateHotelSettings.json")
    parser.add_argument("--cycles", type=int, default=1)
    args = parser.parse_args()
    settings = load_settings(
        os.path.join(os.path.dirname(__file__), args.settings_file)
    )
    try:
        asyncio.run(main(args, settings))
    except asyncio.CancelledError:
        print("Cancelled")
    except Exception:
        traceback.print_exc()
    except KeyboardInterrupt:
        print("Keyboard interrupt")
