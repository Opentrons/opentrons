"""Plate Hotel life test for the Incubator POC.

Shuttles 14 labware plates between the three racks (1 -> 2 -> 3 -> 1) in a random
slot order every cycle, and logs every transfer to a timestamped CSV file.

Axes:
    X - shuttle (extends into a rack to pick up / drop off a plate)
    Z - lift (selects the rack slot height and lifts the plate off the shelf)
    L - theta (rotates the shuttle to face a rack), in degrees

Run from the ``hardware-testing`` folder:

    python -m hardware_testing.drivers.incubator_poc.platehotel_life_test --cycles 10
"""

import asyncio
import argparse

from opentrons.drivers.barcode_scanner.rtscanner_driver import RTScanner
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.types import (
    IncubatorPocAxis,
    Direction,
    LimitSwitchStatus,
    MoveParams,
)
from hardware_testing.drivers.incubator_poc.platehotel_config import (
    load_settings,
    PlateHotelSettings,
)

from hardware_testing.drivers.barcode_scanner import barcode_scanner_helpers

import random
import os, time, datetime
import csv
import serial.tools.list_ports

# All motion, current and position settings come from PlateHotelSettings.json
# (see platehotel_config.py). Notes on the position values:
#   - Rack angles are absolute theta (L) degrees from the L home switch. Never 0:
#     that is where the switch triggers, and moving onto it caused the tracked
#     L position to drift out of sync.
#   - X homes toward the EXTEND switch (X = 0); negative X moves into the rack.
#   - Only max speeds are applied; acceleration and discontinuity values come
#     from the board's current settings via get_motion_params().

# USB IDs used to find the Plate Hotel's serial port automatically.
PLATEHOTEL_PID = 61220
PLATEHOTEL_VID = 1155
BARCODE_SCANNER_PID = 61220
BARCODE_SCANNER_VID = 7851


def random_rack_plate_locations(settings: PlateHotelSettings) -> list[str]:
    """Return every rack plate location exactly once, in random order."""
    locations = list(settings.rack_plate_locations.keys())
    random.shuffle(locations)
    return locations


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


# Pick up the plate in the given rack slot and bring it back onto the shuttle.
async def retrieve_labware(
    driver: IncubatorPocDriver,
    settings: PlateHotelSettings,
    rack_plate_location: str,
    rack_number: str,
) -> None:
    x_speed = settings.axes[IncubatorPocAxis.X].max_speed
    z_speed = settings.axes[IncubatorPocAxis.Z].max_speed
    l_speed = settings.axes[IncubatorPocAxis.L].max_speed
    slot_height = settings.rack_plate_locations[rack_plate_location]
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
    print(f"Theta position: {driver.get_current_position(IncubatorPocAxis.L)}")
    # Move Z to the slot height so the shuttle passes under the plate
    await driver.move_to_position(
        IncubatorPocAxis.Z, slot_height, z_current.update(max_speed=z_speed)
    )
    # Extend the shuttle under the plate
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.shuttle_max_extension_mm,
        x_current.update(max_speed=x_speed),
    )
    # Lift the plate off the rack shelf
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        slot_height + settings.shuttle_lift_clearance_mm,
        z_current.update(max_speed=z_speed),
    )
    # Retract the shuttle (with the plate) to just short of home
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.retract_distance_mm,
        x_current.update(max_speed=x_speed),
    )
    # Re-home X so its tracked position is reset to 0 every transfer
    await driver.home_axis(IncubatorPocAxis.X, Direction.EXTEND)


# Put the plate on the shuttle into the given rack slot.
async def place_labware(
    driver: IncubatorPocDriver,
    settings: PlateHotelSettings,
    rack_plate_location: str,
    rack_number: str,
) -> None:
    x_speed = settings.axes[IncubatorPocAxis.X].max_speed
    z_speed = settings.axes[IncubatorPocAxis.Z].max_speed
    l_speed = settings.axes[IncubatorPocAxis.L].max_speed
    slot_height = settings.rack_plate_locations[rack_plate_location]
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
    # Move Z to the destination slot height
    await driver.move_to_position(
        IncubatorPocAxis.Z, slot_height, z_current.update(max_speed=z_speed)
    )
    # Extend the shuttle (with the plate) into the rack
    await driver.move_to_position(
        IncubatorPocAxis.X,
        settings.shuttle_max_extension_mm,
        x_current.update(max_speed=x_speed),
    )
    # Lower Z so the plate rests on the rack shelf and the shuttle drops clear.
    # For slot 1 this targets below the Z home switch (0 - clearance).
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        slot_height - settings.shuttle_lift_clearance_mm,
        z_current.update(max_speed=z_speed),
    )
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
    dest_slots = random.sample(range(slots), slots)
    labware_move_sequence = []

    for source_idx, dest_idx in enumerate(dest_slots):
        plate = source_rack[source_idx]
        dest_rack[dest_idx] = plate
        source_rack[source_idx] = None  # Clear the source slot after moving
        # print(f"Moving {plate} from {source_name} (Slot {source_idx + 1}) to {dest_name} (Slot {dest_idx + 1})")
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


def scan_port(vid: int, pid: int) -> str:
    """Return the serial port of the first USB device matching vid/pid, else None."""
    for port in serial.tools.list_ports.comports():
        print(f"Port: {port.device, port.vid, port.pid}")
        if port.vid == vid and port.pid == pid:
            return port.device
    return None


async def main(args: argparse.Namespace, settings: PlateHotelSettings) -> None:
    # Find and connect to the Plate Hotel over USB serial
    port = scan_port(vid=PLATEHOTEL_VID, pid=PLATEHOTEL_PID)
    scanner_port = scan_port(vid=BARCODE_SCANNER_VID, pid=BARCODE_SCANNER_PID)
    scanner = await RTScanner.create(scanner_port)
    driver = await IncubatorPocDriver.create(port=port, loop=asyncio.get_event_loop())
    print(f"Connected to Platehotel")
    slots = settings.slots

    info = await driver.get_device_info()
    print(f"Device info: {info}")
    # Configure motors, then home every axis to establish position 0
    await disable_stallguard(
        driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z]
    )
    await set_motor_currents(
        driver, settings, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z]
    )
    limit_switches = await driver.get_limit_switches_status()
    await home(driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z])
    # One CSV row per plate transfer, flushed after every move so the log
    # survives a crash mid-test.
    log_file = f"PlateHoltel_life_testinglog_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    start_time = time.time()
    with open(log_file, "w", newline="") as csvfile:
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
                "Slot Occupancy",
                "Arm Occupancy",
                "Arm Occupancy Status",
                "Slot Status",
            ]
        )
        try:
            print("Retrieving labware")
            # Each cycle moves all 14 plates rack 1 -> 2, then 2 -> 3, then 3 -> 1,
            # so the plates end back in rack 1 ready for the next cycle.
            for i in range(1, args.cycles + 1):
                print(f"Cycle {i}")
                # Leg 1: rack 1 -> rack 2
                # Rack 1 starts full, racks 2 and 3 start empty.
                rack_1 = [f"Labware_{i}" for i in range(1, slots + 1)]
                rack_2 = [None] * slots
                rack_3 = [None] * slots
                moves_1_to_2 = transfer_randomized(rack_1, rack_2, "1", "2")
                for details in moves_1_to_2:
                    plate, source_name, source_idx, dest_name, dest_idx = details
                    print(
                        f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})"
                    )
                    await retrieve_labware(
                        driver, settings, str(source_idx), str(source_name)
                    )
                    await place_labware(driver, settings, str(dest_idx), str(dest_name))
                    writer.writerow(
                        [
                            i,
                            plate,
                            source_name,
                            source_idx,
                            dest_name,
                            dest_idx,
                            round(time.time() - start_time, 2),
                        ]
                        + axis_distances(driver)
                    )
                    csvfile.flush()
                # Reset the software model so rack 2 is read as full in slot order.
                # This doesn't change where the plates physically are.
                rack_1 = [None] * slots
                rack_2 = [f"Labware_{i}" for i in range(1, slots + 1)]
                rack_3 = [None] * slots
                # Leg 2: rack 2 -> rack 3
                moves_2_to_3 = transfer_randomized(rack_2, rack_3, "2", "3")
                print(f"Moves 2 to 3: {moves_2_to_3}")
                for details in moves_2_to_3:
                    plate, source_name, source_idx, dest_name, dest_idx = details
                    print(
                        f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})"
                    )
                    await retrieve_labware(
                        driver, settings, str(source_idx), str(source_name)
                    )
                    await place_labware(driver, settings, str(dest_idx), str(dest_name))
                    writer.writerow(
                        [
                            i,
                            plate,
                            source_name,
                            source_idx,
                            dest_name,
                            dest_idx,
                            round(time.time() - start_time, 2),
                        ]
                        + axis_distances(driver)
                    )
                    csvfile.flush()
                # Same reset for rack 3 before the return leg
                rack_1 = [None] * slots
                rack_2 = [None] * slots
                rack_3 = [f"Labware_{i}" for i in range(1, slots + 1)]
                # Leg 3: rack 3 -> rack 1
                moves_3_to_1 = transfer_randomized(rack_3, rack_1, "3", "1")
                for details in moves_3_to_1:
                    plate, source_name, source_idx, dest_name, dest_idx = details
                    print(
                        f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})"
                    )
                    await retrieve_labware(
                        driver, settings, str(source_idx), str(source_name)
                    )
                    await place_labware(driver, settings, str(dest_idx), str(dest_name))
                    writer.writerow(
                        [
                            i,
                            plate,
                            source_name,
                            source_idx,
                            dest_name,
                            dest_idx,
                            round(time.time() - start_time, 2),
                        ]
                        + axis_distances(driver)
                    )
                    csvfile.flush()
        except Exception as e:
            csvfile.close()
        except KeyboardInterrupt:
            csvfile.close()
            print(f"keyboard interrupt")
        finally:
            csvfile.close()
            print(f"Closing log file: {log_file}")
            x_total, z_total, l_total = axis_distances(driver)
            print(f"Total travel: X={x_total} mm, Z={z_total} mm, L={l_total} deg")
            # Always release the serial port, even if a move fails mid-test
            await driver.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    # --distance and --axis are left over from the demo and aren't used here.
    parser.add_argument("--distance", type=float, default=10)
    parser.add_argument("--axis", type=IncubatorPocAxis, default=IncubatorPocAxis.L)
    parser.add_argument("--settings_file", type=str, default="PlateHotelSettings.json")
    parser.add_argument("--cycles", type=int, default=1)
    args = parser.parse_args()
    settings = load_settings(
        os.path.join(os.path.dirname(__file__), args.settings_file)
    )
    asyncio.run(main(args, settings))
