"""Manual demo for the Incubator POC driver.

Run from the ``hardware-testing`` folder:

    python -m hardware_testing.drivers.incubator_poc.demo
"""

import asyncio
import argparse
from hardware_testing.drivers.incubator_poc import IncubatorPocDriver
from hardware_testing.drivers.incubator_poc.types import IncubatorPocAxis, Direction, LimitSwitchStatus
import random

rack_angular_degrees = [25, 50, 75]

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

def random_rack_plate_locations() -> list[str]:
    """Return every rack plate location exactly once, in random order."""
    locations = list(rack_plate_locations.keys())
    random.shuffle(locations)
    return locations

async def mm_to_angular_degrees(distance: float) -> float:
    """Convert mm to angular degrees."""
    return distance / 0.0174533

async def main(args: argparse.Namespace) -> None:
    driver = await IncubatorPocDriver.create(port="COM8", loop=asyncio.get_event_loop())
    # info = await driver.get_device_info()
    # print(f"Device info: {info}")
    try:
        # await driver.enable_motors([IncubatorPocAxis.L])
        # result = await driver.move_in_mm(IncubatorPocAxis.L, args.distance)
        # await driver.enable_motors([IncubatorPocAxis.X])
        await driver.home_axis(IncubatorPocAxis.L, Direction.RETRACT)
        result = await driver.move_in_mm(IncubatorPocAxis.L, args.distance)
        # await driver.set_stallguard_threshold(IncubatorPocAxis.L, False, 0)
        # limit_switches = await driver.get_limit_switches_status()
        # print(f"Limit switches: {limit_switches}")
        # print(f"Move result: {result}")
        # for i in range(num_racks):
        #     print(f"Rack {i+1}")
        #     for loc in random_rack_plate_locations():
        #         print(f"Rack plate location {loc}: {rack_plate_locations[loc]} mm")
    finally:
        await driver.disconnect()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--distance", type=float, default=10)
    parser.add_argument("--axis", type=IncubatorPocAxis, default=IncubatorPocAxis.L)
    args = parser.parse_args()
    asyncio.run(main(args))
