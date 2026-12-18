"""FLEX Stacker QC."""

from os import environ

# NOTE: this is required to get WIFI test to work
if "OT_SYSTEM_VERSION" not in environ:
    environ["OT_SYSTEM_VERSION"] = "0.0.0"

import argparse
import asyncio
import re
import subprocess
from pathlib import Path
from uuid import uuid4

from hardware_testing.data import create_run_id, ui
from hardware_testing.data.csv_report import (
    CSVReport,
    CSVResult,
    META_DATA_TITLE,
    META_DATA_TEST_DEVICE_ID,
)
from opentrons.config import IS_ROBOT

from .config import TestSection, TestConfig, build_report, TESTS
from .utils import find_stacker_ports, get_estop
from opentrons.hardware_control.execution_manager import ExecutionManager
from opentrons.drivers.rpi_drivers.types import USBPort
from opentrons.hardware_control.modules.flex_stacker import FlexStacker


TEST_NAME = Path(__file__).parent.name.replace("_", "-")
CURRENT_SECTIONS = {
    TestSection.L_AXIS_CURRENT_SPEED,
    TestSection.Z_AXIS_CURRENT_SPEED,
    TestSection.X_AXIS_CURRENT_SPEED,
}


async def _run_tests(cfg: TestConfig, stacker: FlexStacker, report: CSVReport) -> None:
    if not cfg.simulate:
        if await get_estop(stacker):
            ui.print_error("ESTOP is pressed, please release it before starting")
            ui.get_user_ready("Release ESTOP")
            if await get_estop(stacker):
                raise RuntimeError("ESTOP is still pressed, cannot start tests")
        await stacker.home_all()
        await stacker._reader.read()

    for section, test_run in cfg.tests.items():
        ui.print_title(section.value)
        await test_run(stacker, report, section.value)


async def _run_device(
    cfg: TestConfig, port: str, operator: str, run_id: str | None, index: int
) -> str:
    stacker = await FlexStacker.build(
        port=port,
        usb_port=USBPort(port, 0),
        hw_control_loop=asyncio.get_running_loop(),
        simulating=cfg.simulate,
        sim_serial_number="FLEX1234" if cfg.simulate else None,
        execution_manager=ExecutionManager(),
        disconnected_callback=lambda *args: None,
        error_callback=lambda *args: None,
    )
    try:
        report = build_report(TEST_NAME, run_id)
        report.set_operator(operator)
        serial = (stacker.device_info.get("serial") or "").strip() or "UNKNOWN"
        if run_id is not None:
            # The index also distinguishes devices with duplicate or unset serials.
            # Current tests read the device ID without scanning a barcode.
            report(META_DATA_TITLE, META_DATA_TEST_DEVICE_ID, [serial, None, None])
            report("STACKER", "port", [port or "simulated"])
            report("STACKER", "status", ["RUNNING", None])
            tag = f"{serial}-{index:02d}-{Path(port).name or 'simulated'}"
        else:
            tag = serial
        report.set_tag(re.sub(r"[^a-zA-Z0-9_.-]", "_", tag))
        print(f"{serial} -> {report.file_path}")
        try:
            await _run_tests(cfg, stacker, report)
        except (Exception, asyncio.CancelledError, KeyboardInterrupt):
            if run_id is not None:
                report("STACKER", "status", ["INTERRUPTED", None])
            raise

        if run_id is None:
            report.save_to_disk()
            report.print_results()
            return ""

        results = [report[s.value].result_passed for s in cfg.tests]
        status = (
            "FAIL" if False in results else "INCOMPLETE" if None in results else "PASS"
        )
        report(
            "STACKER",
            "status",
            [status, CSVResult(status) if status != "INCOMPLETE" else None],
        )
        return f"{serial}  {port}  {status}  {report.file_path}"
    finally:
        await stacker.cleanup()


async def _main(cfg: TestConfig, all_stackers: bool = False) -> None:
    ui.print_title(TEST_NAME.upper())
    ports = [""] if cfg.simulate else find_stacker_ports()
    ports = sorted(ports) if all_stackers else ports[:1]
    run_id = f"{create_run_id()}-{uuid4().hex[:8]}" if all_stackers else None
    if not cfg.simulate:
        print("Stacker ports in test order:", ", ".join(ports))
        if IS_ROBOT:
            print("Stopping the robot server")
            subprocess.run(["systemctl", "stop", "opentrons-robot-server"], check=True)
    operator = "simulating" if cfg.simulate else input("enter OPERATOR name: ")
    summary = []
    for index, port in enumerate(ports, start=1):
        ui.print_title(f"{index}/{len(ports)}  {port or 'simulated'}")
        result = await _run_device(cfg, port, operator, run_id, index)
        if result:
            print(result)
            summary.append(result)
    ui.print_title("DONE")
    if summary:
        print("\n".join(summary))


def _parse_args(argv: list[str] | None = None) -> tuple[TestConfig, bool]:
    parser = argparse.ArgumentParser()
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument(
        "--current-only",
        action="store_true",
        help="Run L, Z and X current/speed tests only",
    )
    parser.add_argument(
        "--all-stackers",
        action="store_true",
        help="Run current/speed tests sequentially on all detected stackers, saving one CSV per port",
    )
    for s in TestSection:
        parser.add_argument(f"--skip-{s.value.lower()}", action="store_true")
        parser.add_argument(f"--only-{s.value.lower()}", action="store_true")
    args = parser.parse_args(argv)
    selected = {s: f for s, f in TESTS if getattr(args, f"only_{s.value.lower()}")}
    if len(selected) > 1:
        parser.error('use "--only" for just one test')
    if not selected:
        selected = {
            s: f for s, f in TESTS if not getattr(args, f"skip_{s.value.lower()}")
        }
    if args.current_only or args.all_stackers:
        selected = {s: f for s, f in selected.items() if s in CURRENT_SECTIONS}
        if not selected:
            parser.error("select at least one current/speed test")
    return TestConfig(simulate=args.simulate, tests=selected), args.all_stackers


if __name__ == "__main__":
    asyncio.run(_main(*_parse_args()))
