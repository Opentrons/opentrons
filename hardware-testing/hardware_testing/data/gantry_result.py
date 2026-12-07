"""Durable Gantry run results, independent of network access or Google credentials."""

from __future__ import annotations

import asyncio
import csv
import fcntl
import hashlib
import json
import os
import re
import shlex
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Coroutine
from uuid import uuid4

MODES = ("low_throughput", "high_throughput_1000")
PROGRESS = {
    "1_4": "1/4 Lifetime",
    "1_2": "1/2 Lifetime",
    "3_4": "3/4 Lifetime",
    "1_1": "1 Lifetime",
    "1": "1 Lifetime",
}
MODULES = {
    "hardware_testing.scripts.gantry_z_low_throughput",
    "hardware_testing.scripts.gantry_z_high_throughput",
}


def progress_label(value: str) -> str:
    """Accept only stages represented by the PMI report."""
    if value not in PROGRESS:
        raise ValueError("Progress must be 1_4, 1_2, 3_4, or 1_1")
    return "1_1" if value == "1" else value


def robot_name(path: str = "/etc/machine-info") -> str:
    """Read the full quoted machine name without including quote characters."""
    for line in Path(path).read_text().splitlines():
        if line.startswith("PRETTY_HOSTNAME="):
            values = shlex.split(line.split("=", 1)[1])
            if len(values) == 1 and values[0].strip():
                return values[0].strip()
    raise ValueError("PRETTY_HOSTNAME is missing from machine-info")


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    """Flush a complete record before publishing it with an atomic rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(payload, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


class GantryRun:
    """One machine-exclusive run; only fully written and homed runs become successful."""

    def __init__(
        self,
        root: Path,
        device: str,
        mode: str,
        cycles: int,
        progress: str,
        simulated: bool = False,
        expected_name: str | None = None,
        auto_upload: bool = True,
    ):
        if mode not in MODES or type(cycles) is not int or not 1 <= cycles <= 1000000:
            raise ValueError("Invalid mode or cycle count")
        if expected_name and device != expected_name:
            raise ValueError(f"Robot name mismatch: expected {expected_name}, found {device}")
        progress = progress_label(progress)
        self.root = root.resolve()
        self.run_id = (
            "run-"
            + datetime.now(timezone.utc).strftime("%y-%m-%d-%H-%M-%S")
            + "-"
            + uuid4().hex[:8]
        )
        self.device = device
        self.record: dict[str, Any] = dict(
            schema_version=1,
            test_type="ot3_pmi",
            run_id=self.run_id,
            device=device,
            mode=mode,
            progress=progress,
            phase=PROGRESS[progress],
            target_cycles=cycles,
            completed_cycles=0,
            simulated=simulated,
            auto_upload=auto_upload and not bool(os.environ.get("OT3_PMI_MANAGED")),
            state="running",
            started_at=time.time(),
            updated_at=time.time(),
            finished_at=None,
            pid=os.getpid(),
            path=None,
            sha256=None,
            size=None,
            exit_code=None,
            error="",
        )
        self.path = self.root / "results" / (self.run_id + ".json")
        self.lock: Any = None

    def _save(self) -> None:
        self.record["updated_at"] = time.time()
        atomic_json(self.path, self.record)

    def __enter__(self) -> GantryRun:
        self.root.mkdir(parents=True, exist_ok=True)
        lock_path = self.root / ".gantry-run.lock"
        inherited = os.environ.get("OT3_PMI_PARENT_LOCK_FD")
        if inherited:
            descriptor = int(inherited)
            info = os.fstat(descriptor)
            expected = lock_path.stat()
            if (info.st_dev, info.st_ino) != (expected.st_dev, expected.st_ino):
                raise ValueError("Inherited Gantry lock does not match the data directory")
            self.lock = os.fdopen(os.dup(descriptor), "a")
        else:
            self.lock = lock_path.open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            proc = Path("/proc")
            if proc.exists():
                for entry in proc.iterdir():
                    if not entry.name.isdigit() or int(entry.name) == os.getpid():
                        continue
                    try:
                        args = (entry / "cmdline").read_bytes().decode().strip("\0").split("\0")
                    except (OSError, UnicodeError):
                        continue
                    if any(
                        args[i] == "-m" and args[i + 1] in MODULES for i in range(len(args) - 1)
                    ):
                        raise RuntimeError("Another Gantry test process is already running")
            self._save()
        except BaseException:
            self.lock.close()
            raise
        if not os.environ.get("OT3_PMI_MANAGED"):
            print("Gantry Run: " + json.dumps(self.record), flush=True)
        return self

    def set_file(self, path: Path) -> None:
        target = path.resolve()
        if target.parent != self.root / self.run_id or target.suffix != ".csv":
            raise ValueError("CSV does not belong to this run")
        if target.exists():
            raise ValueError("CSV already exists; refusing to append to another run")
        self.record["path"] = str(target)
        self._save()

    def cycle_written(self, cycle: int) -> None:
        if cycle != self.record["completed_cycles"] + 1 or cycle > self.record["target_cycles"]:
            raise ValueError("Completed cycle sequence is invalid")
        self.record["completed_cycles"] = cycle
        self._save()
        print(f'Cycle Completed: {cycle}/{self.record["target_cycles"]}', flush=True)

    def finish(self) -> None:
        if (
            self.record["completed_cycles"] != self.record["target_cycles"]
            or not self.record["path"]
        ):
            raise ValueError("Cannot complete an unfinished Gantry run")
        path = Path(self.record["path"])
        # All append streams have closed. Persist CSV before publishing success.
        with path.open("r+b") as stream:
            stream.flush()
            os.fsync(stream.fileno())
            checksum = (
                hashlib.file_digest(stream, "sha256").hexdigest()
                if hasattr(hashlib, "file_digest")
                else hashlib.sha256(stream.read()).hexdigest()
            )
        with path.open(newline="", encoding="utf-8-sig") as stream:
            rows = csv.reader(stream)
            for _ in range(10):
                if next(rows, None) is None:
                    raise ValueError("CSV header is incomplete")
            count = 0
            for count, row in enumerate(rows, 1):
                if not row or row[0] != str(count):
                    raise ValueError("CSV cycles are missing or duplicated")
            if count != self.record["target_cycles"]:
                raise ValueError("CSV cycle count does not match target")
        self.record.update(
            state="success",
            finished_at=time.time(),
            sha256=checksum,
            size=path.stat().st_size,
            exit_code=0,
            error="",
        )
        self._save()
        if not os.environ.get("OT3_PMI_MANAGED"):
            print("Gantry Result: " + json.dumps(self.record), flush=True)
            print("Test Completed!", flush=True)

    def __exit__(self, kind: Any, error: Any, traceback: Any) -> bool:
        try:
            if kind is not None or self.record["state"] != "success":
                cancelled = isinstance(error, (asyncio.CancelledError, KeyboardInterrupt))
                self.record.update(
                    state="cancelled" if cancelled else "failed",
                    finished_at=time.time(),
                    exit_code=130 if cancelled else 1,
                    sha256=None,
                    size=None,
                    error=f"{kind.__name__}: {error}" if kind else "No completion record",
                )
                self._save()
                print("Gantry Result: " + json.dumps(self.record), flush=True)
        finally:
            if self.lock:
                self.lock.close()
        return False


def run_cli(coroutine: Coroutine[Any, Any, None]) -> None:
    """Handle termination by cancelling through cleanup, never publishing success."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(line_buffering=True, write_through=True)

    async def run() -> None:
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        loop.add_signal_handler(signal.SIGTERM, lambda: task.cancel("SIGTERM"))
        try:
            await coroutine
        finally:
            loop.remove_signal_handler(signal.SIGTERM)

    try:
        asyncio.run(run())
    except asyncio.CancelledError:
        raise SystemExit(143) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None
