"""Post-burn-in PEEK current test from mp.pipette.qc.2026.6.9 (4225b5a50a).

Keep the reference PEEK matrix, motion routines and thresholds. Always continue
after measurement failures, retaining them in the independent report. Reuse the connected API and mount; do not prompt or upload data.
"""

from pathlib import Path
from typing import Any

from hardware_testing.data import get_git_description, ui
from hardware_testing.data.csv_report_io import save_report_atomically
from hardware_testing.data.csv_report import (
    CSVLine,
    CSVReport,
    CSVResult,
    CSVSection,
    META_DATA_TITLE,
    META_DATA_TEST_TAG,
)
from hardware_testing.opentrons_api import helpers_ot3
from hardware_testing.production_qc import pipette_current_speed_qc_ot3 as current_qc
from hardware_testing.production_qc import peek_recovery
from opentrons.hardware_control.ot3api import OT3API
from opentrons.hardware_control.types import OT3Mount
from opentrons_shared_data.errors.exceptions import StallOrCollisionDetectedError


SOURCE_REVISION = "4225b5a50ae98e4e0358454802b0b8b15716d803"
DEFAULT_TRIALS = 5
PEEK_CURRENTS = (0.30, 0.40, 0.45, 0.50, 0.55, 0.75, 1.00)
PEEK_SPEEDS = (50.0, 70.0, 80.0, 90.0)
STALL_THRESHOLD_MM = 0.1
TEST_ACCELERATION = 1500.0


async def _home_plunger(api: OT3API, mount: OT3Mount) -> None:
    await peek_recovery.home_with_recovery(
        api, mount, lambda: current_qc._home_plunger(api, mount)
    )


def _build_report(trials: int, run_id: str, threshold: float) -> CSVReport:
    sections = [
        CSVSection(
            title=current_qc._get_section_tag(current),
            lines=[
                CSVLine(
                    current_qc._get_test_tag(
                        current, speed, trial, direction, position
                    ),
                    [float, float, float, float, CSVResult]
                    if current >= threshold
                    else [float, float, float, float],
                )
                for speed in PEEK_SPEEDS
                for trial in range(trials)
                for direction in ("down", "up")
                for position in ("start", "end")
            ],
        )
        for current in PEEK_CURRENTS
    ]
    sections.append(
        CSVSection(
            title="PEEK_CURRENT_SUMMARY",
            lines=[
                CSVLine("source_revision", [str]),
                CSVLine("must_pass_current_a", [float]),
                CSVLine("completed_matrix", [bool]),
                CSVLine("failed_directions", [str]),
                CSVLine("execution_error", [str]),
                CSVLine("result", [CSVResult]),
            ],
        )
    )
    return CSVReport(
        test_name="peek-current-speed-qc-ot3", sections=sections, run_id=run_id
    )


def _save(report: CSVReport, path: Path) -> None:
    save_report_atomically(report, path)


async def _alignment(
    api: OT3API,
    mount: OT3Mount,
    report: CSVReport,
    path: Path,
    current: float,
    speed: float,
    trial: int,
    direction: str,
    position: str,
    threshold: float,
) -> bool:
    axis = current_qc.Axis.of_main_tool_actuator(mount)
    # Match the reference helper's position reads and unrounded comparison.
    motor = (await api.current_position_ot3(mount))[axis]
    encoder = (
        (await api.encoder_current_position_ot3(mount))[axis]
        if not api.is_simulator
        else motor
    )
    passed = abs(motor - encoder) < STALL_THRESHOLD_MM
    values: list[Any] = [
        round(current, 2),
        round(speed, 2),
        round(motor, 2),
        round(encoder, 2),
    ]
    if current >= threshold:
        values.append(CSVResult.from_bool(passed))
    report(
        current_qc._get_section_tag(current),
        current_qc._get_test_tag(current, speed, trial, direction, position),
        values,
    )
    _save(report, path)
    return passed


async def _direction(
    api: OT3API,
    mount: OT3Mount,
    report: CSVReport,
    path: Path,
    current: float,
    speed: float,
    trial: int,
    direction: str,
    threshold: float,
) -> bool:
    top, _, bottom, _ = helpers_ot3.get_plunger_positions_ot3(api, mount)
    if not await _alignment(
        api, mount, report, path, current, speed, trial, direction, "start", threshold
    ):
        return False
    target = bottom if direction == "down" else top + 1.0
    try:
        await current_qc._move_plunger(
            api, mount, target, speed, current, TEST_ACCELERATION
        )
        return await _alignment(
            api, mount, report, path, current, speed, trial, direction, "end", threshold
        )
    except StallOrCollisionDetectedError:
        # A stall before end feedback must still be visible as a failed direction.
        await _home_plunger(api, mount)
        return False


async def _matrix(
    api: OT3API,
    mount: OT3Mount,
    report: CSVReport,
    path: Path,
    trials: int,
    threshold: float,
    continue_after_stall: bool,
    failures: list[str],
) -> bool:
    for current in PEEK_CURRENTS:
        for speed in PEEK_SPEEDS:
            for trial in range(trials):
                ui.print_header(
                    f"PEEK CURRENT={current} A SPEED={speed} mm/s TRIAL={trial + 1}/{trials}"
                )
                await _home_plunger(api, mount)
                for direction in ("down", "up"):
                    if not await _direction(
                        api,
                        mount,
                        report,
                        path,
                        current,
                        speed,
                        trial,
                        direction,
                        threshold,
                    ):
                        failures.append(
                            f"{current}A/{speed}mm_s/trial-{trial + 1}/{direction}"
                        )
                        # Recover before the next direction at every current,
                        # regardless of the legacy continuation flag.
                        await _home_plunger(api, mount)
    return True


async def run_after_burn_in(
    api: OT3API,
    mount: OT3Mount,
    path: Path,
    run_id: str,
    expected_sn: str,
    progress: str | None,
    trials: int = DEFAULT_TRIALS,
    continue_after_stall: bool = False,
) -> Path:
    """Run one PEEK matrix on the same DUT and save a separate incremental CSV."""
    if trials < 1:
        raise ValueError("Current-test trials must be positive")
    dut = helpers_ot3.DeviceUnderTest.by_mount(mount)
    sn = helpers_ot3._get_serial_for_dut(api, dut)
    if sn != expected_sn:
        raise ValueError("Pipette SN changed before post-burn-in current test")
    instrument = api._pipette_handler.get_pipette(mount)
    # The reference applies 0.45 A to PEEK multi-channel, 0.50 A to single.
    threshold = 0.45 if instrument.config.channels == 8 else 0.50
    report = _build_report(trials, run_id, threshold)
    report.set_operator("operator")
    report(
        META_DATA_TITLE,
        META_DATA_TEST_TAG,
        [f"{sn}_{mount.name.lower()}_progress-{progress or 'UNSPECIFIED'}_peek"],
    )
    report.set_device_id(sn, sn)
    report.set_robot_id(helpers_ot3.get_robot_serial_ot3(api))
    report.set_firmware(api.fw_version)
    report.set_version(get_git_description())
    report("PEEK_CURRENT_SUMMARY", "source_revision", [SOURCE_REVISION])
    report("PEEK_CURRENT_SUMMARY", "must_pass_current_a", [threshold])
    _save(report, path)
    failures: list[str] = []
    complete = False
    execution_error = ""
    initial_homing_failures = peek_recovery.failure_count()
    print(f"Starting post-burn-in PEEK current test: {path}", flush=True)
    try:
        complete = await _matrix(
            api, mount, report, path, trials, threshold, continue_after_stall, failures
        )
    except BaseException as exc:
        execution_error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        required_failed = any(float(f.split("A/", 1)[0]) >= threshold for f in failures)
        homing_failures = peek_recovery.failure_count() - initial_homing_failures
        if homing_failures:
            failures.append(
                f"Homing failures: {homing_failures}; see recovery_events.jsonl"
            )
        passed = (
            complete
            and not required_failed
            and not execution_error
            and not homing_failures
        )
        report("PEEK_CURRENT_SUMMARY", "completed_matrix", [complete])
        report(
            "PEEK_CURRENT_SUMMARY", "failed_directions", ["; ".join(failures) or "N/A"]
        )
        report("PEEK_CURRENT_SUMMARY", "execution_error", [execution_error or "N/A"])
        report("PEEK_CURRENT_SUMMARY", "result", [CSVResult.from_bool(passed)])
        _save(report, path)
        print(
            f"PEEK current test {'PASS' if passed else 'FAIL/INCOMPLETE'}; CSV: {path}",
            flush=True,
        )
    return path
