"""Manual demo for the Incubator POC driver.

Run from the ``hardware-testing`` folder:

    python -m hardware_testing.drivers.incubator_poc.demo
"""

import asyncio
import argparse
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.types import (
    IncubatorPocAxis, Direction, LimitSwitchStatus, MoveParams
)
import random

rack_angular_degrees = [90, 45, 0]
rack_offset_degrees = 0

shuttle_homing_offset_mm = 5
# negative is extend direction for the shuttle
shuttle_max_extension_mm = -170
shuttle_life_clearance_mm = 15
plate_extraction_mm = 195
z_axis_retraction = 0
retract_distance_mm = abs(shuttle_max_extension_mm) - shuttle_homing_offset_mm

# R and Z axis Motion Parameters
x_max_speed = 50
x_max_acceleration = 100
x_max_speed_discont = 1

z_max_speed = 50
z_max_acceleration = 100
z_max_speed_discont = 1

theta_angular_speed = 100
theta_angular_acceleration = 100
theta_angular_speed_discont = 1

# motor current parameters
x_run_current = 1.0
x_hold_current = 0.3

z_run_current = 1.0
z_hold_current = 0.3

theta_run_current = 0.8
theta_hold_current = 0.3

# stallguard parameters
x_stallguard_enable = True
x_stallguard_threshold = 10

z_stallguard_enable = True
z_stallguard_threshold = 10

theta_stallguard_enable = True
theta_stallguard_threshold = 10

rack_location_angular_degrees = {
    "1": rack_angular_degrees[0], 
    "2": rack_angular_degrees[1], 
    "3": rack_angular_degrees[2]
            }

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
    "14": 338
}

SLOTS = 14

# Initialize racks: Rack 1 has 14 labwares, Racks 2 and 3 start empty
rack_1 = [f"Labware_{i}" for i in range(1, SLOTS + 1)]
rack_2 = [None] * SLOTS
rack_3 = [None] * SLOTS

def random_rack_plate_locations() -> list[str]:
    """Return every rack plate location exactly once, in random order."""
    locations = list(rack_plate_locations.keys())
    random.shuffle(locations)
    return locations

async def set_motor_currents(driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]) -> None:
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

async def home(driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]) -> None:
    for axis in axes:
        if axis == IncubatorPocAxis.L or axis == IncubatorPocAxis.Z:
            await driver.home_axis(axis, Direction.RETRACT)
        else:
            await driver.home_axis(axis, Direction.EXTEND)

async def disable_stallguard(driver: IncubatorPocDriver, axes: list[IncubatorPocAxis]) -> None:
    for axis in axes:
        await driver.set_stallguard_threshold(axis, False, 0)

async def retrieve_labware(driver: IncubatorPocDriver, rack_plate_location: str, rack_number: int) -> None:
    x_current = await driver.get_motion_params(IncubatorPocAxis.X)
    z_current = await driver.get_motion_params(IncubatorPocAxis.Z)
    l_current = await driver.get_motion_params(IncubatorPocAxis.L)
    # move theta to the rack location
    await driver.move_to_position(IncubatorPocAxis.L, rack_location_angular_degrees[rack_number])
    print(f"Theta position: {driver.get_current_position(IncubatorPocAxis.L)}")
    #move z to the rack slot pickup location
    await driver.move_to_position(IncubatorPocAxis.Z, rack_plate_locations[rack_plate_location], z_current.update(max_speed=z_max_speed))
    # # move shuttle to pick up labware location
    await driver.move_to_position(IncubatorPocAxis.X, shuttle_max_extension_mm, x_current.update(max_speed=x_max_speed))
    # # lift labware from the rack slot
    await driver.move_to_position(IncubatorPocAxis.Z, rack_plate_locations[rack_plate_location]+shuttle_life_clearance_mm, z_current.update(max_speed=z_max_speed))
    # # retract the shuttle to the home position
    await driver.move_to_position(IncubatorPocAxis.X, retract_distance_mm, x_current.update(max_speed=x_max_speed))
    await driver.home_axis(IncubatorPocAxis.X, Direction.EXTEND)

async def place_labware(driver: IncubatorPocDriver, rack_plate_location: str, rack_number: int) -> None:
    x_current = await driver.get_motion_params(IncubatorPocAxis.X)
    z_current = await driver.get_motion_params(IncubatorPocAxis.Z)
    l_current = await driver.get_motion_params(IncubatorPocAxis.L)
    # Move theta to the rack location
    await driver.move_to_position(IncubatorPocAxis.L, rack_location_angular_degrees[rack_number])
    # move z to the rack slot drop off location
    await driver.move_to_position(IncubatorPocAxis.Z, rack_plate_locations[rack_plate_location], z_current.update(max_speed=z_max_speed))
    # move shuttle to the rack slot drop off location
    await driver.move_to_position(IncubatorPocAxis.X, shuttle_max_extension_mm, x_current.update(max_speed=x_max_speed))
    # move z to the rack slot drop off location
    await driver.move_to_position(IncubatorPocAxis.Z, rack_plate_locations[rack_plate_location]-shuttle_life_clearance_mm, z_current.update(max_speed=z_max_speed))
    # retract the shuttle
    await driver.move_to_position(IncubatorPocAxis.X, retract_distance_mm, x_current.update(max_speed=x_max_speed))
    # home the shuttle
    await driver.home_axis(IncubatorPocAxis.X, Direction.EXTEND)

def transfer_randomized(source_rack, dest_rack, source_name, dest_name):
    # random.sample() generates slots 0-13 in a random order with no repeats
    dest_slots = random.sample(range(SLOTS), SLOTS)
    move_log = []

    for source_idx, dest_idx in enumerate(dest_slots):
        plate = source_rack[source_idx]
        dest_rack[dest_idx] = plate
        source_rack[source_idx] = None  # Clear the source slot after moving
        print(f"Moving {plate} from {source_name} (Slot {source_idx + 1}) to {dest_name} (Slot {dest_idx + 1})")
        # Log using 1-based slot numbers (1 to 14)
        move_log.append((plate, source_name, source_idx + 1, dest_name, dest_idx + 1))

    return move_log

async def main(args: argparse.Namespace) -> None:
    driver = await IncubatorPocDriver.create(port="COM9", loop=asyncio.get_event_loop())
    info = await driver.get_device_info()
    print(f"Device info: {info}")
    await disable_stallguard(driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z])
    await set_motor_currents(driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z])
    limit_switches = await driver.get_limit_switches_status()
    await home(driver, [IncubatorPocAxis.X, IncubatorPocAxis.L, IncubatorPocAxis.Z])
    labware_loaded = "1"
    try:
        print(f"Theta position: {driver.get_current_position(IncubatorPocAxis.L)}")
        print(f"Z position: {driver.get_current_position(IncubatorPocAxis.Z)}")
        print(f"X position: {driver.get_current_position(IncubatorPocAxis.X)}")
        print("Retrieving labware")
        moves_1_to_2 = transfer_randomized(rack_1, rack_2, "1", "2")
        for details in moves_1_to_2:
            plate, source_name, source_idx, dest_name, dest_idx = details
            print(f"Moving {plate} from {source_name} (Slot {source_idx}) to {dest_name} (Slot {dest_idx})")
            await retrieve_labware(driver, str(source_idx), str(source_name))
            await place_labware(driver, str(dest_idx), str(dest_name))

    finally:
        await driver.disconnect()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--distance", type=float, default=10)
    parser.add_argument("--axis", type=IncubatorPocAxis, default=IncubatorPocAxis.L)
    args = parser.parse_args()
    asyncio.run(main(args))
