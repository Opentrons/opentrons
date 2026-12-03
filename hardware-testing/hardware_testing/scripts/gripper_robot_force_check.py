"""Gripper-on-Robot Force Check."""
import asyncio
import argparse
import re
import time

from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, OT3Mount
from opentrons.types import Point
from opentrons_hardware.hardware_control.gripper_settings import (
    set_error_tolerance,
)
from hardware_testing import data
from hardware_testing.opentrons_api.helpers_ot3 import (
    build_async_ot3_hardware_api,
    get_slot_calibration_square_position_ot3,
    jog_mount_ot3,
    move_to_arched_ot3,
)
from hardware_testing.drivers import (
    mark10,
)

# Match the fixture offset and approach clearance in gripper assembly QC.
GAUGE_OFFSET = Point(x=2, y=-42, z=75)
GAUGE_APPROACH_CLEARANCE = Point(z=15)

def _progress_label(value: str) -> str:
    """Accept a filename progress label such as 1_4."""
    if value not in {"1", "2", "3"} and not re.fullmatch(r"[0-9]+_[0-9]+", value):
        raise argparse.ArgumentTypeError("Progress must use the format 1_4")
    return value


def _batch_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]{1,32}", value):
        raise argparse.ArgumentTypeError("Batch ID must contain 1–32 letters, digits or hyphens")
    return value


def build_arg_parser():
    arg_parser = argparse.ArgumentParser(description='OT-3 Gripper-on-Robot Force Check')
    arg_parser.add_argument(
        '--progress', type=_progress_label, required=True,
        help='Test progress label for the filename, for example 1_4',
    )
    arg_parser.add_argument('--batch-id', type=_batch_id, help='Shared life/cap/force batch ID')
    arg_parser.add_argument('-m', '--mode', choices=['force','pwm'], required=False, help='Sets the test mode', default='force')
    arg_parser.add_argument('-c', '--cycles', type=int, required=False, help='Sets the number of testing cycles', default=10)
    arg_parser.add_argument('-f', '--force', type=int, nargs='+', required=False, help='Sets the gripper force in Newtons', default=[20])
    arg_parser.add_argument('-p', '--pwm', type=int, nargs='+', required=False, help='Sets the gripper PWM duty cycle in percentage', default=[25])
    arg_parser.add_argument('-t', '--hold_time', type=int, required=False, help='Sets the gripper hold time in seconds', default=10)
    arg_parser.add_argument('-u', '--open_time', type=int, required=False, help='Sets the gripper open time in seconds', default=1)
    arg_parser.add_argument('-n', '--part_number', type=str, required=False, help='Sets the gripper part number', default="DVT-00")
    arg_parser.add_argument('-i', '--continuous', action="store_true", required=False, help='Continuous grip')
    arg_parser.add_argument('-b', '--backlash', action="store_true", required=False, help='Backlash test')
    arg_parser.add_argument(
        '-o', '--slot', type=int, choices=range(1, 13), default=4,
        help='Deck slot number for the Mark-10 fixture (default: 4, C1)',
    )
    arg_parser.add_argument('-s', '--simulate', action="store_true", required=False, help='Simulate this test script')
    return arg_parser

class Gripper_Robot_Force_Check:
    def __init__(
        self, simulate: bool, continuous: bool, backlash: bool, mode: str, cycles: int, force: int, pwm: int, hold_time: float, open_time: float, part_number: str, slot: int, progress: str, batch_id: str | None = None
    ) -> None:
        self.simulate = simulate
        self.continuous = continuous
        self.backlash = backlash
        self.mode = mode
        self.cycles = cycles
        self.grip_force = force
        self.grip_pwm = pwm
        self.hold_time = hold_time
        self.open_time = open_time
        self.part_number = part_number
        self.slot = slot
        self.progress = _progress_label(progress)
        self.batch_id = _batch_id(batch_id) if batch_id is not None else None
        self.api = None
        self.mount = None
        self.gripper_id = None
        self.cycle = None
        self.force = None
        self.force_list = []
        self.axes = [Axis.X, Axis.Y, Axis.Z_L, Axis.Z_R]
        self.test_data = {
            "Time":"None",
            "Cycle":"None",
            "Slot": str(slot),
            "Part Number":"None",
            "Serial Number":"None",
            "Input Force":"None",
            "Input PWM":"None",
            "Output Force":"None",
            "Jaw Displacement":"None",
        }
        self.force_gauge = None
        self.force_gauge_port = "/dev/ttyUSB0"
        self.class_name = self.__class__.__name__

    async def test_setup(self):
        self.gauge_setup()
        self.api = await build_async_ot3_hardware_api(
            is_simulating=self.simulate, use_defaults=True, gripper="GRPV1120230403A01"
        )
        self.mount = OT3Mount.GRIPPER
        await self.gripper_setup()
        self.file_setup()
        print(f"\nStarting Gripper-on-Robot Force Check!\n")
        self.start_time = time.time()

    def file_setup(self):
        class_name = self.__class__.__name__
        self.test_name = class_name.lower()
        if self.mode == "force":
            if len(self.grip_force) > 1:
                force = "list"
            else:
                force = self.grip_force[0]
            self.test_tag = f"force_{force}"
        else:
            if len(self.grip_pwm) > 1:
                pwm = "list"
            else:
                pwm = self.grip_pwm[0]
            self.test_tag = f"pwm_{pwm}"
        self.test_header = self.dict_keys_to_line(self.test_data)
        self.test_id = data.create_run_id()
        serial_number = self.gripper_id or "UNKNOWN"
        batch = f"_batch-{self.batch_id}" if self.batch_id else ""
        self.test_file = data.create_file_name(
            self.test_name, self.test_id, f"SN-{serial_number}_{self.test_tag}_progress-{self.progress}{batch}_force"
        )
        test_path = data.append_data_to_file(
            self.test_name, self.test_id, self.test_file, self.test_header
        )
        print("FILE PATH = ", test_path.parent)
        print("FILE NAME = ", self.test_file)

    def gauge_setup(self):
        self.force_gauge = (
            mark10.SimMark10()
            if self.simulate
            else mark10.Mark10.create(port=self.force_gauge_port)
        )
        self.force_gauge.connect()

    async def gripper_setup(self):
        if self.simulate:
            self.gripper_id = "SIMULATION"
        else:
            self.gripper_id = self.api._gripper_handler.get_gripper().gripper_id
            await set_error_tolerance(self.api._backend._messenger, 15, 15)
        self.test_data["Part Number"] = str(self.part_number)
        self.test_data["Serial Number"] = str(self.gripper_id)

    def dict_keys_to_line(self, dict):
        return str.join(",", list(dict.keys()))+"\n"

    def dict_values_to_line(self, dict):
        return str.join(",", list(dict.values()))+"\n"

    def _get_jaw_displacement(self):
        jaw_displacement = self.api._gripper_handler.get_gripper().current_jaw_displacement
        return jaw_displacement

    def _get_stable_force(self) -> float:
        _reading = True
        _try = 1
        while _reading:
            forces = []
            for _ in range(5):
                forces.append(self.force_gauge.read_force())
            _variance = round(abs(max(forces) - min(forces)), 5)
            print(f"Try #{_try} Variance = {_variance}")
            _try += 1
            if _variance < 0.1:
                _reading = False
        force = sum(forces) / len(forces)
        return force

    def _get_average(self):
        self.force_list.append(self.force)
        average = sum(self.force_list) / len(self.force_list)
        range = (max(self.force_list) - min(self.force_list)) / 2
        print("-->> Gripper Average Output Force = {:.3f} mm ± {:.3f} mm".format(average, range))

    async def _record_data(self):
        elapsed_time = (time.time() - self.start_time)/60
        self.test_data["Time"] = str(round(elapsed_time, 3))
        self.test_data["Cycle"] = str(self.cycle)
        test_data = self.dict_values_to_line(self.test_data)
        data.append_data_to_file(self.test_name, self.test_id, self.test_file, test_data)
        self._get_average()

    async def _read_gripper(
        self, api: OT3API, input: int
    ) -> None:
        if self.mode == "force":
            print(f"Cycle #{self.cycle}: Input = {input} N")
            self.test_data["Input Force"] = str(input)
            await api.grip(input)
            time.sleep(self.hold_time)
        else:
            print(f"Cycle #{self.cycle}: Input = {input} %")
            self.test_data["Input PWM"] = str(input)
            await api._grip(
                duty_cycle=input,
                expected_displacement=api._gripper_handler.get_gripper().max_jaw_displacement(),
            )
            time.sleep(self.hold_time)
        self.jaw_displacement = round(self._get_jaw_displacement(), 3)
        self.test_data["Jaw Displacement"] = str(self.jaw_displacement)
        self.force = self._get_stable_force()
        self.test_data["Output Force"] = str(self.force)
        print(f"Cycle #{self.cycle}: Output Force = {self.force} N")
        print(f"Cycle #{self.cycle}: Jaw Displacement = {self.jaw_displacement} mm")
        if not self.continuous:
            await api.ungrip()
            time.sleep(self.open_time)

    async def _move_gripper(
        self, api: OT3API, mount: OT3Mount
    ) -> None:
        grip_position = get_slot_calibration_square_position_ot3(self.slot) + GAUGE_OFFSET
        approach_position = grip_position + GAUGE_APPROACH_CLEARANCE
        print(f"Mark-10 fixture slot {self.slot}: nominal grip position {grip_position} mm")
        await move_to_arched_ot3(api, mount, approach_position)
        if self.simulate:
            await api.move_to(mount, grip_position)
        else:
            input("Verify the fixture is centered between the jaws, then press ENTER to jog: ")
            await jog_mount_ot3(api, mount)
            input("Verify the jaws are at the gauge contact height, then press ENTER to start: ")

    async def _home_gripper(
        self, api: OT3API, mount: OT3Mount
    ) -> None:
        await api.home_gripper_jaw()
        await api.home_z(mount)
        await api.home()

    async def exit(self):
        print("\nExiting...")
        if self.api and self.mount:
            await self._home_gripper(self.api, self.mount)
            await self.api.disengage_axes(self.axes)

    async def run(self) -> None:
        try:
            await self.test_setup()
            if self.api and self.mount:
                await self._home_gripper(self.api, self.mount)
                await self._move_gripper(self.api, self.mount)
                if self.mode == "force":
                    input_list = self.grip_force
                else:
                    input_list = self.grip_pwm
                if self.backlash:
                    self.continuous = True
                    for i in range(self.cycles):
                        for input in input_list:
                            self.cycle = i + 1
                            print(f"\n-> Starting Test Cycle {self.cycle}/{self.cycles}")
                            await self._read_gripper(self.api, input)
                            await self._record_data()
                            time.sleep(1.0)
                        await self.api.ungrip()
                        time.sleep(self.open_time)
                else:
                    for input in input_list:
                        for i in range(self.cycles):
                            self.cycle = i + 1
                            print(f"\n-> Starting Test Cycle {self.cycle}/{self.cycles}")
                            await self._read_gripper(self.api, input)
                            await self._record_data()
                            time.sleep(1.0)
        except KeyboardInterrupt:
            print("Test Cancelled!")
        finally:
            await self.exit()
            print("Test Completed!")

if __name__ == '__main__':
    print("\nOT-3 Gripper-on-Robot Force Check\n")
    arg_parser = build_arg_parser()
    args = arg_parser.parse_args()
    test = Gripper_Robot_Force_Check(args.simulate, args.continuous, args.backlash, args.mode, args.cycles, args.force, args.pwm, args.hold_time, args.open_time, args.part_number, args.slot, args.progress, args.batch_id)
    asyncio.run(test.run())
