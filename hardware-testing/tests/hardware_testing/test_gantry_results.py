"""Run publication and script lifecycle tests without importing hardware drivers."""

from __future__ import annotations

import asyncio
import csv
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import time
import types
from collections import namedtuple
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

BASE = Path(__file__).parents[2] / "hardware_testing"
SPEC = importlib.util.spec_from_file_location(
    "gantry_result_under_test", BASE / "data" / "gantry_result.py"
)
result = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(result)


def csv_file(run):
    path = (
        run.root
        / run.run_id
        / f"gantry-z-lifetime-test_{run.run_id}_low_throughput_robot-RL1_progress-1_4.csv"
    )
    run.set_file(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n" * 9 + "Cycle\n1\n2\n")
    return path


def test_success_requires_all_cycles_and_hashes_closed_file(tmp_path):
    with result.GantryRun(tmp_path, "RL1", "low_throughput", 2, "1_4") as run:
        path = csv_file(run)
        run.cycle_written(1)
        with pytest.raises(ValueError, match="unfinished"):
            run.finish()
        run.cycle_written(2)
        run.finish()
    record = json.loads(run.path.read_text())
    assert record["state"] == "success" and record["exit_code"] == 0
    assert record["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert record["size"] == path.stat().st_size


def test_error_cancel_and_exclusive_lock_never_publish_success(tmp_path):
    with pytest.raises(RuntimeError, match="failed"):
        with result.GantryRun(tmp_path, "RL1", "low_throughput", 2, "1_4") as run:
            with pytest.raises(BlockingIOError):
                with result.GantryRun(tmp_path, "RL1", "high_throughput_1000", 2, "1_4"):
                    pass
            raise RuntimeError("failed")
    assert json.loads(run.path.read_text())["state"] == "failed"
    with pytest.raises(asyncio.CancelledError):
        with result.GantryRun(tmp_path, "RL1", "low_throughput", 2, "1_4") as cancelled:
            raise asyncio.CancelledError()
    assert json.loads(cancelled.path.read_text())["state"] == "cancelled"
    assert json.loads(cancelled.path.read_text())["sha256"] is None


@pytest.mark.parametrize("progress", ["0_4", "2_4", "x", "1_0"])
def test_only_report_stages_are_accepted(progress, tmp_path):
    with pytest.raises(ValueError):
        result.GantryRun(tmp_path, "RL1", "low_throughput", 1, progress)


@pytest.mark.parametrize("cycles", [0, -1, True, 1000001])
def test_invalid_cycles_rejected_before_creating_records(cycles, tmp_path):
    with pytest.raises(ValueError):
        result.GantryRun(tmp_path, "RL1", "low_throughput", cycles, "1_4")
    assert not list(tmp_path.iterdir())


def test_quoted_machine_name_and_expected_identity(tmp_path):
    info = tmp_path / "machine-info"
    info.write_text('DEPLOYMENT=development\nPRETTY_HOSTNAME="RL1"\n')
    assert result.robot_name(str(info)) == "RL1"
    with pytest.raises(ValueError, match="mismatch"):
        result.GantryRun(tmp_path, "RL1", "low_throughput", 2, "1_4", expected_name="RL2")
    assert result.progress_label("1") == "1_1"


def load_script(monkeypatch, tmp_path, high):
    class Axis(Enum):
        X = 0
        Y = 1
        Z = 2
        Z_L = 2
        Z_R = 3

        @staticmethod
        def to_kind(axis):
            return axis.name

    class Mount(Enum):
        LEFT = 1
        RIGHT = 2
        GRIPPER = 3

    class Load(Enum):
        LOW_THROUGHPUT = "low_throughput"
        HIGH_THROUGHPUT_1000 = "high_throughput_1000"

    Point = namedtuple("Point", "x y z", defaults=[0, 0, 0])
    api = SimpleNamespace(
        cache_instruments=AsyncMock(),
        home=AsyncMock(),
        clean_up=AsyncMock(),
        gantry_load=Load.HIGH_THROUGHPUT_1000 if high else Load.LOW_THROUGHPUT,
        config=SimpleNamespace(
            motion_settings=SimpleNamespace(
                default_max_speed={},
                acceleration={},
                max_speed_discontinuity={},
                direction_change_speed_discontinuity={},
            ),
            current_settings=SimpleNamespace(hold_current={}, run_current={}),
        ),
        _pipette_handler=SimpleNamespace(
            get_pipette=lambda _: SimpleNamespace(
                config=SimpleNamespace(end_tip_action_retract_distance_mm=1)
            )
        ),
        update_nozzle_configuration_for_mount=AsyncMock(),
    )
    api.get_attached_instrument = lambda mount: {
        "name": None if mount == Mount.GRIPPER or (high and mount == Mount.RIGHT) else "pipette"
    }
    helpers = SimpleNamespace(
        build_async_ot3_hardware_api=AsyncMock(return_value=api),
        get_gantry_per_axis_setting_ot3=lambda *_: 1,
        update_pick_up_current=lambda *_: None,
    )

    def append(**kw):
        path = tmp_path / kw["test_name"] / kw["run_id"] / kw["file_name"]
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as file:
            file.write(kw["data"])
        return path

    data = SimpleNamespace(
        get_testing_data_directory=lambda: tmp_path,
        append_data_to_file=append,
        create_file_name=lambda **kw: f"{kw['test_name']}_{kw['run_id']}_{kw['tag']}.csv",
    )
    for name, module in {
        "hardware_testing": SimpleNamespace(data=data),
        "hardware_testing.data": data,
        "hardware_testing.data.gantry_result": result,
        "hardware_testing.opentrons_api": SimpleNamespace(helpers_ot3=helpers),
        "opentrons.config.types": SimpleNamespace(GantryLoad=Load),
        "opentrons.hardware_control.types": SimpleNamespace(
            OT3Mount=Mount, Axis=Axis, CriticalPoint=SimpleNamespace()
        ),
        "opentrons.types": SimpleNamespace(Point=Point),
        "opentrons_shared_data.errors.exceptions": SimpleNamespace(
            StallOrCollisionDetectedError=type("StallError", (Exception,), {})
        ),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    file = BASE / "scripts" / f"gantry_z_{'high' if high else 'low'}_throughput.py"
    spec = importlib.util.spec_from_file_location("gantry_script_test", file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.get_robot_name = lambda: "RL1"
    position = {Axis.X: 0, Axis.Y: 0, Axis.Z_L: 0}
    module._bowtie_move = AsyncMock(return_value=(0, 0, 0, 0, 0, position, position))
    return module, api, helpers, Mount, Load


@pytest.mark.parametrize("high", [False, True])
def test_actual_scripts_publish_after_final_home_and_cleanup(monkeypatch, tmp_path, high):
    module, api, helpers, Mount, _ = load_script(monkeypatch, tmp_path, high)
    asyncio.run(module._main(False, 2, Mount.LEFT, "1_4"))
    record = json.loads(
        next((tmp_path / "gantry-z-lifetime-test" / "results").glob("*.json")).read_text()
    )
    assert record["state"] == "success" and record["completed_cycles"] == 2
    assert api.home.await_count == 2 and api.clean_up.await_count == 1
    with open(record["path"]) as file:
        rows = list(csv.reader(file))
    assert len(rows) == 12 and len(rows[9]) == (14 if high else 13)


@pytest.mark.parametrize("high", [False, True])
@pytest.mark.parametrize("failure", ["cycle", "final_home", "cleanup", "cancel"])
def test_actual_scripts_never_complete_after_failure(monkeypatch, tmp_path, high, failure):
    module, api, helpers, Mount, _ = load_script(monkeypatch, tmp_path, high)
    if failure == "cycle":
        module._bowtie_move.side_effect = RuntimeError("motion failure")
    if failure == "final_home":
        api.home.side_effect = [None, RuntimeError("final home failure")]
    if failure == "cleanup":
        api.clean_up.side_effect = RuntimeError("cleanup failure")
    if failure == "cancel":
        module._bowtie_move.side_effect = asyncio.CancelledError()
    with pytest.raises((RuntimeError, asyncio.CancelledError)):
        asyncio.run(module._main(False, 2, Mount.LEFT, "1_4"))
    record = json.loads(
        next((tmp_path / "gantry-z-lifetime-test" / "results").glob("*.json")).read_text()
    )
    assert record["state"] == ("cancelled" if failure == "cancel" else "failed")
    assert record["sha256"] is None and record["exit_code"] != 0
    assert api.clean_up.await_count == 1


def test_sigterm_writes_cancelled_record(tmp_path):
    code = f"""import importlib.util,asyncio
from pathlib import Path
spec=importlib.util.spec_from_file_location('r',{str(BASE/'data'/'gantry_result.py')!r});r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
async def main():
 with r.GantryRun(Path({str(tmp_path)!r}),'RL1','low_throughput',2,'1_4'):
  await asyncio.sleep(60)
r.run_cli(main())
"""
    process = subprocess.Popen(
        [sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        deadline = time.monotonic() + 4
        while not list((tmp_path / "results").glob("*.json")) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert process.poll() is None
        process.terminate()
        process.communicate(timeout=4)
        record = json.loads(next((tmp_path / "results").glob("*.json")).read_text())
        assert process.returncode == 143 and record["state"] == "cancelled"
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=4)


def test_platform_managed_run_reuses_parent_lock_and_has_one_upload_owner(tmp_path, monkeypatch):
    import fcntl

    lock = (tmp_path / ".gantry-run.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        monkeypatch.setenv("OT3_PMI_PARENT_LOCK_FD", str(lock.fileno()))
        monkeypatch.setenv("OT3_PMI_MANAGED", "1")
        with result.GantryRun(tmp_path, "RL1", "low_throughput", 2, "1_4") as run:
            csv_file(run)
            run.cycle_written(1)
            run.cycle_written(2)
            run.finish()
        assert json.loads(run.path.read_text())["auto_upload"] is False
    finally:
        lock.close()
