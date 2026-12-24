"""Per-device lifetime totals, independent of port order and report segments."""

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
import re

from hardware_testing.data import get_testing_data_directory
from opentrons.hardware_control.modules.flex_stacker import (
    MIN_LABWARE_HEIGHT,
    MAX_LABWARE_HEIGHT,
)


def directory(simulate: bool) -> Path:
    """Keep simulated checkpoints isolated from production data."""
    name = "simulation" if simulate else "checkpoints"
    return get_testing_data_directory() / "flex-stacker-cycle-qc" / name


def validate_serial(serial: str) -> str:
    """Use exact device identifiers, never port numbers or partial matches."""
    if (
        not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}", serial)
        or serial.upper() == "UNKNOWN"
    ):
        raise ValueError(f"Invalid Stacker serial: {serial!r}")
    return serial


@dataclass
class Checkpoint:
    """Last fully stored box and the operation that followed it."""

    serial: str
    target: int
    height: float
    sense: bool
    batch: str
    completed: int = 0
    status: str = "NEW"
    phase: str = "HOME"
    detail: str = ""
    updated: str = ""
    report: str = ""

    def save(self, simulate: bool) -> None:
        """Atomically replace only this serial's current checkpoint."""
        path = directory(simulate) / f"{validate_serial(self.serial)}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(asdict(self), stream)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)

    @classmethod
    def load(cls, serial: str, simulate: bool) -> "Checkpoint":
        """Reject damaged or mismatched checkpoints before any motion."""
        path = directory(simulate) / f"{validate_serial(serial)}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "completed" not in data:
            raise ValueError(f"Missing completed count for {serial}")
        result = cls(**data)
        if (
            result.serial != serial
            or type(result.completed) is not int
            or type(result.target) is not int
            or not 0 <= result.completed <= result.target
            or result.target <= 0
            or (result.status == "PASS" and result.completed != result.target)
            or not isinstance(result.batch, str)
            or not result.batch
            or type(result.sense) is not bool
            or type(result.height) not in (int, float)
            or not MIN_LABWARE_HEIGHT <= result.height <= MAX_LABWARE_HEIGHT
            or result.status not in {"PASS", "RUNNING", "FAIL", "INTERRUPTED"}
        ):
            raise ValueError(f"Invalid checkpoint for {serial}")
        return result

    def describe(self) -> str:
        """Report the last saved state without connecting to the module."""
        return (
            f"{self.serial} {self.completed}/{self.target} "
            f"remaining={self.target-self.completed} {self.status} {self.phase} "
            f"height={self.height} sense={self.sense} batch={self.batch} "
            f"updated={self.updated} {self.detail}"
        )


def show_progress(serials: list[str], simulate: bool) -> None:
    """Read saved progress without stopping services or accessing any serial port."""
    for serial in serials or sorted(p.stem for p in directory(simulate).glob("*.json")):
        print(Checkpoint.load(serial, simulate).describe())
