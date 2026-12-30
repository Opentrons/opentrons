import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Union, List, Tuple

from .types import IncubatorPocAxis

DEFAULT_SETTINGS_FILE = Path(__file__).with_name("PlateHotelSettings.json")

# (key prefix, speed key, acceleration key, discontinuity key) for each axis.
# The L (theta) keys use the "theta" prefix and "angular" names in the JSON.
_AXIS_KEYS = {
    IncubatorPocAxis.X: (
        "x",
        "x_max_speed",
        "x_max_acceleration",
        "x_max_speed_discont",
    ),  # Plate Shuttle Axis
    IncubatorPocAxis.Z: (
        "z",
        "z_max_speed",
        "z_max_acceleration",
        "z_max_speed_discont",
    ),  # Plate Elevator Axis
    IncubatorPocAxis.L: (
        "theta",
        "theta_angular_speed",
        "theta_angular_acceleration",
        "theta_angular_speed_discont",
    ),  # Plate Rotation Axis
}


@dataclass(frozen=True)
class AxisSettings:
    """Motion (mm or deg), current(A), and stallguard settings for one axis."""

    max_speed: float
    acceleration: float
    max_speed_discont: float
    run_current: float
    hold_current: float
    stallguard_enable: bool
    stallguard_threshold: int


@dataclass(frozen=True)
class PlateHotelSettings:
    """All settings used by the Plate Hotel life test."""

    axes: Dict[IncubatorPocAxis, AxisSettings]
    rack_location_angular_degrees: Dict[str, float]  # rack "1"-"3" -> theta deg
    rack_barcode_locations: Dict[
        str, Tuple[float, float, float]
    ]  # rack "1"-"3" -> barcode x,y,z mm
    rack_plate_locations: Dict[str, float]  # slot "1"-"14" -> Z mm
    slot_barcode_locations: Dict[str, float]  # slot "1"-"14" -> barcode x,y,z mm
    shuttle_max_extension_mm: float
    shuttle_lift_clearance_mm: float
    retract_distance_mm: float
    test_distances_mm: List[float]

    @property
    def slots(self) -> int:
        """Number of plate slots per rack."""
        return len(self.rack_plate_locations)


def load_settings(path: Union[str, Path] = DEFAULT_SETTINGS_FILE) -> PlateHotelSettings:
    """Load PlateHotelSettings.json. A missing key raises KeyError naming it."""
    with open(path) as f:
        config = json.load(f)
    axes = {}
    for axis, (prefix, speed, accel, discont) in _AXIS_KEYS.items():
        axes[axis] = AxisSettings(
            max_speed=float(config[speed]),
            acceleration=float(config[accel]),
            max_speed_discont=float(config[discont]),
            run_current=float(config[f"{prefix}_run_current"]),
            hold_current=float(config[f"{prefix}_hold_current"]),
            stallguard_enable=bool(config[f"{prefix}_stallguard_enable"]),
            stallguard_threshold=int(config[f"{prefix}_stallguard_threshold"]),
        )
    settings = PlateHotelSettings(
        axes=axes,
        rack_location_angular_degrees={
            k: float(v) for k, v in config["rack_location_angular_degrees"].items()
        },
        rack_barcode_locations={
            k: list(v) for k, v in config["rack_barcode_locations"].items()
        },
        rack_plate_locations={
            k: float(v) for k, v in config["rack_plate_locations"].items()
        },
        slot_barcode_locations={
            k: float(v) for k, v in config["slot_barcode_locations"].items()
        },
        shuttle_max_extension_mm=float(config["shuttle_max_extension_mm"]),
        shuttle_lift_clearance_mm=float(config["shuttle_lift_clearance_mm"]),
        retract_distance_mm=float(config["retract_distance_mm"]),
        test_distances_mm=list(config["test_distances_mm"]),
    )
    for rack, angle in settings.rack_location_angular_degrees.items():
        # 0 deg is exactly where the L home switch triggers; moving onto it
        # made a weird bug in the tracked L position.
        if angle <= 0:
            raise ValueError(
                f"Rack {rack} location angle must be greater than 0, got {angle}"
            )
    return settings
