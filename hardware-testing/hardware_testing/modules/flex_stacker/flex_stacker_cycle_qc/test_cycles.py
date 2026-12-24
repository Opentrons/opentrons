"""Cycle labware on one Flex Stacker, counting only complete transfers."""

import asyncio
from datetime import datetime, timezone
from typing import List, Union

from hardware_testing.data import ui
from hardware_testing.data.csv_report import (
    CSVReport,
    CSVLine,
    CSVLineRepeating,
    CSVResult,
)
from opentrons.config.feature_flags import flex_stacker_tof_sensors_disabled
from opentrons.drivers.flex_stacker.driver import FlexStackerDriver
from opentrons.hardware_control.modules import FlexStacker
from opentrons_shared_data.errors.exceptions import FlexStackerShuttleMissingError

from .checkpoint import Checkpoint


# Budget for a complete operation, including sensing and multiple motor commands.
STEP_TIMEOUT = 120.0


async def check_resume_position(
    stacker: FlexStacker, state: Checkpoint, *, homed: bool
) -> None:
    """Check the starting position, then verify the result of normal homing."""
    driver = stacker._driver
    if not isinstance(driver, FlexStackerDriver):
        raise TypeError(f"{state.serial}: unexpected driver")
    stage = "after home" if homed else "before home"
    if await driver.get_estop_engaged():
        raise RuntimeError(f"{state.serial} {stage}: ESTOP engaged")
    if not await driver.get_hopper_door_closed():
        raise RuntimeError(f"{state.serial} {stage}: hopper door open")
    if state.sense and flex_stacker_tof_sensors_disabled():
        raise RuntimeError(f"{state.serial} {stage}: labware detection disabled")

    platform = await driver.get_platform_status()
    switches = await driver.get_limit_switches_status()
    print(f"{state.serial} {stage}: {platform} {switches}", flush=True)
    problems = []
    if not platform.E or platform.R:
        problems.append("shuttle not extended")
    if not switches.ZR or switches.ZE:
        problems.append("Z not retracted")
    # home_all() closes the latch and extends X. Verify both on fresh
    # readings before dispensing, even when home_all() returns normally.
    if switches.XR or (homed and not switches.XE):
        problems.append("X not extended" if homed else "X retract switch active")
    if homed and not switches.LR:
        problems.append("latch not closed")
    if problems:
        raise RuntimeError(f"{state.serial} {stage}: {', '.join(problems)}")


def build_csv_lines() -> List[Union[CSVLine, CSVLineRepeating]]:
    """Keep the original cycle line and record the current operation separately."""
    return [
        CSVLine("cycle", [int, CSVResult]),
        CSVLine("segment", [str, int, int, float, bool]),
        CSVLine("progress", [str, int, str, str, str, str]),
    ]


def _checkpoint(
    report: CSVReport,
    section: str,
    completed: int,
    target: int,
    port: str,
    phase: str,
    status: str,
    state: Checkpoint,
    simulate: bool,
    initial: int,
    detail: str = "",
) -> None:
    # Serialize both rows together. CSVReport joins fields without escaping.
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    message = " ".join(detail.split()).replace(",", ";")
    result = {"PASS": CSVResult.PASS, "FAIL": CSVResult.FAIL}.get(status)
    state.completed = completed
    state.status = status
    state.phase = phase
    state.detail = detail
    state.updated = timestamp
    state.report = str(report.file_path)
    state.save(simulate)
    report(section, "cycle", [completed, result])
    report(
        section,
        "segment",
        [state.batch, initial, completed - initial, state.height, state.sense],
    )
    report(section, "progress", [status, target, phase, port, timestamp, message])
    path = report.file_path
    temp = path.with_suffix(".csv.tmp")
    temp.write_text(str(report) + "\n", encoding="utf-8")
    temp.replace(path)


async def run(
    stacker: FlexStacker,
    report: CSVReport,
    section: str,
    cycles: int,
    labware_height: float,
    labware_sense: bool,
    state: Checkpoint,
    simulate: bool,
) -> bool:
    """Run one device. A failed or ambiguous transfer must never be replayed."""
    serial = stacker.device_info["serial"]
    port = stacker.port or "simulated"
    resuming = state.status != "NEW" and not simulate
    initial = completed = state.completed
    phase = "HOME"

    def record(status: str, detail: str = "") -> None:
        _checkpoint(
            report,
            section,
            completed,
            cycles,
            port,
            phase,
            status,
            state,
            simulate,
            initial,
            detail,
        )

    ui.print_header(f"Cycle Test - {serial} ({port})")
    print(state.describe(), flush=True)
    try:
        record("RUNNING")
        await asyncio.wait_for(stacker.home_all(), STEP_TIMEOUT)
        if resuming:
            phase = "VERIFY_HOME"
            await asyncio.wait_for(
                check_resume_position(stacker, state, homed=True), STEP_TIMEOUT
            )
        phase = "DISPENSE"
        record("RUNNING")
        while completed < cycles:
            await asyncio.wait_for(
                stacker.dispense_labware(
                    labware_height,
                    enforce_hopper_lw_sensing=labware_sense,
                    enforce_shuttle_lw_sensing=labware_sense,
                ),
                STEP_TIMEOUT,
            )
            phase = "STORE"
            record("RUNNING")
            await asyncio.wait_for(
                stacker.store_labware(
                    labware_height, enforce_shuttle_lw_sensing=labware_sense
                ),
                STEP_TIMEOUT,
            )
            completed += 1
            phase = "DONE" if completed == cycles else "DISPENSE"
            record("PASS" if completed == cycles else "RUNNING")
            print(f"{serial}: Cycle {completed}/{cycles} Completed", flush=True)
    except (Exception, asyncio.CancelledError) as exc:
        detail = f"{type(exc).__name__}: {exc}"
        if isinstance(exc, FlexStackerShuttleMissingError):
            # Use cached states only. Never issue extra commands on a fault.
            detail += (
                f" cached platform={stacker.platform_state}"
                f" latch={stacker.latch_state} door={stacker.hopper_door_state}"
            )
        if isinstance(exc, asyncio.TimeoutError) and not str(exc):
            detail = f"Timeout after {STEP_TIMEOUT:g}s"
        status = "INTERRUPTED" if isinstance(exc, asyncio.CancelledError) else "FAIL"
        print(
            f"ERROR: {serial} ({port}) {status} {phase} "
            f"completed={completed}/{cycles} {detail}",
            flush=True,
        )
        record(status, detail)
        if isinstance(exc, asyncio.CancelledError):
            raise
        return False
    return True
