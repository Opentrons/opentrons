"""Bounded automatic plunger homing and controlled recovery for fixture faults."""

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
from typing import Any, Awaitable, Callable, Iterator, TypeVar
from uuid import uuid4

from hardware_testing.scripts.rail_lifetime_data import (
    PlungerRecorder,
    error_details,
    save_json,
)
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import TipStateType
from opentrons_shared_data.errors.exceptions import (
    CommandTimedOutError,
    PositionUnknownError,
    StallOrCollisionDetectedError,
    TipDetectorNotFound,
    UnmatchedTipPresenceStates,
)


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
    """Configure automatic homing limits, query retries and fallback fault behavior."""
    parser.add_argument(
        "--fault-policy",
        choices=["continue", "auto-home", "pause", "stop"],
        default=None,
        help="Hardware default: continue on optional read failures and auto-home known plunger faults. Other motion faults pause. Simulation default: stop.",
    )
    parser.add_argument(
        "--read-retries",
        type=int,
        default=2,
        help="Additional attempts for position queries and (in continue mode) raw tip sensor timeouts (default: 2)",
    )
    parser.add_argument(
        "--max-auto-recoveries",
        type=int,
        default=3,
        help="Maximum automatic recovery attempts per unfinished cycle (default: 3)",
    )
    parser.add_argument(
        "--recovery-delay",
        type=float,
        default=1,
        help="Seconds between a confirmed halt and automatic homing (default: 1)",
    )


def is_plunger_position_fault(exc: Exception, motion: PlungerRecorder) -> bool:
    """Identify P_L faults without treating unknown Q/Z collision state as lost steps."""
    if isinstance(exc, PositionUnknownError):
        axes = {axis.strip() for axis in exc.detail.get("axes", "").split(",")}
        return axes == {"P_L"}
    if isinstance(exc, StallOrCollisionDetectedError):
        move = motion.result.get("last_plunger_move", {})
        return (
            exc.detail.get("node") == "pipette_left"
            and move.get("axis") == "P_L"
            and move.get("cycle") == motion.result["attempted_cycles"]
            and move.get("phase") == motion.result["phase"]
            and move.get("status") == "FAIL"
        )
    return type(exc) is RuntimeError and str(exc).startswith("Plunger position error:")


async def save_motion_fault(
    api: OT3API, motion: PlungerRecorder, exc: Exception
) -> bool:
    """Halt the failed motion and archive its feedback."""
    result = motion.result
    result["fault_count"] = result.get("fault_count", 0) + 1
    halted = True
    try:
        await asyncio.wait_for(api.halt(), 10)
    except Exception as halt_error:
        result["halt_error"] = str(halt_error)
        halted = False
    motion.save_fault(exc)
    archive = motion.path / "faults"
    archive.mkdir(exist_ok=True)
    (archive / f"fault-{result['fault_count']:04d}.json").write_bytes(
        (motion.path / "fault.json").read_bytes()
    )
    return halted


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


_T = TypeVar("_T")


class _TipReadTimeout(Exception):
    """Distinguish a sensor timeout from a timeout moving the Q motor."""


def warn_read(motion: PlungerRecorder, source: str, exc: Exception) -> None:
    """Report missing optional data without marking the motion as failed."""
    result = motion.result
    result["read_warning_count"] = result.get("read_warning_count", 0) + 1
    record_event(motion, "read_warning", source=source, error=error_details(exc))
    print(
        f"WARNING: cycle {result['attempted_cycles']} {result['phase']} "
        f"{source}: {type(exc).__name__}: {exc}",
        flush=True,
    )


async def observe_tip(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    expected: TipStateType,
) -> None:
    """Allow missing optional sensor data only after Q has returned successfully."""
    try:
        await motion.observe_tip(api, expected)
    except (_TipReadTimeout, TipDetectorNotFound, UnmatchedTipPresenceStates) as exc:
        if args.fault_policy != "continue":
            raise
        warn_read(motion, "tip_sensor", exc)
        motion.tip_observation = {
            "expected": expected.name,
            "actual": "",
            "result": "READ_ERROR",
            "error": error_details(exc),
        }
        motion.tip_counts["read_errors"] = motion.tip_counts.get("read_errors", 0) + 1


def install_read_retries(
    api: OT3API, args: argparse.Namespace, motion: PlungerRecorder
) -> None:
    """Retry only read requests, never the surrounding movement."""

    async def retry_query(kind: str, query: Callable[[], Awaitable[_T]]) -> _T:
        attempt = 0
        while True:
            try:
                return await query()
            except (TimeoutError, CommandTimedOutError) as exc:
                if attempt >= args.read_retries:
                    raise
                attempt += 1
                key = f"{kind}_read_retries"
                motion.result[key] = motion.result.get(key, 0) + 1
                record_event(
                    motion,
                    f"{kind}_read_retry",
                    attempt=attempt,
                    error=error_details(exc),
                )
                print(
                    f"{kind.title()} query timeout; retry {attempt}/{args.read_retries}",
                    flush=True,
                )
                await asyncio.sleep(0.25)

    original = api.refresh_positions

    async def refresh(acquire_lock: bool = True) -> None:
        await retry_query("position", lambda: original(acquire_lock=acquire_lock))

    api.refresh_positions = refresh  # type: ignore[method-assign]

    if getattr(args, "fault_policy", None) != "continue" or not args.check_tip:
        return
    # OT3API.get_tip_presence_status also moves and homes Q. Only the backend
    # request between those motions is a retryable sensor read.
    read_tip = api._backend.get_tip_status

    async def sensor(*params: Any, **kwargs: Any) -> TipStateType:
        try:
            return await retry_query("tip", lambda: read_tip(*params, **kwargs))
        except (TimeoutError, CommandTimedOutError) as exc:
            raise _TipReadTimeout(str(exc)) from exc

    api._backend.get_tip_status = sensor  # type: ignore[method-assign]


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


async def pause_for_recovery(
    api: OT3API,
    motion: PlungerRecorder,
    exc: Exception,
    recover: Callable[[], Awaitable[None]],
    save: Callable[[], None],
    fault_recorded: bool = False,
) -> bool:
    """Keep the process alive until the operator stops or confirms recovery."""
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError() from exc
    result = motion.result
    while True:
        if not fault_recorded:
            await save_motion_fault(api, motion, exc)
        fault_recorded = False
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


async def _handle_cycle_fault(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    exc: Exception,
    recover: Callable[[], Awaitable[None]],
    auto_recover: Callable[[], Awaitable[None]] | None,
    save: Callable[[], None],
    attempts: int,
) -> tuple[bool, int]:
    result = motion.result
    eligible = args.fault_policy in (
        "auto-home",
        "continue",
    ) and is_plunger_position_fault(exc, motion)
    if not eligible or auto_recover is None or attempts >= args.max_auto_recoveries:
        if eligible and attempts >= args.max_auto_recoveries:
            record_event(motion, "auto_recovery_limit", attempts=attempts)
        return await pause_for_recovery(api, motion, exc, recover, save), 0
    halted = await save_motion_fault(api, motion, exc)
    if not halted:
        return (
            await pause_for_recovery(
                api, motion, exc, recover, save, fault_recorded=True
            ),
            0,
        )
    attempts += 1
    result["auto_recovery_attempts"] = result.get("auto_recovery_attempts", 0) + 1
    failed_phase = result["phase"]
    result.update(status="recovering", phase="AutoRecovery", error=str(exc))
    record_event(
        motion,
        "auto_recovery_start",
        failed_phase=failed_phase,
        attempt=attempts,
        error=error_details(exc),
    )
    save()
    print(
        f"AUTO HOME: cycle {result['attempted_cycles']}, phase {failed_phase}; recovery {attempts}/{args.max_auto_recoveries}",
        flush=True,
    )
    try:
        await asyncio.sleep(args.recovery_delay)
        await auto_recover()
    except asyncio.CancelledError:
        raise
    except Exception as recovery_error:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError() from recovery_error
        record_event(
            motion, "auto_recovery_failed", error=error_details(recovery_error)
        )
        return await pause_for_recovery(api, motion, recovery_error, recover, save), 0
    result["auto_recovery_count"] = result.get("auto_recovery_count", 0) + 1
    result["recovery_count"] = result.get("recovery_count", 0) + 1
    result.update(status="running", error="")
    record_event(motion, "auto_recovered", failed_phase=failed_phase, attempt=attempts)
    save()
    return True, attempts


async def _periodic_home_after_cycle(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    home: Callable[[], Awaitable[None]],
    recover: Callable[[], Awaitable[None]],
    save: Callable[[], None],
) -> bool:
    result = motion.result
    result["phase"] = "PeriodicHome"
    record_event(
        motion, "periodic_home_start", completed_cycles=result["completed_cycles"]
    )
    save()
    print(
        f"PERIODIC HOME: after {result['completed_cycles']} completed cycles",
        flush=True,
    )
    try:
        await home()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError() from exc
        record_event(motion, "periodic_home_failed", error=error_details(exc))
        if args.fault_policy == "stop":
            raise
        return await pause_for_recovery(api, motion, exc, recover, save)
    result["periodic_home_count"] = result.get("periodic_home_count", 0) + 1
    result["last_periodic_home_cycle"] = result["completed_cycles"]
    record_event(
        motion, "periodic_home_completed", completed_cycles=result["completed_cycles"]
    )
    save()
    return True


async def run_cycles(
    api: OT3API,
    args: argparse.Namespace,
    motion: PlungerRecorder,
    cycle: Callable[[], Awaitable[None]],
    recover: Callable[[], Awaitable[None]],
    save: Callable[[], None],
    auto_recover: Callable[[], Awaitable[None]] | None = None,
    periodic_home: Callable[[], Awaitable[None]] | None = None,
    recover_collision: Callable[[StallOrCollisionDetectedError], Awaitable[None]]
    | None = None,
) -> bool:
    """Count complete cycles and bound automatic recovery of identified P_L faults."""
    result = motion.result
    automatic_attempts = 0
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
            if (
                isinstance(exc, StallOrCollisionDetectedError)
                and recover_collision is not None
            ):
                await recover_collision(exc)
                continue
            if args.fault_policy == "stop":
                raise
            proceed, automatic_attempts = await _handle_cycle_fault(
                api, args, motion, exc, recover, auto_recover, save, automatic_attempts
            )
            if not proceed:
                return False
            continue
        result["completed_cycles"] += 1
        automatic_attempts = 0
        save()
        print(f"Cycle {result['completed_cycles']}/{args.cycles} completed", flush=True)
        interval = getattr(args, "home_interval", 0)
        if (
            periodic_home is not None
            and interval
            and result["completed_cycles"] % interval == 0
        ):
            if not await _periodic_home_after_cycle(
                api, args, motion, periodic_home, recover, save
            ):
                return False
        await asyncio.sleep(args.cycle_delay)
    return True
