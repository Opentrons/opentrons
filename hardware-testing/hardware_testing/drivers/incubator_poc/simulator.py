from typing import Dict, List, Optional

from .abstract import AbstractIncubatorPocDriver
from .types import (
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
from opentrons.util.async_helpers import ensure_yield


class SimulatingDriver(AbstractIncubatorPocDriver):
    """FLEX Stacker driver simulator."""

    def __init__(self, serial_number: Optional[str] = None) -> None:
        self._sn = serial_number or "dummySerialFS"
        self._limit_switch_status = LimitSwitchStatus(False, False, False, False, False)
        self._connected = True
        self._stallgard_threshold = {
            a: StallGuardParams(a, False, 0) for a in IncubatorPocAxis
        }
        self._motor_registers: Dict[IncubatorPocAxis, Dict[int, int]] = {
            a: {} for a in IncubatorPocAxis
        }
        self._positions: Dict[IncubatorPocAxis, Optional[float]] = {
            a: 0.0 for a in IncubatorPocAxis
        }
        self._distance_traveled: Dict[IncubatorPocAxis, float] = {
            a: 0.0 for a in IncubatorPocAxis
        }

    def set_limit_switch(self, status: LimitSwitchStatus) -> None:
        self._limit_switch_status = status

    @ensure_yield
    async def connect(self) -> None:
        """Connect to stacker."""
        self._connected = True

    @ensure_yield
    async def disconnect(self) -> None:
        """Disconnect from stacker."""
        self._connected = False

    @ensure_yield
    async def is_connected(self) -> bool:
        """Check connection to stacker."""
        return self._connected

    @ensure_yield
    async def get_device_info(self) -> IncubatorPocInfo:
        """Get Device Info."""
        return IncubatorPocInfo(fw="stacker-fw", hw=HardwareRevision.EVT, sn=self._sn)

    @ensure_yield
    async def set_serial_number(self, sn: str) -> None:
        """Set Serial Number."""
        self._sn = sn

    @ensure_yield
    async def enable_motors(self, axis: List[IncubatorPocAxis]) -> None:
        """Enables the axis motor if present, disables it otherwise."""
        pass

    @ensure_yield
    async def stop_motors(self) -> None:
        """Stop all motor movement."""
        pass

    @ensure_yield
    async def set_run_current(self, axis: IncubatorPocAxis, current: float) -> None:
        """Set axis peak run current in amps."""
        pass

    @ensure_yield
    async def set_ihold_current(self, axis: IncubatorPocAxis, current: float) -> None:
        """Set axis hold current in amps."""
        pass

    @ensure_yield
    async def set_stallguard_threshold(
        self, axis: IncubatorPocAxis, enable: bool, threshold: int
    ) -> None:
        """Enables and sets the stallguard threshold for the given axis motor."""
        self._stallgard_threshold[axis] = StallGuardParams(axis, enable, threshold)

    @ensure_yield
    async def set_motor_driver_register(
        self, axis: IncubatorPocAxis, reg: int, value: int
    ) -> None:
        """Set the register of the given motor axis driver to the given value."""
        self._motor_registers[axis].update({reg: value})

    @ensure_yield
    async def get_motor_driver_register(self, axis: IncubatorPocAxis, reg: int) -> int:
        """Gets the register value of the given motor axis driver."""
        return self._motor_registers[axis].get(reg, 0)

    @ensure_yield
    async def get_motion_params(self, axis: IncubatorPocAxis) -> MoveParams:
        """Get the motion parameters used by the given axis motor."""
        return MoveParams(1, 1, 1)

    @ensure_yield
    async def get_stallguard_threshold(
        self, axis: IncubatorPocAxis
    ) -> StallGuardParams:
        """Get the stallguard parameters by the given axis motor."""
        return self._stallgard_threshold[axis]

    @ensure_yield
    async def get_limit_switch(
        self, axis: IncubatorPocAxis, direction: Direction
    ) -> bool:
        """Get limit switch status.

        :return: True if limit switch is triggered, False otherwise
        """
        return self._limit_switch_status.get(axis, direction)

    @ensure_yield
    async def get_limit_switches_status(self) -> LimitSwitchStatus:
        """Get limit switch statuses for all axes."""
        return self._limit_switch_status

    @ensure_yield
    async def move_in_mm(
        self, axis: IncubatorPocAxis, distance: float, params: MoveParams | None = None
    ) -> MoveResult:
        """Move axis by the given distance in mm."""
        self._distance_traveled[axis] += abs(distance)
        current = self._positions[axis]
        if current is not None:
            self._positions[axis] = current + distance
        return MoveResult.NO_ERROR

    @ensure_yield
    async def move_to_position(
        self, axis: IncubatorPocAxis, position: float, params: MoveParams | None = None
    ) -> MoveResult:
        """Move axis to an absolute position in mm, relative to its home (0)."""
        current = self._positions[axis]
        if current is not None:
            self._distance_traveled[axis] += abs(position - current)
        self._positions[axis] = position
        return MoveResult.NO_ERROR

    def get_distance_traveled(self) -> Dict[IncubatorPocAxis, float]:
        """Get the cumulative distance traveled by each axis since the last reset."""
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

    @ensure_yield
    async def move_to_limit_switch(
        self,
        axis: IncubatorPocAxis,
        direction: Direction,
        params: MoveParams | None = None,
    ) -> MoveResult:
        """Move until limit switch is triggered."""
        return MoveResult.NO_ERROR

    @ensure_yield
    async def home_axis(
        self, axis: IncubatorPocAxis, direction: Direction
    ) -> MoveResult:
        """Home axis."""
        return MoveResult.NO_ERROR

    @ensure_yield
    async def set_led(
        self,
        power: float,
        color: Optional[LEDColor] = None,
        external: Optional[bool] = None,
        pattern: Optional[LEDPattern] = None,
        duration: Optional[int] = None,
        reps: Optional[int] = None,
    ) -> None:
        """Set LED Status bar color and pattern."""
        pass

    @ensure_yield
    async def enter_programming_mode(self) -> None:
        """Reboot into programming mode"""
        pass

    def reset_serial_buffers(self) -> None:
        """Reset the input and output serial buffers."""
        pass
