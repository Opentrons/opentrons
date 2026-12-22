from typing import Dict, List, Optional, Protocol

from .types import (
    Direction,
    LEDColor,
    LEDPattern,
    LimitSwitchStatus,
    MoveParams,
    MoveResult,
    IncubatorPocAxis,
    IncubatorPocInfo,
    StallGuardParams,
)


class AbstractIncubatorPocDriver(Protocol):
    """Protocol for the Stacker driver."""

    async def connect(self) -> None:
        """Connect to stacker."""
        ...

    async def disconnect(self) -> None:
        """Disconnect from stacker."""
        ...

    async def is_connected(self) -> bool:
        """Check connection to stacker."""
        ...

    async def get_device_info(self) -> IncubatorPocInfo:
        """Get Device Info."""
        ...

    async def set_serial_number(self, sn: str) -> None:
        """Set Serial Number."""
        ...

    async def enable_motors(self, axis: List[IncubatorPocAxis]) -> None:
        """Enables the axis motor if present, disables it otherwise."""
        ...

    async def stop_motors(self) -> None:
        """Stop all motor movement."""
        ...

    async def set_run_current(self, axis: IncubatorPocAxis, current: float) -> None:
        """Set axis peak run current in amps."""
        ...

    async def set_ihold_current(self, axis: IncubatorPocAxis, current: float) -> None:
        """Set axis hold current in amps."""
        ...

    async def set_stallguard_threshold(
        self, axis: IncubatorPocAxis, enable: bool, threshold: int
    ) -> None:
        """Enables and sets the stallguard threshold for the given axis motor."""
        ...

    async def set_motor_driver_register(
        self, axis: IncubatorPocAxis, reg: int, value: int
    ) -> None:
        """Set the register of the given motor axis driver to the given value."""
        ...

    async def get_motor_driver_register(self, axis: IncubatorPocAxis, reg: int) -> int:
        """Gets the register value of the given motor axis driver."""
        ...

    async def get_motion_params(self, axis: IncubatorPocAxis) -> MoveParams:
        """Get the motion parameters used by the given axis motor."""
        ...

    async def get_stallguard_threshold(
        self, axis: IncubatorPocAxis
    ) -> StallGuardParams:
        """Get the stallguard parameters by the given axis motor."""
        ...

    async def get_limit_switch(
        self, axis: IncubatorPocAxis, direction: Direction
    ) -> bool:
        """Get limit switch status.

        :return: True if limit switch is triggered, False otherwise
        """
        ...

    async def get_limit_switches_status(self) -> LimitSwitchStatus:
        """Get limit switch statuses for all axes."""
        ...

    async def move_in_mm(
        self, axis: IncubatorPocAxis, distance: float, params: MoveParams | None = None
    ) -> MoveResult:
        """Move axis by the given distance in mm."""
        ...

    async def move_to_position(
        self, axis: IncubatorPocAxis, position: float, params: MoveParams | None = None
    ) -> MoveResult:
        """Move axis to an absolute position in mm, relative to its home (0)."""
        ...

    def get_distance_traveled(self) -> Dict[IncubatorPocAxis, float]:
        """Get the cumulative distance traveled by each axis since the last reset."""
        ...

    def reset_distance_traveled(self) -> None:
        """Reset the cumulative distance traveled for all axes to 0."""
        ...

    def get_current_position(self, axis: IncubatorPocAxis) -> Optional[float]:
        """Get the tracked absolute position of an axis, or None if unknown."""
        ...

    def set_current_position(self, axis: IncubatorPocAxis, position: float) -> None:
        """Set the tracked absolute position of an axis without moving it."""
        ...

    async def move_to_limit_switch(
        self,
        axis: IncubatorPocAxis,
        direction: Direction,
        params: MoveParams | None = None,
    ) -> MoveResult:
        """Move until limit switch is triggered."""
        ...

    async def home_axis(
        self, axis: IncubatorPocAxis, direction: Direction
    ) -> MoveResult:
        """Home axis."""
        ...

    async def set_led(
        self,
        power: float,
        color: Optional[LEDColor] = None,
        external: Optional[bool] = None,
        pattern: Optional[LEDPattern] = None,
        duration: Optional[int] = None,  # Default firmware duration is 500ms
        reps: Optional[int] = None,  # Default firmware reps is 0
    ) -> None:
        """Set LED Status bar color and pattern."""
        ...

    async def enter_programming_mode(self) -> None:
        """Reboot into programming mode"""
        ...

    def reset_serial_buffers(self) -> None:
        """Reset the input and output serial buffers."""
        ...
