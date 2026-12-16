"""Verify protocol guards and subprocess handling without a physical CAN bus."""

import asyncio
from itertools import count
import json
from pathlib import Path
import struct
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from typing import Optional, cast
from unittest.mock import Mock

import pytest
from opentrons.protocol_api import ProtocolContext
from opentrons.hardware_control.peripherals.barcode_scanner import BarcodeScanner
from opentrons.util.pyro.pyro_client_async_adapter import _ACPO

from hardware_testing.production_qc_protocols import provision_pipette_ot3 as protocol


SERIAL = "P1KSV3120211129A08"
TARGET = struct.pack(">HH16s", 0, 31, b"20211129A08").hex()
NEW_SERIAL = "P1KSV3120220101B09"
NEW_TARGET = struct.pack(">HH16s", 0, 31, b"20220101B09").hex()
REPORTED_SERIAL = "P2HHV3120250401A03"
REPORTED_TARGET = struct.pack(">HH16s", 6, 31, b"20250401A03").hex()
UNKNOWN_IDENTITY = struct.pack(">HH16s", 65535, 65535, b"unknown").hex()
BLANK = "ff" * 20


def identity(raw_hex: str) -> dict:
    """Build real-layout identity reports for worker contract tests."""
    name, model, data = struct.unpack(">HH16s", bytes.fromhex(raw_hex))
    blank = raw_hex in ("00" * 20, "ff" * 20)
    return {
        "name": name,
        "model": model,
        "data_hex": data.hex(),
        "raw_hex": raw_hex,
        "blank": blank,
        "serial": None if blank else NEW_SERIAL if raw_hex == NEW_TARGET else SERIAL,
    }


def result(action: str = "inspect", before: str = BLANK, serial: str = SERIAL) -> dict:
    """Supply the single-run worker's documented result envelope."""
    after = (
        BLANK
        if action == "clear"
        else {
            SERIAL: TARGET,
            NEW_SERIAL: NEW_TARGET,
            REPORTED_SERIAL: REPORTED_TARGET,
        }.get(serial, TARGET)
    )
    changed = action in ("write", "clear") and before != after
    return {
        "schema_version": 1,
        "action": action,
        "which": "left",
        "requested_serial": serial,
        "success": True,
        "status": "ready" if action == "inspect" else "success",
        "before": identity(before),
        "after": identity(after) if action in ("write", "clear") else None,
        "firmware": {},
        "write_attempted": changed,
        "changed": changed,
        "error": None,
    }


@pytest.fixture
def context() -> SimpleNamespace:
    """Provide only public protocol operations, with no hardware API."""
    return SimpleNamespace(
        is_simulating=lambda: False,
        comment=Mock(),
        pause=Mock(),
        delay=Mock(),
    )


@pytest.mark.parametrize(
    "serial",
    [
        "",
        "P1KSV31",
        "P1KSV31A_B",
        "P1KSV３１ABC",
        "PXXXV31ABC",
        "P1KSV31" + "A" * 13,
        "P1KSV31ABC\nOTHER",
    ],
)
def test_invalid_scanned_target_is_not_partially_parsed(serial: str) -> None:
    """Reject ambiguous or malformed barcode identities."""
    with pytest.raises(ValueError):
        protocol._target_hex(serial)


def test_serial_has_exact_expected_wire_encoding() -> None:
    """The barcode maps to the same full identity that the worker will write."""
    assert protocol._target_hex(SERIAL) == TARGET


@pytest.fixture
def installed_drivers_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Expose a temporary installed package to the real finder without executing scripts."""
    drivers = tmp_path / "hardware_testing" / "drivers"
    drivers.mkdir(parents=True)
    for name, path in (
        ("hardware_testing", drivers.parent),
        ("hardware_testing.drivers", drivers),
    ):
        package = ModuleType(name)
        setattr(package, "__path__", [str(path)])
        monkeypatch.setitem(sys.modules, name, package)
    for name in (
        "hardware_testing.drivers.pressure_fixture",
        "hardware_testing.drivers.provision_pipette_protocol",
    ):
        monkeypatch.delitem(sys.modules, name, raising=False)
    (drivers / "pressure_fixture.py").write_text(
        "raise AssertionError('Pressure fixture must not be imported')\n"
    )
    return drivers


def test_worker_resolves_in_drivers_package_without_importing_it(
    installed_drivers_directory: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Locate the deployed driver without executing the worker or pressure fixture."""
    worker = installed_drivers_directory / "provision_pipette_protocol.py"
    worker.write_text("raise AssertionError('Worker must not be imported')\n")
    finder = Mock(wraps=protocol.importlib.util.find_spec)
    monkeypatch.setattr(protocol.importlib.util, "find_spec", finder)
    assert protocol._worker_command() == [
        sys.executable,
        "-m",
        "hardware_testing.drivers.provision_pipette_protocol",
    ]
    finder.assert_called_once_with(
        "hardware_testing.drivers.provision_pipette_protocol"
    )
    assert "hardware_testing.drivers.pressure_fixture" not in sys.modules
    assert "hardware_testing.drivers.provision_pipette_protocol" not in sys.modules


def test_missing_driver_worker_explains_package_deployment(
    installed_drivers_directory: Path,
) -> None:
    """A sibling driver cannot substitute for a worker missing from the installed package."""
    with pytest.raises(RuntimeError) as caught:
        protocol._worker_command()
    message = str(caught.value)
    assert "hardware_testing.drivers.provision_pipette_protocol" in message
    assert "make -C hardware-testing setup push-ot3 host=" in message
    assert "重新上传" in message
    assert "hardware_testing.drivers.pressure_fixture" not in sys.modules


@pytest.mark.parametrize(
    "lookup_failure", [ImportError("no package"), ValueError("no spec")]
)
def test_worker_module_lookup_errors_fail_with_deployment_guidance(
    lookup_failure: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken Python installation produces a clear failure instead of a fallback command."""
    finder = Mock(side_effect=lookup_failure)
    monkeypatch.setattr(protocol.importlib.util, "find_spec", finder)
    with pytest.raises(RuntimeError) as caught:
        protocol._worker_command()
    assert "hardware_testing.drivers.provision_pipette_protocol" in str(caught.value)
    assert "Python" in str(caught.value)
    finder.assert_called_once_with(
        "hardware_testing.drivers.provision_pipette_protocol"
    )


@pytest.mark.parametrize(
    "spec", [None, SimpleNamespace(origin=None), SimpleNamespace(origin="built-in")]
)
def test_worker_module_must_have_a_source_file_origin(
    spec: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing or non-filesystem module origins cannot be selected as a deployed worker."""
    monkeypatch.setattr(protocol.importlib.util, "find_spec", Mock(return_value=spec))
    with pytest.raises(RuntimeError, match="provision_pipette|烧录驱动"):
        protocol._worker_command()


def test_stale_worker_module_source_does_not_select_another_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cached module spec is insufficient when its actual worker source is missing."""
    missing_worker = tmp_path / "provision_pipette_protocol.py"
    (tmp_path / "pressure_fixture.py").write_text("raise AssertionError\n")
    monkeypatch.setattr(
        protocol.importlib.util,
        "find_spec",
        Mock(return_value=SimpleNamespace(origin=str(missing_worker))),
    )
    with pytest.raises(RuntimeError) as caught:
        protocol._worker_command()
    assert "provision_pipette_protocol" in str(caught.value)


@pytest.mark.parametrize(
    "devices", [[], [SimpleNamespace()], [SimpleNamespace(scan_barcode="not callable")]]
)
def test_scanner_reader_rejects_absent_or_non_scanner_peripherals(
    devices: list, context: SimpleNamespace
) -> None:
    """An arbitrary connected peripheral cannot stand in for the barcode scanner."""
    context._core = SimpleNamespace(
        get_hardware=lambda: SimpleNamespace(attached_peripherals=devices)
    )
    with pytest.raises(RuntimeError, match="未检测到扫码枪"):
        protocol._scanner_reader(cast(ProtocolContext, context))


def test_scanner_reader_rejects_multiple_scanners(context: SimpleNamespace) -> None:
    """Do not choose an arbitrary scanner when multiple inputs are available."""
    devices = [Mock(spec=BarcodeScanner), Mock(spec=BarcodeScanner)]
    context._core = SimpleNamespace(
        get_hardware=lambda: SimpleNamespace(attached_peripherals=devices)
    )
    with pytest.raises(RuntimeError, match="多支扫码枪"):
        protocol._scanner_reader(cast(ProtocolContext, context))


def test_scanner_reader_rejects_unknown_interface(context: SimpleNamespace) -> None:
    """A same-named method alone does not authorize an unsafe event-loop bridge."""
    device = SimpleNamespace(scan_barcode=Mock())
    context._core = SimpleNamespace(
        get_hardware=lambda: SimpleNamespace(attached_peripherals=[device])
    )
    with pytest.raises(RuntimeError, match="硬件接口不受支持"):
        protocol._scanner_reader(cast(ProtocolContext, context))
    device.scan_barcode.assert_not_called()


def test_local_scanner_uses_existing_synchronous_adapter(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Local scanner I/O stays on its existing hardware loop."""
    device = Mock(spec=BarcodeScanner)
    read = Mock(return_value=SERIAL)
    adapter = Mock(return_value=SimpleNamespace(scan_barcode=read))
    context._core = SimpleNamespace(
        get_hardware=lambda: SimpleNamespace(attached_peripherals=[device])
    )
    monkeypatch.setattr("opentrons.hardware_control.SynchronousAdapter", adapter)
    reader = protocol._scanner_reader(cast(ProtocolContext, context))
    assert reader() == SERIAL
    adapter.assert_called_once_with(device)
    read.assert_called_once_with()
    device.scan_barcode.assert_not_called()


def test_remote_scanner_coroutine_uses_an_independent_event_loop(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Remote proxy reads run without assuming access to the hardware process loop."""
    loops = []

    class RemoteScanner(_ACPO):
        async def scan_barcode(self) -> Optional[str]:
            """Simulate a remote read, with no hardware or network access."""
            loops.append(asyncio.get_running_loop())
            return SERIAL

    device = RemoteScanner()
    context._core = SimpleNamespace(
        get_hardware=lambda: SimpleNamespace(attached_peripherals=[device])
    )
    adapter = Mock(
        side_effect=AssertionError("Remote proxy must not use local adapter")
    )
    monkeypatch.setattr("opentrons.hardware_control.SynchronousAdapter", adapter)
    reader = protocol._scanner_reader(cast(ProtocolContext, context))
    assert reader() == SERIAL
    assert reader() == SERIAL
    assert len(loops) == 2 and loops[0] is not loops[1]
    assert all(loop.is_closed() for loop in loops)
    adapter.assert_not_called()


def test_scanner_retries_invalid_input_and_trims_only_transport_whitespace(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No-data polls and bad barcodes cannot replace the first valid scanned serial."""
    read = Mock(
        side_effect=[None, "", "not-a-pipette", "P1KSV31A_B", f" \t{SERIAL}\r\n"]
    )
    reader_factory = Mock(return_value=read)
    monkeypatch.setattr(protocol, "_scanner_reader", reader_factory)
    monkeypatch.setattr(protocol, "monotonic", Mock(return_value=0.0))
    serial = protocol._scan_serial(cast(ProtocolContext, context))
    assert serial == SERIAL
    reader_factory.assert_called_once_with(context)
    assert read.call_count == 5
    assert context.delay.call_count >= 4


@pytest.mark.parametrize("role", ["原条码", "新条码"])
def test_scanner_displays_its_role_immediately_before_every_blocking_read(
    role: str, context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty and invalid scans retain the correct App prompt while waiting for input."""
    prompt = f"请扫描左侧移液器的{role}。"
    engine = Mock()
    engine.attach_mock(context.delay, "delay")
    engine.attach_mock(context.comment, "comment")
    pending = iter([None, "", "invalid", SERIAL])
    shown = []

    def read() -> Optional[str]:
        latest = engine.mock_calls[-1]
        assert latest[0] == "comment"
        shown.append(latest.args[0])
        assert prompt in latest.args[0]
        assert "等待扫码" in latest.args[0]
        assert "自动继续" in latest.args[0]
        checkpoint = engine.mock_calls[-2]
        assert checkpoint[0] == "delay"
        assert checkpoint.kwargs == {"seconds": 0.1, "msg": latest.args[0]}
        return next(pending)

    monkeypatch.setattr(protocol, "_scanner_reader", Mock(return_value=read))
    monkeypatch.setattr(protocol, "monotonic", Mock(return_value=0.0))
    assert (
        protocol._scan_serial(cast(ProtocolContext, context), prompt=prompt) == SERIAL
    )
    assert len(shown) == 4 and len(set(shown)) == 1
    messages = [call.args[0] for call in context.comment.call_args_list]
    assert sum("尚未读到条码" in message and prompt in message for message in messages) == 2
    assert any("不是有效" in message and prompt in message for message in messages)
    assert all(
        call.kwargs["msg"] == "正在核对扫码内容。" for call in context.delay.call_args_list[1::2]
    )
    context.pause.assert_not_called()


@pytest.mark.parametrize(
    "invalid",
    [
        "\ufeff" + SERIAL,
        SERIAL + "\v",
        SERIAL + "\x00",
        "P1KSV31ABC\nOTHER",
        "P1KSV３１ABC",
        "PXXXV31ABC",
        "P1KSV31" + "A" * 13,
    ],
)
def test_scanner_does_not_silently_clean_non_transport_characters(
    invalid: str,
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only space, tab and CR/LF framing may be trimmed from a scanned barcode."""
    read = Mock(side_effect=[invalid, SERIAL])
    monkeypatch.setattr(protocol, "_scanner_reader", Mock(return_value=read))
    monkeypatch.setattr(protocol, "monotonic", Mock(return_value=0.0))
    assert protocol._scan_serial(cast(ProtocolContext, context)) == SERIAL
    assert read.call_count == 2


def test_scanner_has_one_overall_ten_minute_timeout(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Invalid scans do not reset the overall deadline indefinitely."""
    read = Mock(return_value="invalid")
    monkeypatch.setattr(protocol, "_scanner_reader", Mock(return_value=read))
    monkeypatch.setattr(
        protocol, "monotonic", Mock(side_effect=[0.0, 599.0, 599.0, 599.0, 601.0])
    )
    assert protocol.SCAN_TIMEOUT_SECONDS == 600.0
    with pytest.raises(TimeoutError):
        protocol._scan_serial(cast(ProtocolContext, context))
    assert read.call_count == 1


def test_scanner_polling_remains_cancellable(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Protocol delay propagates cancellation while waiting for the scanner."""
    read = Mock(return_value=None)
    monkeypatch.setattr(protocol, "_scanner_reader", Mock(return_value=read))
    monkeypatch.setattr(protocol, "monotonic", Mock(return_value=0.0))
    context.delay.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        protocol._scan_serial(cast(ProtocolContext, context))
    context.delay.assert_called_once()


def test_cancellation_after_read_does_not_accept_a_valid_barcode(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop during the scanner read is checked before accepting its result."""
    read = Mock(return_value=SERIAL)
    monkeypatch.setattr(protocol, "_scanner_reader", Mock(return_value=read))
    monkeypatch.setattr(protocol, "monotonic", Mock(return_value=0.0))
    context.delay.side_effect = [None, asyncio.CancelledError()]
    with pytest.raises(asyncio.CancelledError):
        protocol._scan_serial(cast(ProtocolContext, context))
    read.assert_called_once_with()
    assert context.delay.call_count == 2


@pytest.mark.parametrize("raw", [123, SERIAL.encode("ascii")])
def test_non_text_scanner_data_is_rejected(
    raw: object,
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Malformed scanner responses cannot be coerced into an identity."""
    monkeypatch.setattr(
        protocol, "_scanner_reader", Mock(return_value=Mock(return_value=raw))
    )
    monkeypatch.setattr(protocol, "monotonic", Mock(return_value=0.0))
    with pytest.raises(RuntimeError, match="非文本"):
        protocol._scan_serial(cast(ProtocolContext, context))


@pytest.mark.parametrize(
    "failure", [TimeoutError("scan timeout"), asyncio.CancelledError()]
)
def test_scan_failure_starts_neither_worker_nor_restart(
    failure: BaseException,
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A scan failure or cancellation cannot reach CAN or service control."""
    worker = Mock(side_effect=AssertionError("No worker may run without a valid scan"))
    scan = Mock(side_effect=failure)
    monkeypatch.setattr(protocol, "_scan_serial", scan)
    monkeypatch.setattr(protocol, "_invoke_worker", worker)
    monkeypatch.setattr(protocol, "_worker_command", Mock(return_value=["worker"]))
    with pytest.raises(type(failure)):
        protocol.run(cast(ProtocolContext, context))
    scan.assert_called_once()
    worker.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("schema_version", 2),
        ("schema_version", True),
        ("action", "write"),
        ("which", "right"),
        ("requested_serial", "P1KSV31OTHER"),
        ("success", False),
        ("success", 1),
        ("status", "success"),
        ("write_attempted", True),
        ("write_attempted", 0),
        ("changed", True),
        ("changed", None),
        ("error", "EEPROM error"),
    ],
)
def test_result_rejects_wrong_transaction_and_false_success(
    field: str, value: object
) -> None:
    """A successful exit alone cannot authorize a write."""
    payload = result()
    payload[field] = value
    with pytest.raises(RuntimeError):
        protocol._validate_result(json.dumps(payload), 0, "inspect", "left", SERIAL)


def test_result_rejects_nonzero_exit_even_with_success_json() -> None:
    """The exit status and JSON must agree."""
    with pytest.raises(RuntimeError):
        protocol._validate_result(json.dumps(result()), 1, "inspect", "left", SERIAL)


@pytest.mark.parametrize("action", ["inspect", "write"])
def test_legacy_overwrite_refusal_exposes_identity_and_explains_worker_upgrade(
    action: str,
) -> None:
    """An old worker's mismatch error remains a failure with actionable identity details."""
    scanned = "P2HHV3120250401A03"
    payload = result(action, before=TARGET, serial=scanned)
    payload.update(
        success=False,
        status="failure",
        error=(
            "Existing identity is nonblank and differs from the requested serial. "
            "Overwrite is not supported."
        ),
    )
    payload["before"]["serial"] = scanned
    with pytest.raises(RuntimeError) as caught:
        protocol._validate_result(json.dumps(payload), 1, action, "left", scanned)
    message = str(caught.value)
    assert SERIAL in message and scanned in message and TARGET in message
    assert "旧版" in message and "重新部署 hardware-testing" in message


def test_result_checks_readback_not_just_success_flag() -> None:
    """Reject a claimed write success with unchanged blank EEPROM bytes."""
    payload = result("write")
    payload["after"] = identity(BLANK)
    with pytest.raises(RuntimeError, match="读回"):
        protocol._validate_result(json.dumps(payload), 0, "write", "left", SERIAL)


def test_result_rejects_inconsistent_identity_fields() -> None:
    """Raw bytes and decoded identity must describe the same instrument."""
    payload = result()
    payload["before"]["model"] = 31
    with pytest.raises(RuntimeError, match="矛盾"):
        protocol._validate_result(json.dumps(payload), 0, "inspect", "left", SERIAL)


@pytest.mark.parametrize("before", [BLANK, TARGET, NEW_TARGET, UNKNOWN_IDENTITY])
@pytest.mark.parametrize("field", ["write_attempted", "changed"])
def test_write_rejects_inconsistent_state_flags(before: str, field: str) -> None:
    """Do not report a changed blank identity as an idempotent operation."""
    payload = result("write", before)
    payload[field] = not payload[field]
    with pytest.raises(RuntimeError, match="写入标记"):
        protocol._validate_result(json.dumps(payload), 0, "write", "left", SERIAL)


def test_write_accepts_already_matching_identity() -> None:
    """An idempotent write command must report no change or write attempt."""
    payload = result("write", TARGET)
    assert (
        protocol._validate_result(json.dumps(payload), 0, "write", "left", SERIAL)
        == payload
    )


@pytest.mark.parametrize("before", [NEW_TARGET, UNKNOWN_IDENTITY])
def test_write_result_accepts_overwrite_of_consistent_nonblank_identity(
    before: str,
) -> None:
    """A successful direct overwrite remains bound to complete before and after identities."""
    payload = result("write", before)
    assert (
        protocol._validate_result(json.dumps(payload), 0, "write", "left", SERIAL)
        == payload
    )


@pytest.mark.parametrize("before", [NEW_TARGET, UNKNOWN_IDENTITY])
def test_overwrite_result_cannot_claim_success_with_unchanged_identity(
    before: str,
) -> None:
    """Permission to overwrite never relaxes the exact target readback requirement."""
    payload = result("write", before)
    payload["after"] = identity(before)
    with pytest.raises(RuntimeError, match="读回"):
        protocol._validate_result(json.dumps(payload), 0, "write", "left", SERIAL)


@pytest.mark.parametrize(
    "raw_hex", [NEW_TARGET, struct.pack(">HH16s", 65535, 65535, b"unknown").hex()]
)
def test_inspect_accepts_a_complete_consistent_identity_different_from_the_scan(
    raw_hex: str,
) -> None:
    """Read-only inspection must expose the actual bytes even when they are unexpected."""
    payload = result(before=raw_hex)
    assert (
        protocol._validate_result(json.dumps(payload), 0, "inspect", "left", SERIAL)
        == payload
    )


@pytest.mark.parametrize("raw_hex,serial", [(TARGET, SERIAL), (NEW_TARGET, NEW_SERIAL)])
def test_identity_label_decodes_the_actual_raw_identity(
    raw_hex: str, serial: str
) -> None:
    """Displayed identity is derived from the wire bytes rather than a worker serial field."""
    assert protocol._identity_label(raw_hex) == serial


@pytest.mark.parametrize("raw_hex", [BLANK, "00" * 20])
def test_only_fully_erased_or_zeroed_identity_is_labeled_blank(raw_hex: str) -> None:
    """Both recognized blank layouts are explicitly identified as blank."""
    label = protocol._identity_label(raw_hex)
    assert "空白" in label
    assert "非空白" not in label


@pytest.mark.parametrize(
    "raw_hex",
    [
        struct.pack(">HH16s", 65535, 65535, b"unknown").hex(),
        struct.pack(">HH16s", 0, 31, b"\xff").hex(),
        "00" * 19 + "01",
    ],
)
def test_unparseable_nonblank_identity_is_not_labeled_blank(raw_hex: str) -> None:
    """Missing valid serial text does not imply an EEPROM is empty or safe to overwrite."""
    assert "非空白身份" in protocol._identity_label(raw_hex)


@pytest.mark.parametrize("blank_flag", [False, 1, None])
def test_result_rejects_inconsistent_blank_flag(blank_flag: object) -> None:
    """Blank status must be a boolean matching the actual identity bytes."""
    payload = result()
    payload["before"]["blank"] = blank_flag
    with pytest.raises(RuntimeError, match="矛盾"):
        protocol._validate_result(json.dumps(payload), 0, "inspect", "left", SERIAL)


def test_simulation_has_no_parameters_or_io(context: SimpleNamespace) -> None:
    assert not hasattr(protocol, "add_parameters")
    context.is_simulating = lambda: True
    protocol.run(cast(ProtocolContext, context))


@pytest.mark.parametrize(
    "before", [BLANK, "00" * 20, NEW_TARGET, TARGET, UNKNOWN_IDENTITY]
)
def test_automatic_provisioning(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    command = ["worker"]
    monkeypatch.setattr(protocol, "_worker_command", lambda: command)
    monkeypatch.setattr(protocol, "_scan_serial", Mock(return_value=SERIAL))
    worker = Mock(side_effect=[result(before=before), result("write", before)])
    monkeypatch.setattr(protocol, "_invoke_worker", worker)
    recognized = Mock()
    monkeypatch.setattr(protocol, "_wait_for_written_identity", recognized)

    if before == UNKNOWN_IDENTITY:
        with pytest.raises(RuntimeError, match="损坏"):
            protocol.run(cast(ProtocolContext, context))
    else:
        protocol.run(cast(ProtocolContext, context))
    assert worker.call_args_list[0].args == (
        context,
        command,
        "inspect",
        "left",
        SERIAL,
    )
    context.pause.assert_not_called()
    if before in (TARGET, UNKNOWN_IDENTITY):
        assert worker.call_count == 1
        context.comment.assert_not_called()
        recognized.assert_not_called()
    else:
        assert worker.call_count == 2
        worker.assert_called_with(
            context,
            command,
            "write",
            "left",
            SERIAL,
            expected_before=before,
            refresh_tools_after_write=True,
        )
        recognized.assert_called_once_with(context, SERIAL)


def test_real_child_contract_keeps_results_in_memory(
    context: SimpleNamespace, tmp_path: Path
) -> None:
    """Exercise real child launch/JSON capture with a harmless fixture program."""
    child = tmp_path / "child.py"
    child.write_text(f"print({json.dumps(result())!r})\n")
    response = protocol._invoke_worker(
        cast(ProtocolContext, context),
        [sys.executable, str(child)],
        "inspect",
        "left",
        SERIAL,
    )
    assert response["before"]["raw_hex"] == BLANK
    assert list(tmp_path.iterdir()) == [child]


@pytest.mark.parametrize("action", ["write"])
def test_worker_output_uses_pipes_without_a_log_file(
    action: str, context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Worker stdout and stderr are captured rather than redirected to persistent files."""
    process = Mock()
    before, after = (BLANK, TARGET) if action == "write" else (TARGET, BLANK)
    process.communicate.return_value = (
        json.dumps(result(action, before)),
        "worker diagnostic",
    )
    process.returncode = 0
    process.poll.return_value = 0
    spawn = Mock(return_value=process)
    monkeypatch.setattr(protocol.subprocess, "Popen", spawn)
    response = protocol._invoke_worker(
        cast(ProtocolContext, context), ["worker"], action, "left", SERIAL, before
    )
    assert response["after"]["raw_hex"] == after
    argv = spawn.call_args.args[0]
    assert argv[argv.index("--action") + 1] == action
    assert argv[argv.index("--serial") + 1] == SERIAL
    assert argv[argv.index("--expected-before-hex") + 1] == before
    assert "--log-file" not in argv
    assert "--allow-clear-without-original" not in argv
    assert spawn.call_args.kwargs == {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
    }


@pytest.mark.parametrize("action", ["inspect", "write"])
def test_worker_rejects_right_mount_before_starting_a_process(
    action: str,
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An internal caller cannot override the protocol's fixed left target."""
    spawn = Mock(side_effect=AssertionError("The right mount must never reach CAN"))
    monkeypatch.setattr(protocol.subprocess, "Popen", spawn)
    with pytest.raises(ValueError, match="左侧"):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            ["worker"],
            action,
            "right",
            SERIAL,
            BLANK if action in ("write", "clear") else None,
        )
    spawn.assert_not_called()


def test_bad_child_output_cannot_be_success(
    context: SimpleNamespace, tmp_path: Path
) -> None:
    """Noisy output or a bare success message fails closed."""
    child = tmp_path / "child.py"
    child.write_text("print('SUCCESS')\n")
    with pytest.raises(RuntimeError, match="JSON"):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            [sys.executable, str(child)],
            "inspect",
            "left",
            SERIAL,
        )


def test_worker_is_terminated_on_cancel(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancellation during polling still terminates and reaps the worker."""
    process = Mock()
    process.poll.return_value = None
    process.communicate.side_effect = [
        subprocess.TimeoutExpired("worker", 0.2),
        ("", ""),
    ]
    monkeypatch.setattr(protocol.subprocess, "Popen", Mock(return_value=process))
    context.delay.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            ["worker"],
            "write",
            "left",
            SERIAL,
            BLANK,
        )
    process.terminate.assert_called_once()


def test_worker_deadline_is_enforced(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker stuck before returning a result cannot run indefinitely."""
    process = Mock()
    process.poll.return_value = None
    process.communicate.return_value = ("", "")
    monkeypatch.setattr(protocol.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(protocol, "monotonic", Mock(side_effect=[0.0, 31.0]))
    with pytest.raises(TimeoutError):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            ["worker"],
            "inspect",
            "left",
            SERIAL,
        )
    process.terminate.assert_called_once()


def test_cleanup_failure_preserves_original_cancellation(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep cancellation as the primary error if worker cleanup also fails."""
    process = Mock()
    process.communicate.side_effect = subprocess.TimeoutExpired("worker", 0.2)
    monkeypatch.setattr(protocol.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(
        protocol, "_stop_worker", Mock(side_effect=OSError("cannot reap worker"))
    )
    context.delay.side_effect = asyncio.CancelledError
    with pytest.raises(asyncio.CancelledError):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            ["worker"],
            "write",
            "left",
            SERIAL,
            BLANK,
        )


def test_cleanup_failure_cannot_report_success(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A clean worker response does not hide failure to clean up the process."""
    process = Mock()
    process.communicate.return_value = (json.dumps(result()), "")
    process.returncode = 0
    monkeypatch.setattr(protocol.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(
        protocol, "_stop_worker", Mock(side_effect=OSError("cannot reap worker"))
    )
    with pytest.raises(OSError, match="cannot reap"):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            ["worker"],
            "inspect",
            "left",
            SERIAL,
        )


@pytest.mark.parametrize("action", ["write"])
def test_writer_result_must_match_confirmed_before(
    action: str, context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject a worker response describing a different pre-write snapshot."""
    process = Mock()
    process.communicate.return_value = (json.dumps(result(action, TARGET)), "")
    process.returncode = 0
    process.poll.return_value = 0
    monkeypatch.setattr(protocol.subprocess, "Popen", Mock(return_value=process))
    with pytest.raises(RuntimeError, match="原身份"):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            ["worker"],
            action,
            "left",
            SERIAL,
            BLANK,
        )
