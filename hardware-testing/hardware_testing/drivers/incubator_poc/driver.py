import asyncio
import re
from typing import Dict, List, Optional

from .abstract import AbstractIncubatorPocDriver
from .errors import MotorStallDetected, IncubatorPocErrorCodes
from .types import (
    GCODE,
    Direction,
    HardwareRevision,
    LEDColor,
    LEDPattern,
    LimitSwitchStatus,
    MoveParams,
    MoveResult,
    IncubatorPocAxis,
    IncubatorPocInfo,
    StallGuardParams,
)
from opentrons.drivers.asyncio.communication import AsyncResponseSerialConnection
from opentrons.drivers.command_builder import CommandBuilder

INCUBATOR_POC_BAUDRATE = 115200
DEFAULT_INCUBATOR_POC_TIMEOUT = 5
INCUBATOR_POC_MOVE_TIMEOUT = 20
INCUBATOR_POC_ACK = "OK\n"
INCUBATOR_POC_ERROR_KEYWORD = "err"
INCUBATOR_POC_ASYNC_ERROR_ACK = "async"
DEFAULT_INCUBATOR_POC_COMMAND_RETRIES = 2
GCODE_ROUNDING_PRECISION = 2

# LED animation range values
MIN_DURATION_MS = 25  # 25ms
MAX_DURATION_MS = 10000  # 10s
MAX_REPS = 10


class IncubatorPocDriver(AbstractIncubatorPocDriver):
    """Incubator POC driver."""

    @classmethod
    def parse_device_info(cls, response: str) -> IncubatorPocInfo:
        """Parse stacker info."""
        _RE = re.compile(
            f"^{GCODE.DEVICE_INFO} FW:(?P<fw>\\S+) HW:Opentrons-incubator-poc-(?P<hw>\\S+) SerialNo:(?P<sn>\\S+)$"
        )
        m = _RE.match(response)
        if not m:
            raise ValueError(f"Incorrect Response for device info: {response}")
        return IncubatorPocInfo(
            m.group("fw"), HardwareRevision(m.group("hw")), m.group("sn")
        )

    @classmethod
    def parse_reset_reason(cls, response: str) -> int:
        """Parse the reset reason"""
        _RE = re.compile(rf"^{GCODE.GET_RESET_REASON} R:(?P<R>\d)$")
        match = _RE.match(response)
        if not match:
            raise ValueError(f"Incorrect Response for reset reason: {response}")
        return int(match.group("R"))

    @classmethod
    def parse_limit_switch_status(cls, response: str) -> LimitSwitchStatus:
        """Parse limit switch statuses."""
        field_names = LimitSwitchStatus.get_fields()
        pattern = r"\s".join([rf"{name}:(?P<{name}>\d)" for name in field_names])
        _RE = re.compile(f"^{GCODE.GET_LIMIT_SWITCH} {pattern}$")
        m = _RE.match(response)
        if not m:
            raise ValueError(f"Incorrect Response for limit switch status: {response}")
        return LimitSwitchStatus(*(bool(int(m.group(name))) for name in field_names))

    @classmethod
    def parse_move_params(cls, response: str) -> MoveParams:
        """Parse move params."""
        field_names = MoveParams.get_fields()
        pattern = r"\s".join(rf"{f}:(?P<{f}>(\d*\.)?\d+)" for f in field_names)
        _RE = re.compile(rf"^{GCODE.GET_MOVE_PARAMS} M:([XZL]) {pattern}$")
        m = _RE.match(response)
        if not m:
            raise ValueError(f"Incorrect Response for move params: {response}")
        return MoveParams(
            max_speed=float(m.group("V")),
            acceleration=float(m.group("A")),
            max_speed_discont=float(m.group("D")),
        )

    @classmethod
    def parse_stallguard_params(cls, response: str) -> StallGuardParams:
        """Parse stallguard params."""
        pattern = r"(?P<M>[XZL]):(?P<E>\d) T:(?P<T>\d+)"
        _RE = re.compile(f"^{GCODE.GET_STALLGUARD_THRESHOLD} {pattern}$")
        m = _RE.match(response)
        if not m:
            raise ValueError(f"Incorrect Response for stallfguard params: {response}")
        return StallGuardParams(
            axis=IncubatorPocAxis(m.group("M")),
            enabled=bool(int(m.group("E"))),
            threshold=int(m.group("T")),
        )

    @classmethod
    def parse_get_motor_register(cls, response: str) -> int:
        """Parse get motor register value."""
        pattern = r"(?P<M>[XZL]):(?P<R>\d+) V:(?P<V>\d+)"
        _RE = re.compile(f"^{GCODE.GET_MOTOR_DRIVER_REGISTER} {pattern}$")
        m = _RE.match(response)
        if not m:
            raise ValueError(
                f"Incorrect Response for get motor driver register: {response}"
            )
        return int(m.group("V"))

    @classmethod
    def append_move_params(
        cls, command: CommandBuilder, params: MoveParams | None
    ) -> CommandBuilder:
        """Append move params."""
        if params is not None:
            command.add_float("V", params.max_speed, GCODE_ROUNDING_PRECISION)
            command.add_float("A", params.acceleration, GCODE_ROUNDING_PRECISION)
            command.add_float("D", params.max_speed_discont, GCODE_ROUNDING_PRECISION)
        return command

    @classmethod
    async def create(
        cls, port: str, loop: Optional[asyncio.AbstractEventLoop]
    ) -> "IncubatorPocDriver":
        """Create an Incubator POC driver."""
        connection = await AsyncResponseSerialConnection.create(
            port=port,
            baud_rate=INCUBATOR_POC_BAUDRATE,
            timeout=DEFAULT_INCUBATOR_POC_TIMEOUT,
            number_of_retries=DEFAULT_INCUBATOR_POC_COMMAND_RETRIES,
            ack=INCUBATOR_POC_ACK,
            loop=loop,
            error_keyword=INCUBATOR_POC_ERROR_KEYWORD,
            async_error_ack=INCUBATOR_POC_ASYNC_ERROR_ACK,
            reset_buffer_before_write=True,
            error_codes=IncubatorPocErrorCodes,
        )
        return cls(connection)

    def __init__(self, connection: AsyncResponseSerialConnection) -> None:
        """
        Constructor

        Args:
            connection: Connection to the FLEX Stacker
        """
        self._connection = connection
        # Firmware only supports relative moves, so absolute positions are tracked
        # here. None means unknown (not homed yet, or lost after a stall).
        self._positions: Dict[IncubatorPocAxis, Optional[float]] = {
            a: None for a in IncubatorPocAxis
        }
        # Cumulative travel per axis (mm, or degrees for L), e.g. for life testing.
        self._distance_traveled: Dict[IncubatorPocAxis, float] = {
            a: 0.0 for a in IncubatorPocAxis
        }

    def get_distance_traveled(self) -> Dict[IncubatorPocAxis, float]:
        """Get the cumulative distance traveled by each axis since the last reset.

        Homing from an unknown position isn't counted, since its length is unknown.
        """
        return dict(self._distance_traveled)

    def reset_distance_traveled(self) -> None:
        """Reset the cumulative distance traveled for all axes to 0."""
        self._distance_traveled = {a: 0.0 for a in IncubatorPocAxis}

    def get_current_position(self, axis: IncubatorPocAxis) -> Optional[float]:
        """Get the tracked absolute position of an axis, or None if unknown."""
        return self._positions[axis]

    def set_current_position(self, axis: IncubatorPocAxis, position: float) -> None:
        """Set the tracked absolute position of an axis without moving it."""
        self._positions[axis] = position

    def _apply_relative_move(self, axis: IncubatorPocAxis, distance: float) -> None:
        self._distance_traveled[axis] += abs(distance)
        current = self._positions[axis]
        if current is not None:
            self._positions[axis] = current + distance

    async def connect(self) -> None:
        """Connect to stacker."""
        await self._connection.open()

    async def disconnect(self) -> None:
        """Disconnect from stacker."""
        await self._connection.close()

    async def is_connected(self) -> bool:
        """Check connection to stacker."""
        return await self._connection.is_open()

    async def get_device_info(self) -> IncubatorPocInfo:
        """Get Device Info."""
        response = await self._connection.send_command(
            GCODE.DEVICE_INFO.build_command()
        )
        device_info = self.parse_device_info(response)
        reason_resp = await self._connection.send_command(
            GCODE.GET_RESET_REASON.build_command()
        )
        reason = self.parse_reset_reason(reason_resp)
        device_info.rr = reason
        return device_info

    async def set_serial_number(self, sn: str) -> None:
        """Set Serial Number."""
        if not re.match(r"^FST[\w]{1}[\d]{2}[\d]{8}[\d]+$", sn):
            raise ValueError(
                f"Invalid serial number: ({sn}) expected format: FSTA1020250119001"
            )
        resp = await self._connection.send_command(
            GCODE.SET_SERIAL_NUMBER.build_command().add_element(sn)
        )
        if not re.match(rf"^{GCODE.SET_SERIAL_NUMBER}$", resp):
            raise ValueError(f"Incorrect Response for set serial number: {resp}")

    async def enable_motors(self, axis: List[IncubatorPocAxis]) -> None:
        """Enables the axis motor if present, disables it otherwise."""
        command = GCODE.ENABLE_MOTORS.build_command()
        print(f"Enable motors command: {command}")
        for a in axis:
            command.add_element(a.name)
        print(f"command: {command}")
        resp = await self._connection.send_command(command)
        print(f"Enable motors response: {resp}")
        if not re.match(rf"^{GCODE.ENABLE_MOTORS}$", resp):
            raise ValueError(f"Incorrect Response for enable motors: {resp}")

    async def disable_motors(self, axis: List[IncubatorPocAxis]) -> None:
        """Disables the axis motor if present, enables it otherwise."""
        command = GCODE.DISABLE_MOTORS.build_command()
        for a in axis:
            command.add_element(a.name)
        resp = await self._connection.send_command(command)
        if not re.match(rf"^{GCODE.DISABLE_MOTORS}$", resp):
            raise ValueError(f"Incorrect Response for disable motors: {resp}")

    async def stop_motors(self) -> None:
        """Stop all motor movement."""
        resp = await self._connection.send_command(GCODE.STOP_MOTORS.build_command())
        if not re.match(rf"^{GCODE.STOP_MOTORS}$", resp):
            raise ValueError(f"Incorrect Response for stop motors: {resp}")

    async def set_run_current(self, axis: IncubatorPocAxis, current: float) -> None:
        """Set axis peak run current in amps."""
        resp = await self._connection.send_command(
            GCODE.SET_RUN_CURRENT.build_command().add_float(axis.name, current)
        )
        if not re.match(rf"^{GCODE.SET_RUN_CURRENT}$", resp):
            raise ValueError(f"Incorrect Response for set run current: {resp}")

    async def set_ihold_current(self, axis: IncubatorPocAxis, current: float) -> None:
        """Set axis hold current in amps."""
        resp = await self._connection.send_command(
            GCODE.SET_IHOLD_CURRENT.build_command().add_float(axis.name, current)
        )
        if not re.match(rf"^{GCODE.SET_IHOLD_CURRENT}$", resp):
            raise ValueError(f"Incorrect Response for set ihold current: {resp}")

    async def set_stallguard_threshold(
        self, axis: IncubatorPocAxis, enable: bool, threshold: int
    ) -> None:
        """Enables and sets the stallguard threshold for the given axis motor."""
        # assert axis != IncubatorPocAxis.L, "Stallguard not supported for L axis"
        if not -64 < threshold < 63:
            raise ValueError(
                f"Threshold value ({threshold}) should be between -64 and 63."
            )
        resp = await self._connection.send_command(
            GCODE.SET_STALLGUARD.build_command()
            .add_int(axis.name, int(enable))
            .add_int("T", threshold)
        )
        if not re.match(rf"^{GCODE.SET_STALLGUARD}$", resp):
            raise ValueError(f"Incorrect Response for set stallguard threshold: {resp}")

    async def set_motor_driver_register(
        self, axis: IncubatorPocAxis, reg: int, value: int
    ) -> None:
        """Set the register of the given motor axis driver to the given value."""
        resp = await self._connection.send_command(
            GCODE.SET_MOTOR_DRIVER_REGISTER.build_command()
            .add_int(axis.name, reg)
            .add_element(str(value))
        )
        if not re.match(rf"^{GCODE.SET_MOTOR_DRIVER_REGISTER}$", resp):
            raise ValueError(
                f"Incorrect Response for set motor driver register: {resp}"
            )

    async def get_motor_driver_register(self, axis: IncubatorPocAxis, reg: int) -> int:
        """Gets the register value of the given motor axis driver."""
        response = await self._connection.send_command(
            GCODE.GET_MOTOR_DRIVER_REGISTER.build_command().add_int(axis.name, reg)
        )
        return self.parse_get_motor_register(response)

    async def get_motion_params(self, axis: IncubatorPocAxis) -> MoveParams:
        """Get the motion parameters used by the given axis motor."""
        response = await self._connection.send_command(
            GCODE.GET_MOVE_PARAMS.build_command().add_element(axis.name)
        )
        return self.parse_move_params(response)

    async def get_stallguard_threshold(
        self, axis: IncubatorPocAxis
    ) -> StallGuardParams:
        """Get the stallguard parameters by the given axis motor."""
        response = await self._connection.send_command(
            GCODE.GET_STALLGUARD_THRESHOLD.build_command().add_element(axis.name)
        )
        return self.parse_stallguard_params(response)

    async def get_limit_switch(
        self, axis: IncubatorPocAxis, direction: Direction
    ) -> bool:
        """Get limit switch status.

        :return: True if limit switch is triggered, False otherwise
        """
        response = await self.get_limit_switches_status()
        return response.get(axis, direction)

    async def get_limit_switches_status(self) -> LimitSwitchStatus:
        """Get limit switch statuses for all axes."""
        response = await self._connection.send_command(
            GCODE.GET_LIMIT_SWITCH.build_command()
        )
        return self.parse_limit_switch_status(response)

    async def move_in_mm(
        self, axis: IncubatorPocAxis, distance: float, params: MoveParams | None = None
    ) -> MoveResult:
        """Move axis by the given distance in mm."""
        command = self.append_move_params(
            GCODE.MOVE_TO.build_command().add_float(
                axis.name, distance, GCODE_ROUNDING_PRECISION
            ),
            params,
        )
        try:
            resp = await self._connection.send_command(
                command, timeout=INCUBATOR_POC_MOVE_TIMEOUT
            )
            if not re.match(rf"^{GCODE.MOVE_TO}$", resp):
                raise ValueError(f"Incorrect Response for move to: {resp}")
        except MotorStallDetected:
            self.reset_serial_buffers()
            self._positions[axis] = None
            return MoveResult.STALL_ERROR
        self._apply_relative_move(axis, distance)
        return MoveResult.NO_ERROR

    async def move_to_position(
        self, axis: IncubatorPocAxis, position: float, params: MoveParams | None = None
    ) -> MoveResult:
        self.current_position = self.get_current_position(axis)
        """Move axis to an absolute position in mm, relative to its home (0)."""
        if position == self._positions[axis]:
            return MoveResult.NO_ERROR
        current = self._positions[axis]
        if axis == IncubatorPocAxis.L:
            unit = "degrees"
        else:
            unit = "mm"
        if current is None:
            raise RuntimeError(
                f"Position of axis {axis} is unknown; home it or call "
                "set_current_position() before an absolute move."
            )
        return await self.move_in_mm(axis, position - current, params)

    async def move_in_degrees(
        self, axis: IncubatorPocAxis, degrees: float, params: MoveParams | None = None
    ) -> MoveResult:
        """Move axis by the given degrees."""
        command = self.append_move_params(
            GCODE.MOVE_TO.build_command().add_float(
                axis.name, degrees, GCODE_ROUNDING_PRECISION
            ),
            params,
        )
        try:
            resp = await self._connection.send_command(
                command, timeout=INCUBATOR_POC_MOVE_TIMEOUT
            )
            if not re.match(rf"^{GCODE.MOVE_TO}$", resp):
                raise ValueError(f"Incorrect Response for move to: {resp}")
        except MotorStallDetected:
            self.reset_serial_buffers()
            self._positions[axis] = None
            return MoveResult.STALL_ERROR
        self._apply_relative_move(axis, degrees)
        return MoveResult.NO_ERROR

    async def move_to_limit_switch(
        self,
        axis: IncubatorPocAxis,
        direction: Direction,
        params: MoveParams | None = None,
    ) -> MoveResult:
        """Move until limit switch is triggered."""
        command = self.append_move_params(
            GCODE.MOVE_TO_SWITCH.build_command().add_int(axis.name, direction.value),
            params,
        )
        try:
            resp = await self._connection.send_command(
                command, timeout=INCUBATOR_POC_MOVE_TIMEOUT
            )
            if not re.match(rf"^{GCODE.MOVE_TO_SWITCH}$", resp):
                raise ValueError(f"Incorrect Response for move to switch: {resp}")
        except MotorStallDetected:
            self.reset_serial_buffers()
            self._positions[axis] = None
            return MoveResult.STALL_ERROR
        # Only the retract switch is a known reference (0); extend travel is unknown.
        self._positions[axis] = 0.0 if direction == Direction.RETRACT else None
        return MoveResult.NO_ERROR

    async def home_axis(
        self, axis: IncubatorPocAxis, direction: Direction
    ) -> MoveResult:
        """Home axis."""
        command = GCODE.HOME_AXIS.build_command().add_int(axis.name, direction.value)
        try:
            resp = await self._connection.send_command(
                command, timeout=INCUBATOR_POC_MOVE_TIMEOUT
            )
        except MotorStallDetected:
            self.reset_serial_buffers()
            self._positions[axis] = None
            return MoveResult.STALL_ERROR
        if not re.match(rf"^{GCODE.HOME_AXIS}$", resp):
            raise ValueError(f"Incorrect Response for home axis: {resp}")
        previous = self._positions[axis]
        if previous is not None:
            self._distance_traveled[axis] += abs(previous)
        self._positions[axis] = 0.0
        return MoveResult.NO_ERROR

    async def set_led(
        self,
        power: float,
        color: Optional[LEDColor] = None,
        external: Optional[bool] = None,
        pattern: Optional[LEDPattern] = None,
        duration: Optional[int] = None,
        reps: Optional[int] = None,
    ) -> None:
        """Set LED Status bar color and pattern.

        :param power: Power of the LED (0-1.0), 0 is off, 1 is full power
        :param color: Color of the LED
        :param external: True if external LED, False if internal LED
        :param pattern: Animation pattern of the LED status bar
        :param duration: Animation duration in milliseconds (25-10000), 10s max
        :param reps: Number of times to repeat the animation (-1 - 10), -1 is forever.
        """
        power = max(0, min(power, 1.0))
        command = GCODE.SET_LED.build_command().add_float(
            "P", power, GCODE_ROUNDING_PRECISION
        )
        if color is not None:
            command.add_int("C", color.value)
        if external is not None:
            command.add_int("K", int(external))
        if pattern is not None:
            command.add_int("A", pattern.value)
        if duration is not None:
            duration = max(MIN_DURATION_MS, min(duration, MAX_DURATION_MS))
            command.add_int("D", duration)
        if reps is not None:
            command.add_int("R", max(-1, min(reps, MAX_REPS)))
        resp = await self._connection.send_command(command)
        if not re.match(rf"^{GCODE.SET_LED}$", resp):
            raise ValueError(f"Incorrect Response for set led: {resp}")

    async def enter_programming_mode(self) -> None:
        """Reboot into programming mode"""
        command = GCODE.ENTER_BOOTLOADER.build_command()
        await self._connection.send_dfu_command(command)
        await self._connection.close()

    def reset_serial_buffers(self) -> None:
        """Reset the input and output serial buffers."""
        self._connection._serial.reset_input_buffer()
        self._connection._serial.reset_output_buffer()
