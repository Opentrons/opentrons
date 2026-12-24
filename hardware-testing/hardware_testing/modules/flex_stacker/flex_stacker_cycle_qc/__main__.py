"""FLEX Stacker Cycle QC Test."""

import argparse
import asyncio
import subprocess
from contextlib import AsyncExitStack
from typing import Optional
import fcntl
from os import environ
from pathlib import Path
from uuid import uuid4

from serial.tools.list_ports import comports  # type: ignore[import]
from opentrons.drivers.flex_stacker.driver import FlexStackerDriver

from hardware_testing.data import create_run_id, ui
from hardware_testing.data.csv_report import CSVReport

from .checkpoint import Checkpoint, directory, show_progress, validate_serial
from .test_cycles import check_resume_position
from opentrons.hardware_control.modules.flex_stacker import (
    MIN_LABWARE_HEIGHT,
    MAX_LABWARE_HEIGHT,
)
from .config import TestSection, TestConfig, build_report, TESTS
from opentrons.hardware_control.modules import FlexStacker
from opentrons.hardware_control.execution_manager import ExecutionManager
from opentrons.drivers.rpi_drivers.types import USBPort

STACKER_VID = 0x483
STACKER_PID = 0xEF24

WRITE_TIMEOUT = 5.0
SETUP_TIMEOUT = 120.0
DEFAULT_NUM_CYCLES = 500
DEFAULT_LABWARE_HEIGHT = 102.0  # mm, tiprack

# NOTE: this is required to get WIFI test to work
if "OT_SYSTEM_VERSION" not in environ:
    environ["OT_SYSTEM_VERSION"] = "0.0.0"


async def _connect(port: str, is_simulating: bool) -> FlexStacker:
    def on_error(exc: Exception, model: str, port: str, serial: str | None) -> None:
        ui.print_error(f"{serial} ({port}) background polling: {exc!r}")

    return await FlexStacker.build(
        port=port,
        usb_port=USBPort(port, 0),
        hw_control_loop=asyncio.get_running_loop(),
        simulating=is_simulating,
        execution_manager=ExecutionManager(),
        disconnected_callback=lambda *args: None,
        error_callback=on_error,
    )


async def _identify(port: str) -> str:
    """Read identity only, without starting polling or changing motion settings."""
    driver = await FlexStackerDriver.create(port=port, loop=asyncio.get_running_loop())
    try:
        async with driver._connection._serial.timeout_override(
            "write_timeout", WRITE_TIMEOUT
        ):
            return (await driver.get_device_info()).sn.strip()
    finally:
        await driver.disconnect()


async def _run_device(
    stacker: FlexStacker,
    report: CSVReport,
    cfg: TestConfig,
    state: Checkpoint,
    resources: AsyncExitStack,
) -> bool:
    try:
        for section, test_run in cfg.tests.items():
            if not await test_run(
                stacker,
                report,
                section.value,
                state.target,
                state.height,
                state.sense,
                state,
                cfg.simulate,
            ):
                return False
        return True
    finally:
        await resources.aclose()


def _lock(resources: AsyncExitStack, name: str, simulate: bool) -> None:
    folder = directory(simulate) / "locks"
    folder.mkdir(parents=True, exist_ok=True)
    stream = resources.enter_context((folder / name).open("a"))
    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


async def _open_selected(
    setup: AsyncExitStack, ports: list[str], serials: list[str], simulate: bool
) -> dict[str, tuple[FlexStacker, AsyncExitStack]]:
    devices = {}
    for port in ports:
        resources = await setup.enter_async_context(AsyncExitStack())
        try:
            _lock(resources, "port-" + Path(port).name, simulate)
        except BlockingIOError:
            if not serials:
                raise RuntimeError(f"Stacker port already in use: {port}")
            continue
        expected = None
        if serials and not simulate:
            try:
                expected = await asyncio.wait_for(_identify(port), SETUP_TIMEOUT)
            except Exception as exc:
                ui.print_warning(f"Cannot identify {port}: {exc!r}")
            if expected not in serials:
                await resources.aclose()
                continue
        print(f"Connecting to {port or 'simulator'}", flush=True)
        stacker = await asyncio.wait_for(_connect(port, simulate), SETUP_TIMEOUT)
        try:
            if not simulate:
                driver = stacker._driver
                if not isinstance(driver, FlexStackerDriver):
                    raise TypeError(f"Unexpected driver on {port}")
                await resources.enter_async_context(
                    driver._connection._serial.timeout_override(
                        "write_timeout", WRITE_TIMEOUT
                    )
                )
        finally:
            resources.push_async_callback(stacker.cleanup)
        sn = validate_serial(stacker.device_info["serial"].strip())
        if sn in devices:
            raise ValueError(f"duplicate serial {sn!r} on {port}")
        if (expected and sn != expected) or (serials and sn not in serials):
            raise ValueError(f"Unexpected device {sn!r} on {port}")
        _lock(resources, "sn-" + sn, simulate)
        devices[sn] = (stacker, resources)
    missing = set(serials) - devices.keys()
    if missing:
        raise ValueError(f"Unavailable Stacker(s): {sorted(missing)}")
    return devices


def _plan(
    sn: str,
    simulate: bool,
    run_id: str,
    cycles: int | None,
    height: float | None,
    sense: bool | None,
    resume: bool,
    new_run: bool,
) -> Checkpoint:
    if resume:
        state = Checkpoint.load(sn, simulate)
        if state.status == "PASS" or state.completed >= state.target:
            raise ValueError(f"{sn} already completed")
        if any(
            given is not None and given != saved
            for given, saved in [
                (cycles, state.target),
                (height, state.height),
                (sense, state.sense),
            ]
        ):
            raise ValueError(f"Resume parameters do not match {sn}")
        return state
    if not new_run and (directory(simulate) / f"{sn}.json").exists():
        old = Checkpoint.load(sn, simulate)
        if old.status != "PASS":
            raise ValueError(f"{sn} unfinished: use --sn {sn} --resume or --new-run")
    return Checkpoint(
        sn,
        cycles if cycles is not None else DEFAULT_NUM_CYCLES,
        height if height is not None else DEFAULT_LABWARE_HEIGHT,
        bool(sense),
        run_id,
    )


async def _main(
    cfg: TestConfig,
    cycles: int | None,
    labware_height: float | None,
    labware_sense: bool | None,
    serials: Optional[list[str]] = None,
    resume: bool = False,
    new_run: bool = False,
) -> bool:
    selected = [validate_serial(sn) for sn in serials or []]
    if not cfg.tests or (cycles is not None and cycles <= 0):
        raise ValueError("Select a test with a positive number of cycles")
    if (
        labware_height is not None
        and not MIN_LABWARE_HEIGHT <= labware_height <= MAX_LABWARE_HEIGHT
    ):
        raise ValueError("Invalid labware height")
    if len(set(selected)) != len(selected) or (resume and (not selected or new_run)):
        raise ValueError("Use --resume with one or more distinct --sn values")
    test_name = Path(__file__).parent.name.replace("_", "-")
    run_id = f"{create_run_id()}-{uuid4().hex[:8]}"

    def plan(sn: str) -> Checkpoint:
        return _plan(
            sn,
            cfg.simulate,
            run_id,
            cycles,
            labware_height,
            labware_sense,
            resume,
            new_run,
        )

    # Fail early before stopping the server. Read again after acquiring device locks.
    for sn in selected:
        plan(sn)
    ui.print_title(test_name.upper())
    ports = (
        [""]
        if cfg.simulate
        else sorted(
            {
                i.device
                for i in comports()
                if i.vid == STACKER_VID and i.pid == STACKER_PID
            }
        )
    )
    if not ports:
        raise RuntimeError("could not find connected FLEX Stacker")
    operator = "simulating" if cfg.simulate else input("enter OPERATOR name: ")
    if not cfg.simulate:
        print("Stopping the robot server")
        subprocess.run(["systemctl", "stop", "opentrons-robot-server"], check=True)
    setup = AsyncExitStack()
    try:
        devices = await _open_selected(setup, ports, selected, cfg.simulate)
        jobs = {}
        for sn, (stacker, resources) in devices.items():
            state = plan(sn)
            if resume and not cfg.simulate:
                await asyncio.wait_for(
                    check_resume_position(stacker, state, homed=False), SETUP_TIMEOUT
                )
            report = build_report(test_name, run_id)
            report.set_operator(operator)
            report.set_tag(sn)
            print(f"{sn} ({stacker.port}): {report.file_path}", flush=True)
            jobs[sn] = (stacker, report, cfg, state, resources)
        results = await asyncio.gather(
            *(_run_device(*args) for args in jobs.values()), return_exceptions=True
        )
    finally:
        await setup.aclose()
    for sn, result in zip(jobs, results):
        if isinstance(result, BaseException):
            ui.print_error(f"{sn}: {result!r}")
    success = all(result is True for result in results)
    ui.print_title("PASS" if success else "FAILED")
    return success


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument(
        "--sn",
        action="append",
        default=[],
        help="Exact serial, repeat for multiple devices",
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--resume",
        action="store_true",
        help="Continue each selected serial from its last complete cycle after restoring an empty shuttle",
    )
    modes.add_argument(
        "--new-run",
        action="store_true",
        help="Start a new batch even if previous progress is incomplete",
    )
    modes.add_argument(
        "--status",
        action="store_true",
        help="Read saved progress only, without device access",
    )
    parser.add_argument(
        "--cycles",
        type=int,
        help="Total cycles per device (default 500, inherited on resume)",
    )
    parser.add_argument(
        "--labware-height",
        type=float,
        help="Effective stacked height, mm (default 102, inherited on resume)",
    )
    parser.add_argument(
        "--labware-sense",
        action="store_true",
        default=None,
        help="Enable labware sensing",
    )
    # add each test-section as a skippable argument (eg: --skip-connectivity)
    for s in TestSection:
        parser.add_argument(f"--skip-{s.value.lower()}", action="store_true")
        parser.add_argument(f"--only-{s.value.lower()}", action="store_true")
    args = parser.parse_args()
    if args.status:
        show_progress(args.sn, args.simulate)
        raise SystemExit(0)
    if args.resume and not args.sn:
        parser.error("--resume requires --sn")
    _t_sections = {s: f for s, f in TESTS if getattr(args, f"only_{s.value.lower()}")}
    if _t_sections:
        assert (
            len(list(_t_sections.keys())) < 2
        ), 'use "--only" for just one test, not multiple tests'
    else:
        _t_sections = {
            s: f for s, f in TESTS if not getattr(args, f"skip_{s.value.lower()}")
        }
    _config = TestConfig(simulate=args.simulate, tests=_t_sections)
    if (args.cycles is not None and args.cycles <= 0) or not _t_sections:
        parser.error("Select a test with a positive number of cycles")
    if not asyncio.run(
        _main(
            _config,
            args.cycles,
            args.labware_height,
            args.labware_sense,
            args.sn,
            args.resume,
            args.new_run,
        )
    ):
        raise SystemExit(1)
