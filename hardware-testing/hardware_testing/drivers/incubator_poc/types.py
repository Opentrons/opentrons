from dataclasses import dataclass, fields
from enum import Enum
from typing import Any, Dict, List, Optional

from opentrons_shared_data.util import StrEnum

from opentrons.drivers.command_builder import CommandBuilder


class GCODE(StrEnum):
    MOVE_TO = "G0"
    MOVE_TO_SWITCH = "G5"
    HOME_AXIS = "G28"
    STOP_MOTORS = "M0"
    ENABLE_MOTORS = "M17"
    GET_ESTOP_ENGAGED = "M112"
    GET_RESET_REASON = "M114"
    DEVICE_INFO = "M115"
    GET_LIMIT_SWITCH = "M119"
    GET_MOVE_PARAMS = "M120"
    GET_STALLGUARD_THRESHOLD = "M911"
    GET_MOTOR_DRIVER_REGISTER = "M920"
    SET_LED = "M200"
    SET_SERIAL_NUMBER = "M996"
    SET_RUN_CURRENT = "M906"
    SET_IHOLD_CURRENT = "M907"
    SET_STALLGUARD = "M910"
    SET_MOTOR_DRIVER_REGISTER = "M921"
    ENTER_BOOTLOADER = "dfu"

    def build_command(self) -> CommandBuilder:
        """Build command."""
        return CommandBuilder().add_gcode(self)


INCUBATOR_POC_VID = 0x483
INCUBATOR_POC_PID = 0xEF24
INCUBATOR_POC_FREQ = 115200


class HardwareRevision(Enum):
    """Hardware Revision."""

    NFF = "nff"
    EVT = "a1"
    DVT = "b1"
    PVT = "b2"


@dataclass
class IncubatorPocInfo:
    """Incubator POC Info."""

    fw: str
    hw: HardwareRevision
    sn: str
    rr: int = 0

    def to_dict(self) -> Dict[str, str]:
        """Build command."""
        return {
            "serial": self.sn,
            "version": self.fw,
            "model": self.hw.value,
            "reset_reason": str(self.rr),
        }


class IncubatorPocAxis(StrEnum):
    """Incubator POC Axis."""

    R = "R"
    Z = "Z"
    P = "P"


class LEDColor(Enum):
    """Incubator POC LED Color."""

    WHITE = 0
    RED = 1
    GREEN = 2
    BLUE = 3
    YELLOW = 4

    @classmethod
    def from_name(cls, name: str) -> "LEDColor":
        match name.lower():
            case "red":
                return cls.RED
            case "green":
                return cls.GREEN
            case "blue":
                return cls.BLUE
            case "yellow":
                return cls.YELLOW
            case _:
                return cls.WHITE

    def to_name(self) -> "str":
        return self.name.lower()


class LEDPattern(Enum):
    """Incubator POC LED Pattern."""

    STATIC = 0
    FLASH = 1
    PULSE = 2
    CONFIRM = 3


class Direction(Enum):
    """Direction."""

    RETRACT = 0  # negative
    EXTEND = 1  # positive

    def __str__(self) -> str:
        """Convert to tag for clear logging."""
        return self.name.lower()

    def polarity(self) -> str:
        """Convert to polarity tag for testing."""
        return "positive" if self == Direction.EXTEND else "negative"

    def opposite(self) -> "Direction":
        """Get opposite direction."""
        return Direction.EXTEND if self == Direction.RETRACT else Direction.RETRACT

    def distance(self, distance: float) -> float:
        """Get signed distance, where retract direction is negative."""
        return distance * -1 if self == Direction.RETRACT else distance


@dataclass
class LimitSwitchStatus:
    """Incubator POC Limit Switch Statuses."""

    XE: bool
    XR: bool
    ZE: bool
    ZR: bool
    PR: bool

    @classmethod
    def get_fields(cls) -> List[str]:
        """Get fields."""
        return [f.name for f in fields(cls)]

    def get(self, axis: IncubatorPocAxis, direction: Direction) -> bool:
        """Get limit switch status."""
        if axis == IncubatorPocAxis.R:
            return self.XE if direction == Direction.EXTEND else self.XR
        if axis == IncubatorPocAxis.Z:
            return self.ZE if direction == Direction.EXTEND else self.ZR
        if axis == IncubatorPocAxis.P:
            return self.PR
        if direction == Direction.EXTEND:
            raise ValueError("Latch does not have extent limit switch")
        return self.PR

@dataclass
class MoveParams:
    """Move Parameters."""

    max_speed: float
    acceleration: float
    max_speed_discont: float

    @classmethod
    def get_fields(cls) -> List[str]:
        """Get parsing fields."""
        return ["V", "A", "D"]

    def update(
        self,
        max_speed: Optional[float] = None,
        acceleration: Optional[float] = None,
        max_speed_discont: Optional[float] = None,
    ) -> "MoveParams":
        """Update the move parameters and return a new object."""
        return MoveParams(
            max_speed=max_speed if max_speed is not None else self.max_speed,
            acceleration=acceleration
            if acceleration is not None
            else self.acceleration,
            max_speed_discont=max_speed_discont
            if max_speed_discont is not None
            else self.max_speed_discont,
        )


@dataclass
class AxisParams:
    """Axis Parameters."""

    run_current: float
    hold_current: float
    move_params: MoveParams


@dataclass
class StallGuardParams:
    """StallGuard Parameters."""

    axis: IncubatorPocAxis
    enabled: bool
    threshold: int


class MoveResult(StrEnum):
    """The result of a move command."""

    NO_ERROR = "ok"
    STALL_ERROR = "stall"
    UNKNOWN_ERROR = "unknown"