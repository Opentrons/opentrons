"""Bounded read retries and operator-controlled recovery for fixture motion faults."""

import argparse
import asyncio
import fcntl
import json
import os
import signal
import time
import traceback
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator
from uuid import uuid4

from hardware_testing.scripts.rail_lifetime_data import (
    PlungerRecorder,
    error_details,
    save_json,
)
from opentrons.hardware_control.ot3api import OT3API
from opentrons_shared_data.errors.exceptions import CommandTimedOutError


@contextmanager
def fixture_lock(
    simulate: bool, path: Path = Path("/tmp/ninety_six_rail_lifetime_test.lock")
) -> Iterator[None]:
    """Prevent a second real process from taking control of a paused fixture."""
    if simulate:
        yield
        return
    with path.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                "Another 96CH lifetime process is already running or paused"
            ) from None
        lock.seek(0)
        lock.truncate()
        lock.write(str(os.getpid()))
        lock.flush()
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


async def with_shutdown(operation: Awaitable[None]) -> None:
    """Give SIGTERM the same save-and-clean-up path as Ctrl+C."""
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await operation
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


def save_exit_evidence(motion: PlungerRecorder, exc: BaseException) -> None:
    """Keep operator interruptions separate from hardware fault reports."""
    if not isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
        motion.save_fault(exc)
        return
    motion.result["stop_reason"] = "operator_or_task_cancellation"
    save_json(
        motion.path / "interruption.json",
        {
            "utc_time": datetime.now(timezone.utc).isoformat(),
            "cycle": motion.result["attempted_cycles"],
            "completed_cycles": motion.result["completed_cycles"],
            "phase": motion.result["phase"],
            "error_details": error_details(exc),
            "traceback": "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            ),
            "last_known_plunger_position": motion.last_position,
        },
    )


async def record_exit(
    api: OT3API | None,
    motion: PlungerRecorder | None,
    result: dict[str, Any],
    exc: BaseException,
) -> BaseException:
    """Normalize native cancellation wrappers before halting and saving terminal state."""
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        exc = asyncio.CancelledError()
    result["status"] = (
        "interrupted"
        if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError))
        else "failed"
    )
    result["error"] = f"{type(exc).__name__}: {exc}"
    if api is not None:
        try:
            await asyncio.wait_for(api.halt(), 10)
        except Exception as halt_error:
            result["halt_error"] = str(halt_error)
    result["error_details"] = error_details(exc)
    if motion is not None:
        save_exit_evidence(motion, exc)
    return exc


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """Configure fault behavior without enabling automatic motion retries."""
    parser.add_argument(
        "--fault-policy",
        choices=["pause", "stop"],
        default=None,
        help="Motion faults: halt and wait for operator recovery, or exit (default: pause on hardware, stop in simulation)",
    )
    parser.add_argument(
        "--read-retries",
        type=int,
        default=2,
        help="Additional attempts for position-query timeouts only (default: 2)",
    )


def record_event(motion: PlungerRecorder, kind: str, **details: Any) -> None:
    """Append fault, control and query evidence without replacing prior events."""
    event = {
        "utc_time": datetime.now(timezone.utc).isoformat(),
        "cycle": motion.result["attempted_cycles"],
        "phase": motion.result["phase"],
        "kind": kind,
        **details,
    }
    with (motion.path / "recovery_events.jsonl").open("a", encoding="utf-8") as output:
        output.write(json.dumps(event, allow_nan=False) + "\n")


def install_read_retries(
    api: OT3API, args: argparse.Namespace, motion: PlungerRecorder
) -> None:
    """Retry only position refresh requests, never the surrounding movement."""
    original = api.refresh_positions

    async def refresh(acquire_lock: bool = True) -> None:
        for attempt in range(args.read_retries + 1):
            try:
                await original(acquire_lock=acquire_lock)
                return
            except (TimeoutError, CommandTimedOutError) as exc:
                if attempt == args.read_retries:
                    raise
                motion.result["position_read_retries"] = (
                    motion.result.get("position_read_retries", 0) + 1
                )
                record_event(
                    motion,
                    "position_read_retry",
                    attempt=attempt + 1,
                    error=error_details(exc),
                )
                print(
                    f"Position query timeout; retry {attempt + 1}/{args.read_retries}",
                    flush=True,
                )
                await asyncio.sleep(0.25)

    api.refresh_positions = refresh  # type: ignore[method-assign]


async def tip_action(api: OT3API, moves: Any, motion: PlungerRecorder) -> None:
    """Identify native Q actions separately from plunger and sensor operations."""
    started = time.monotonic()
    motion.result["tip_action"] = {"status": "running", "phase": motion.result["phase"]}
    save_json(motion.path / "summary.json", motion.result)
    record_event(motion, "tip_action_start")
    try:
        await api._tip_motor_action(motion.mount, moves)
    except BaseException as exc:
        motion.result["tip_action"].update(status="failed", error=error_details(exc))
        record_event(motion, "tip_action_failed", error=error_details(exc))
        raise
    else:
        motion.result["tip_action"]["status"] = "completed"
        record_event(motion, "tip_action_completed")
    finally:
        motion.result["tip_action"]["duration_s"] = time.monotonic() - started
        save_json(motion.path / "summary.json", motion.result)


async def _wait_for_control(motion: PlungerRecorder, token: str) -> str:
    control = motion.path / "control.json"
    while True:
        await asyncio.sleep(0.5)
        try:
            request = json.loads(control.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        control.unlink(missing_ok=True)
        if not isinstance(request, dict) or request.get("fault_id") != token:
            record_event(motion, "control_rejected", reason="wrong fault_id")
            continue
        if request.get("action") == "stop":
            return "stop"
        if request.get("action") == "resume" and request.get("fixture_ready") is True:
            return "resume"
        record_event(
            motion, "control_rejected", reason="resume requires fixture_ready=true"
        )


async def _pause_for_recovery(
    api: OT3API,
    motion: PlungerRecorder,
    exc: Exception,
    recover: Callable[[], Awaitable[None]],
    save: Callable[[], None],
) -> bool:
    result = motion.result
    while True:
        result["fault_count"] = result.get("fault_count", 0) + 1
        try:
            await asyncio.wait_for(api.halt(), 10)
        except Exception as halt_error:
            result["halt_error"] = str(halt_error)
        motion.save_fault(exc)
        # Keep every failure even after a successful recovery.
        archive = motion.path / "faults"
        archive.mkdir(exist_ok=True)
        (archive / f"fault-{result['fault_count']:04d}.json").write_bytes(
            (motion.path / "fault.json").read_bytes()
        )
        token = uuid4().hex
        result.update(
            status="paused",
            error=f"{type(exc).__name__}: {exc}",
            recovery_fault_id=token,
        )
        record_event(motion, "paused", fault_id=token, error=error_details(exc))
        save()
        request = json.dumps(
            {"action": "resume", "fault_id": token, "fixture_ready": True}
        )
        print(
            f"PAUSED: cycle {result['attempted_cycles']}, phase {result['phase']}: {exc}\n"
            "Clear attached/loose tips, remove liquid and realign the rack. Resume confirms the fixture is ready for homing and a fresh pickup.\n"
            f"Resume: printf '%s' '{request}' > {motion.path / 'control.json'}\n"
            f"Stop: write action=stop with fault_id={token} to the same file, or press Ctrl+C.",
            flush=True,
        )
        if await _wait_for_control(motion, token) == "stop":
            result["status"] = "stopped"
            record_event(motion, "operator_stop", fault_id=token)
            save()
            return False
        result["phase"] = "Recovery"
        result["status"] = "recovering"
        save()
        try:
            await recover()
        except asyncio.CancelledError:
            raise
        except Exception as recovery_error:
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError() from recovery_error
            exc = recovery_error
            continue
        result["recovery_count"] = result.get("recovery_count", 0) + 1
        result.update(status="running", error="")
        result.pop("recovery_fault_id", None)
        record_event(motion, "recovered", fault_id=token)
        save()
        return True


async def run_cycles(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    cycle: Callable[[], Awaitable[None]],
    recover: Callable[[], Awaitable[None]],
    save: Callable[[], None],
) -> bool:
    """Count only complete cycles; require explicit acknowledgement before recovery."""
    result = motion.result
    while result["completed_cycles"] < args.cycles:
        result["attempted_cycles"] = result["completed_cycles"] + 1
        result["cycle_attempts"] = result.get("cycle_attempts", 0) + 1
        save()
        try:
            await cycle()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Some native runners wrap cancellation as PythonException. Preserve
            # actual operator/task cancellation instead of entering recovery.
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError() from exc
            if args.fault_policy == "stop":
                raise
            if not await _pause_for_recovery(api, motion, exc, recover, save):
                return False
            continue
        result["completed_cycles"] += 1
        save()
        print(f"Cycle {result['completed_cycles']}/{args.cycles} completed", flush=True)
        await asyncio.sleep(args.cycle_delay)
    return True
