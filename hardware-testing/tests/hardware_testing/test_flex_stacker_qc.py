"""Exercise the Stacker QC command with simulated serial ports and real CSV files."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from hardware_testing.modules.flex_stacker.flex_stacker_qc import __main__ as qc, utils
from opentrons.drivers.flex_stacker.types import StackerAxis


@pytest.fixture
def devices(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Simulate one failing device between two passing devices."""
    serials = {"usb2": " ", "usb1": "DUPLICATE", "usb0": "DUPLICATE"}
    ports = [
        SimpleNamespace(vid=utils.STACKER_VID, pid=utils.STACKER_PID, device=p)
        for p in serials
    ]
    ports.extend([ports[0], SimpleNamespace(vid=0, pid=0, device="other")])
    monkeypatch.setattr(utils, "comports", lambda: ports)
    monkeypatch.setenv("TESTING_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(qc, "IS_ROBOT", False)
    monkeypatch.setattr(qc, "get_estop", AsyncMock(return_value=False))
    monkeypatch.setattr("builtins.input", Mock(return_value="operator"))
    build = qc.FlexStacker.build
    opened: dict[str, Any] = {}

    async def simulate(**kwargs: Any) -> qc.FlexStacker:
        assert all(not d._driver._connected for d in opened.values())
        port = kwargs["port"]
        assert port not in opened
        kwargs.update(simulating=True, sim_serial_number=serials[port])
        device = await build(**kwargs)
        monkeypatch.setattr(
            device._driver, "get_limit_switch", AsyncMock(return_value=port != "usb1")
        )
        opened[port] = device
        return device

    monkeypatch.setattr(qc.FlexStacker, "build", simulate)
    return opened


def test_batch(devices: dict[str, Any], tmp_path: Path) -> None:
    """One report per device, even with repeated or missing serials."""
    cfg, batch = qc._parse_args(["--all-stackers", "--current-only"])
    assert [s.value for s in cfg.tests] == [
        "L_AXIS_CURRENT_SPEED",
        "Z_AXIS_CURRENT_SPEED",
        "X_AXIS_CURRENT_SPEED",
    ]
    asyncio.run(qc._main(cfg, batch))
    assert list(devices) == ["usb0", "usb1", "usb2"]
    files = list(tmp_path.rglob("*.csv"))
    assert len(files) == 3
    assert len({p.parent for p in files}) == 1
    for index, (port, device) in enumerate(devices.items(), start=1):
        serial = "UNKNOWN" if port == "usb2" else "DUPLICATE"
        (path,) = [
            p for p in files if p.name.endswith(f"{serial}-{index:02d}-{port}.csv")
        ]
        csv = path.read_text()
        assert f",test_device_id,{serial}," in csv
        assert f",port,{port}\n" in csv
        status = "FAIL" if port == "usb1" else "PASS"
        assert f",status,{status}," in csv
        for s in cfg.tests:
            assert f",RESULT_{s.value},{status}\n" in csv
        counts = "0,5,0.0,FAIL" if port == "usb1" else "5,0,100.0,PASS"
        assert f",speed-50-current-1.5-success-failed-pass%,{counts}" in csv
        assert ",speed-50-current-1.5-extend-distance,None" in csv
        assert ",speed-50-current-1.5-retract-distance,None" not in csv
        assert not device._driver._connected
        for axis in (StackerAxis.X, StackerAxis.Z):
            assert device._driver._stallgard_threshold[axis].enabled


def test_interrupted_device(devices: dict[str, Any], tmp_path: Path) -> None:
    """Preserve completed results and stop the batch on a communication error."""
    cfg, batch = qc._parse_args(["--all-stackers"])
    cfg.tests[qc.TestSection.Z_AXIS_CURRENT_SPEED] = AsyncMock(
        side_effect=OSError("lost")
    )
    with pytest.raises(OSError, match="lost"):
        asyncio.run(qc._main(cfg, batch))
    assert list(devices) == ["usb0"]
    assert not devices["usb0"]._driver._connected
    (path,) = tmp_path.rglob("*.csv")
    csv = path.read_text()
    assert ",status,INTERRUPTED," in csv
    assert ",RESULT_L_AXIS_CURRENT_SPEED,PASS" in csv


def test_legacy_single_device(devices: dict[str, Any], tmp_path: Path) -> None:
    """Keep selecting the first enumerated device unless batch mode is requested."""
    skips = [
        f"--skip-{s.value.lower()}"
        for s in qc.TestSection
        if s not in qc.CURRENT_SECTIONS
    ]
    cfg, batch = qc._parse_args(skips)
    assert not batch
    assert cfg.tests == qc._parse_args(["--current-only"])[0].tests
    asyncio.run(qc._main(cfg, batch))
    assert list(devices) == ["usb2"]
    (path,) = tmp_path.rglob("*.csv")
    assert path.name.endswith("CSVReport-UNKNOWN.csv")


def test_estop(
    devices: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A persistent E-stop prevents testing this and subsequent devices."""
    monkeypatch.setattr(qc, "get_estop", AsyncMock(return_value=True))
    with pytest.raises(RuntimeError, match="ESTOP"):
        asyncio.run(qc._main(*qc._parse_args(["--all-stackers"])))
    assert list(devices) == ["usb0"]
    assert not devices["usb0"]._driver._connected
    (path,) = tmp_path.rglob("*.csv")
    assert ",status,INTERRUPTED," in path.read_text()
