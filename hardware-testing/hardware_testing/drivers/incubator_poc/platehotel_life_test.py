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
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.types import (
    IncubatorPocAxis,
    Direction,
    LimitSwitchStatus,
    MoveParams,
)
import random
import json
import os, time, datetime
import csv
import serial.tools.list_ports

# --- Rack positions (theta / L axis) ---------------------------------------
# Absolute angle of each rack, in degrees from the L home switch (0 deg).
# NOTE: Do not set rack 3 to 0 degrees. 0 deg is exactly where the L home switch
# triggers, and moving onto it caused the tracked L position to drift out of sync
# (theta went to rack 1 instead of rack 3 around the 5th plate).
rack_offset_degrees = 0
rack_angular_degrees = [90.0, 45.0, 1.0 - rack_offset_degrees]

# --- Shuttle (X axis) --------------------------------------------------------
# X homes toward the EXTEND switch, which is X = 0. Negative X moves the shuttle
# out into the rack.
shuttle_max_extension_mm = -170
# Stop just short of the home switch before re-homing X.
retract_distance_mm = -5

# --- Lift (Z axis) -----------------------------------------------------------
# How far Z moves above (pick up) or below (drop off) the slot height so the
# plate clears the rack shelf. Positive Z is up.
shuttle_lift_clearance_mm = 15

# --- Motion parameters -------------------------------------------------------
# Speeds in mm/s (deg/s for theta), accelerations in mm/s^2 (deg/s^2).
# Only the max speeds are applied below; acceleration and discontinuity values
# come from the board's current settings via get_motion_params().
x_max_speed = 50
x_max_acceleration = 100
x_max_speed_discont = 1

z_max_speed = 50
z_max_acceleration = 100
z_max_speed_discont = 1

theta_angular_speed = 100
theta_angular_acceleration = 100
theta_angular_speed_discont = 1

# --- Motor currents (amps) ---------------------------------------------------
x_run_current = 1.0
x_hold_current = 0.3

z_run_current = 1.0
z_hold_current = 0.3

theta_run_current = 0.8
theta_hold_current = 0.3

# --- Stallguard --------------------------------------------------------------
# Not currently applied: main() disables stallguard on every axis.
x_stallguard_enable = True
x_stallguard_threshold = 10

z_stallguard_enable = True
z_stallguard_threshold = 10

theta_stallguard_enable = True
theta_stallguard_threshold = 10

# Rack number ("1"-"3") -> absolute theta angle in degrees.
rack_location_angular_degrees = {
    "1": rack_angular_degrees[0],
    "2": rack_angular_degrees[1],
    "3": rack_angular_degrees[2],
}

# Slot number ("1"-"14") -> absolute Z height in mm from the Z home switch.
# Slots are evenly spaced at a 26 mm pitch.
rack_plate_locations = {
    "1": 0,
    "2": 26,
    "3": 52,
    "4": 78,
    "5": 104,
    "6": 130,
    "7": 156,
    "8": 182,
    "9": 208,
    "10": 234,
    "11": 260,
    "12": 286,
    "13": 312,
    "14": 338,
}

# USB IDs used to find the Plate Hotel's serial port automatically.
PLATEHOTEL_PID = 61220
PLATEHOTEL_VID = 1155

SLOTS = 14


def load_platehotel_settings(settings_file: str) -> dict:
    """Load the Plate Hotel settings JSON file."""
    with open(settings_file, "r") as file:
        settings = json.load(file)
        return settings


def random_rack_plate_locations() -> list[str]:
    """Return every rack plate location exactly once, in random order."""
    locations = list(rack_plate_locations.keys())
    random.shuffle(locations)
    return locations


# Set the run and hold motor currents for the axes
async def set_motor_currents(
    driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]
) -> None:
    for axis in axes:
        if axis == IncubatorPocAxis.X:
            await driver.set_run_current(axis, x_run_current)
            await driver.set_ihold_current(axis, x_hold_current)
        elif axis == IncubatorPocAxis.Z:
            await driver.set_run_current(axis, z_run_current)
            await driver.set_ihold_current(axis, z_hold_current)
        elif axis == IncubatorPocAxis.L:
            await driver.set_run_current(axis, theta_run_current)
            await driver.set_ihold_current(axis, theta_hold_current)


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
    driver: IncubatorPocDriver, rack_plate_location: str, rack_number: int
) -> None:
    # Read the board's current motion params so only max_speed is overridden.
    x_current = await driver.get_motion_params(IncubatorPocAxis.X)
    z_current = await driver.get_motion_params(IncubatorPocAxis.Z)
    l_current = await driver.get_motion_params(IncubatorPocAxis.L)
    # Rotate theta to face the source rack
    await driver.move_to_position(
        IncubatorPocAxis.L,
        rack_location_angular_degrees[rack_number],
        l_current.update(max_speed=theta_angular_speed),
    )
    print(f"Theta position: {driver.get_current_position(IncubatorPocAxis.L)}")
    # Move Z to the slot height so the shuttle passes under the plate
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        rack_plate_locations[rack_plate_location],
        z_current.update(max_speed=z_max_speed),
    )
    # Extend the shuttle under the plate
    await driver.move_to_position(
        IncubatorPocAxis.X,
        shuttle_max_extension_mm,
        x_current.update(max_speed=x_max_speed),
    )
    # Lift the plate off the rack shelf
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        rack_plate_locations[rack_plate_location] + shuttle_lift_clearance_mm,
        z_current.update(max_speed=z_max_speed),
    )
    # Retract the shuttle (with the plate) to just short of home
    await driver.move_to_position(
        IncubatorPocAxis.X, retract_distance_mm, x_current.update(max_speed=x_max_speed)
    )
    # Re-home X so its tracked position is reset to 0 every transfer
    await driver.home_axis(IncubatorPocAxis.X, Direction.EXTEND)


# Put the plate on the shuttle into the given rack slot.
async def place_labware(
    driver: IncubatorPocDriver, rack_plate_location: str, rack_number: int
) -> None:
    # Read the board's current motion params so only max_speed is overridden.
    x_current = await driver.get_motion_params(IncubatorPocAxis.X)
    z_current = await driver.get_motion_params(IncubatorPocAxis.Z)
    l_current = await driver.get_motion_params(IncubatorPocAxis.L)
    # Rotate theta to face the destination rack
    await driver.move_to_position(
        IncubatorPocAxis.L,
        rack_location_angular_degrees[rack_number],
        l_current.update(max_speed=theta_angular_speed),
    )
    # Move Z to the destination slot height
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        rack_plate_locations[rack_plate_location],
        z_current.update(max_speed=z_max_speed),
    )
    # Extend the shuttle (with the plate) into the rack
    await driver.move_to_position(
        IncubatorPocAxis.X,
        shuttle_max_extension_mm,
        x_current.update(max_speed=x_max_speed),
    )
    # Lower Z so the plate rests on the rack shelf and the shuttle drops clear.
    # For slot 1 this targets -15 mm, below the Z home switch.
    await driver.move_to_position(
        IncubatorPocAxis.Z,
        rack_plate_locations[rack_plate_location] - shuttle_lift_clearance_mm,
        z_current.update(max_speed=z_max_speed),
    )
    # Retract the empty shuttle to just short of home
    await driver.move_to_position(
        IncubatorPocAxis.X, retract_distance_mm, x_current.update(max_speed=x_max_speed)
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
    # random.sample() generates slots 0-13 in a random order with no repeats
    dest_slots = random.sample(range(SLOTS), SLOTS)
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


async def main(args: argparse.Namespace) -> None:
    # Find and connect to the Plate Hotel over USB serial
    port = scan_port(vid=PLATEHOTEL_VID, pid=PLATEHOTEL_PID)
    driver = await IncubatorPocDriver.create(port=port, loop=asyncio.get_event_loop())
    print(f"Connected to Platehotel")
    # Settings file is resolved relative to this script's folder.
    # NOTE: the loaded settings are only printed; the module-level constants
    # above are what the test actually uses.
    file_path = os.path.join(os.path.dirname(__file__), args.settings_file)
    platehotel_settings = load_platehotel_settings(file_path)
    print(f"Loaded platehotel settings: {platehotel_settings}")
    info = await driver.get_device_info()
    print(f"Device info: {info}")
    # Configure motors, then home every axis to establish position 0
    await disable_stallguard(
        driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z]
    )
    await set_motor_currents(
        driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z]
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
                "Source",
                "Source Index",
                "Destination",
                "Destination Index",
                "Elapsed Time (s)",
                "X Total (mm)",
                "Z Total (mm)",
                "L Total (deg)",
            ]
        )
        try:
            print(f"Theta position: {driver.get_current_position(IncubatorPocAxis.L)}")
            print(f"Z position: {driver.get_current_position(IncubatorPocAxis.Z)}")
            print(f"X position: {driver.get_current_position(IncubatorPocAxis.X)}")
            print("Retrieving labware")
            # Each cycle moves all 14 plates rack 1 -> 2, then 2 -> 3, then 3 -> 1,
            # so the plates end back in rack 1 ready for the next cycle.
            for i in range(1, args.cycles + 1):
                print(f"Cycle {i}")
                # Leg 1: rack 1 -> rack 2
                # Rack 1 starts full, racks 2 and 3 start empty.
                rack_1 = [f"Labware_{i}" for i in range(1, SLOTS + 1)]
                rack_2 = [None] * SLOTS
                rack_3 = [None] * SLOTS
                moves_1_to_2 = transfer_randomized(rack_1, rack_2, "1", "2")
                for details in moves_1_to_2:
                    plate, source_name, source_idx, dest_name, dest_idx = details
                    print(
                        f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})"
                    )
                    await retrieve_labware(driver, str(source_idx), str(source_name))
                    await place_labware(driver, str(dest_idx), str(dest_name))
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
                rack_1 = [None] * SLOTS
                rack_2 = [f"Labware_{i}" for i in range(1, SLOTS + 1)]
                rack_3 = [None] * SLOTS
                # Leg 2: rack 2 -> rack 3
                moves_2_to_3 = transfer_randomized(rack_2, rack_3, "2", "3")
                print(f"Moves 2 to 3: {moves_2_to_3}")
                for details in moves_2_to_3:
                    plate, source_name, source_idx, dest_name, dest_idx = details
                    print(
                        f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})"
                    )
                    await retrieve_labware(driver, str(source_idx), str(source_name))
                    await place_labware(driver, str(dest_idx), str(dest_name))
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
                rack_1 = [None] * SLOTS
                rack_2 = [None] * SLOTS
                rack_3 = [f"Labware_{i}" for i in range(1, SLOTS + 1)]
                # Leg 3: rack 3 -> rack 1
                moves_3_to_1 = transfer_randomized(rack_3, rack_1, "3", "1")
                for details in moves_3_to_1:
                    plate, source_name, source_idx, dest_name, dest_idx = details
                    print(
                        f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})"
                    )
                    await retrieve_labware(driver, str(source_idx), str(source_name))
                    await place_labware(driver, str(dest_idx), str(dest_name))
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
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # --distance and --axis are left over from the demo and aren't used here.
    parser.add_argument("--distance", type=float, default=10)
    parser.add_argument("--axis", type=IncubatorPocAxis, default=IncubatorPocAxis.L)
    parser.add_argument("--settings_file", type=str, default="PlateHotelSettings.json")
    parser.add_argument("--cycles", type=int, default=1)
    args = parser.parse_args()
    asyncio.run(main(args))
