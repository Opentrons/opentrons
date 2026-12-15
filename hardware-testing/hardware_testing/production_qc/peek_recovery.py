"""Recover identified pipette homing faults without discarding a PEEK run."""

import asyncio
import json
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable, Iterator
from uuid import uuid4

from hardware_testing.data.csv_report_io import _atomic_write_text
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import Axis, CriticalPoint, EstopState, OT3Mount
from opentrons.types import Point
from opentrons_shared_data.errors.exceptions import (
    MoveConditionNotMetError,
    StallOrCollisionDetectedError,
)

_active: ContextVar["HomingRecovery | None"] = ContextVar("peek_recovery", default=None)


class HomingRecovery:
    """Try plunger recovery, one full home, then wait for explicit resume."""

    def __init__(
        self,
        path: Path,
        full_home: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        """Store recovery evidence beside this run's CSVs."""
        self.path = path
        self.failures = 0
        self._full_home = full_home
        self._full_home_error = ""

    def event(self, kind: str, **details: object) -> None:
        """Append evidence without replacing earlier failures."""
        self.path.mkdir(parents=True, exist_ok=True)
        with (self.path / "recovery_events.jsonl").open(
            "a", encoding="utf-8"
        ) as output:
            output.write(
                json.dumps(
                    {
                        "utc_time": datetime.now(timezone.utc).isoformat(),
                        "kind": kind,
                        **details,
                    }
                )
                + "\n"
            )

    async def pause(self, reason: str) -> None:
        """Wait without motion; accept only a matching operator resume request."""
        token = uuid4().hex
        status = self.path / "recovery_status.json"
        control = self.path / "recovery_control.json"
        request = {"action": "resume", "fault_id": token, "fixture_ready": True}
        _atomic_write_text(
            status,
            json.dumps(
                {
                    "status": "paused",
                    "reason": reason,
                    "fault_id": token,
                    "homing_failures": self.failures,
                }
            )
            + "\n",
        )
        self.event("paused", fault_id=token, reason=reason)
        print(
            f"PEEK PAUSED: {reason}\nInspect the pipette/fixture before resuming.\n"
            f"Resume: printf '%s' '{json.dumps(request)}' > {control}",
            flush=True,
        )
        while True:
            await asyncio.sleep(1)
            try:
                data = json.loads(control.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                continue
            control.unlink(missing_ok=True)
            if not isinstance(data, dict) or data.get("fault_id") != token:
                self.event("control_rejected")
                continue
            if data.get("action") == "stop":
                raise asyncio.CancelledError("Operator stopped paused PEEK test")
            if data.get("action") == "resume" and data.get("fixture_ready") is True:
                self.event("operator_resume", fault_id=token)
                _atomic_write_text(status, json.dumps({"status": "recovering"}) + "\n")
                return

    async def home(
        self,
        api: OT3API,
        mount: OT3Mount,
        action: Callable[[], Awaitable[None]],
    ) -> None:
        """Never continue testing until homing has succeeded with estop released."""
        attempts = 0
        recovering = False
        full_home_attempted = False
        while True:
            if api.get_estop_state() not in (
                EstopState.DISENGAGED,
                EstopState.NOT_PRESENT,
            ):
                await self.pause(
                    "Emergency stop engaged; release and acknowledge it before resume"
                )
                continue
            try:
                await action()
            except (StallOrCollisionDetectedError, MoveConditionNotMetError) as exc:
                expected_node = (
                    "pipette_left" if mount == OT3Mount.LEFT else "pipette_right"
                )
                # Never absorb a Z/gantry fault or an unidentified controller error.
                if exc.detail.get("node") != expected_node:
                    raise
                self.failures += 1
                recovering = True
                self.event(
                    "home_failed", mount=mount.name, error=str(exc), detail=exc.detail
                )
                await self._confirm_halt(api)
                if attempts >= 3:
                    if not full_home_attempted and self._full_home is not None:
                        full_home_attempted = True
                        if await self._try_full_home(api):
                            # Complete the original plunger-home request with its
                            # original current/speed settings before returning.
                            continue
                    await self.pause(
                        f"Plunger/full-axis recovery did not complete: {self._full_home_error or str(exc)}"
                    )
                    attempts = 0
                    full_home_attempted = False
                else:
                    attempts += 1
                    print(
                        f"PEEK homing retry {attempts}/3 in 5 seconds: {exc}",
                        flush=True,
                    )
                    await asyncio.sleep(5)
            else:
                if recovering:
                    self.event("home_recovered", mount=mount.name)
                    _atomic_write_text(
                        self.path / "recovery_status.json",
                        json.dumps(
                            {
                                "status": "running",
                                "homing_failures": self.failures,
                            }
                        )
                        + "\n",
                    )
                return

    async def _try_full_home(self, api: OT3API) -> bool:
        """Try once; any axis or position-restore failure requires operator review."""
        if api.get_estop_state() not in (EstopState.DISENGAGED, EstopState.NOT_PRESENT):
            self._full_home_error = "Emergency stop engaged before full-axis home"
            return False
        assert self._full_home is not None
        self.event("full_home_start")
        print("PEEK recovery: full-axis home, then restore test position", flush=True)
        try:
            await self._full_home()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._full_home_error = f"{type(exc).__name__}: {exc}"
            self.event("full_home_failed", error=str(exc))
            await self._confirm_halt(api)
            return False
        self.event("full_home_restored")
        self._full_home_error = ""
        return True

    async def _confirm_halt(self, api: OT3API) -> None:
        while True:
            try:
                await asyncio.wait_for(api.halt(), 10)
                return
            except Exception as halt_error:
                self.event("halt_failed", error=str(halt_error))
                await self.pause(f"Unable to confirm motor stop: {halt_error}")


async def capture_test_position(api: OT3API) -> Callable[[], Awaitable[None]]:
    """Capture gantry positions before faults; restore XY at home height, then Z."""
    positions: dict[OT3Mount, Point] = {}
    for mount in (OT3Mount.LEFT, OT3Mount.RIGHT):
        if api.axis_is_present(Axis.by_mount(mount)):
            positions[mount] = await api.gantry_position(mount, CriticalPoint.MOUNT)
    if not positions:
        raise RuntimeError("No gantry positions available for full-axis recovery")

    async def full_home_and_restore() -> None:
        await api.home()
        reference = next(iter(positions))
        home = await api.gantry_position(reference, CriticalPoint.MOUNT)
        target = positions[reference]
        # Keep Z retracted during the XY return; do not perform a diagonal descent.
        await api.move_to(
            reference,
            target._replace(z=home.z),
            critical_point=CriticalPoint.MOUNT,
        )
        for mount, position in positions.items():
            await api.move_to(mount, position, critical_point=CriticalPoint.MOUNT)

    return full_home_and_restore


@contextmanager
def use_recovery(recovery: HomingRecovery) -> Iterator[None]:
    """Scope recovery to one DUT, including its independent current test."""
    token = _active.set(recovery)
    try:
        yield
    finally:
        _active.reset(token)


async def home_with_recovery(
    api: OT3API,
    mount: OT3Mount,
    action: Callable[[], Awaitable[None]],
) -> None:
    """Use persistent homing recovery only inside a PEEK run."""
    recovery = _active.get()
    if recovery is None:
        await action()
    else:
        await recovery.home(api, mount, action)


def failure_count() -> int:
    """Include recovered homing failures in the test verdict."""
    recovery = _active.get()
    return recovery.failures if recovery is not None else 0
