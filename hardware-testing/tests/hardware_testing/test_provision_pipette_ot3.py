"""Verify protocol guards and subprocess handling without a physical CAN bus."""

import asyncio
import json
from pathlib import Path
import struct
import subprocess
import sys
from types import ModuleType, SimpleNamespace
from typing import Optional, cast
from unittest.mock import ANY, Mock

import pytest
from opentrons.protocol_api import ProtocolContext
from opentrons.types import Mount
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
def context(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Provide only public protocol operations, with no hardware API."""
    monkeypatch.setattr(protocol, "_update_status", Mock(return_value=None))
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
    """Simulation needs no scanner or attached device."""
    assert not hasattr(protocol, "add_parameters")
    context.is_simulating = lambda: True
    protocol.run(cast(ProtocolContext, context))


@pytest.mark.parametrize(
    "before", [BLANK, "00" * 20, NEW_TARGET, TARGET, UNKNOWN_IDENTITY]
)
def test_automatic_provisioning(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    """Preserve the blank, valid, matching and unrecognized identity policies."""
    command = ["worker"]
    monkeypatch.setattr(protocol, "_worker_command", lambda: command)
    monkeypatch.setattr(protocol, "_scan_serial", Mock(return_value=SERIAL))
    worker = Mock(side_effect=[result(before=before), result("write", before)])
    monkeypatch.setattr(protocol, "_invoke_worker", worker)
    recognized = Mock()
    monkeypatch.setattr(protocol, "_wait_for_left_identity", recognized)

    if before == UNKNOWN_IDENTITY:
        with pytest.raises(RuntimeError, match="损坏"):
            protocol.run(cast(ProtocolContext, context))
    else:
        protocol.run(cast(ProtocolContext, context))
    assert worker.call_args_list[0].args == (
        context,
        ANY,
        "inspect",
        "left",
        SERIAL,
    )
    context.pause.assert_not_called()
    if before == UNKNOWN_IDENTITY:
        assert worker.call_count == 1
        context.comment.assert_not_called()
        recognized.assert_not_called()
    elif before == TARGET:
        assert worker.call_count == 1
        recognized.assert_called_once_with(context, SERIAL, ANY, ANY)
    else:
        assert worker.call_count == 2
        worker.assert_called_with(
            context,
            ANY,
            "write",
            "left",
            SERIAL,
            expected_before=before,
            refresh_tools_after_write=True,
        )
        recognized.assert_called_once_with(context, SERIAL, ANY, ANY)


@pytest.mark.parametrize("recognized", [False, True])
def test_matching_identity_requires_left_detection_without_rewriting(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, recognized: bool
) -> None:
    """The right serial and an outdated left cache cannot confirm the left DUT."""
    hardware = SimpleNamespace(attached_pipettes={Mount.RIGHT: {"pipette_id": SERIAL}})
    context._core = SimpleNamespace(get_hardware=lambda: hardware)
    readings = iter([None, NEW_SERIAL, SERIAL if recognized else NEW_SERIAL])

    def refresh() -> None:
        left = next(readings)
        if left:
            hardware.attached_pipettes[Mount.LEFT] = {"pipette_id": left}

    hardware.cache_instruments = Mock(side_effect=refresh)
    monkeypatch.setattr(protocol, "monotonic", Mock(side_effect=[0, 1, 2, 3, 31]))
    monkeypatch.setattr(protocol, "_worker_command", lambda: ["worker"])
    monkeypatch.setattr(protocol, "_scan_serial", Mock(return_value=SERIAL))
    worker = Mock(return_value=result(before=TARGET))
    monkeypatch.setattr(protocol, "_invoke_worker", worker)
    if recognized:
        protocol.run(cast(ProtocolContext, context))
    else:
        with pytest.raises(TimeoutError, match="未识别该条码"):
            protocol.run(cast(ProtocolContext, context))
    worker.assert_called_once_with(context, ANY, "inspect", "left", SERIAL)
    assert hardware.cache_instruments.call_count == 3


def test_real_child_contract_keeps_results_in_memory(
    context: SimpleNamespace, tmp_path: Path
) -> None:
    """A single real child can handle repeated inspections over the same pipes."""
    child = tmp_path / "child.py"
    child.write_text(
        "import json,sys\n"
        f"reply = {result()!r}\n"
        "for index,line in enumerate(sys.stdin,1):\n"
        "    assert json.loads(line)['sequence'] == index\n"
        "    print(json.dumps(dict(reply,sequence=index)),flush=True)\n"
    )
    session = protocol._WorkerSession([sys.executable, str(child)], SERIAL)
    for _ in range(3):
        response = session.exchange(cast(ProtocolContext, context), "inspect", None)
        assert response["before"]["raw_hex"] == BLANK
    session.close(False)
    assert list(tmp_path.iterdir()) == [child]


@pytest.mark.parametrize("action", ["inspect", "write"])
def test_worker_rejects_right_mount_before_starting_a_process(
    action: str, context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An internal caller cannot override the protocol's fixed left target."""
    spawn = Mock(side_effect=AssertionError("No CAN"))
    monkeypatch.setattr(protocol.subprocess, "Popen", spawn)
    with pytest.raises(ValueError, match="左侧"):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            protocol._WorkerSession(["worker"], SERIAL),
            action,
            "right",
            SERIAL,
        )
    spawn.assert_not_called()


@pytest.mark.parametrize(
    "output,reason",
    [("SUCCESS", "JSON"), (json.dumps(dict(result(), sequence=2)), "序号")],
)
def test_bad_child_output_cannot_be_success(
    context: SimpleNamespace, tmp_path: Path, output: str, reason: str
) -> None:
    """Malformed or out-of-order replies fail closed."""
    child = tmp_path / "child.py"
    child.write_text(f"input()\nprint({output!r})\n")
    session = protocol._WorkerSession([sys.executable, str(child)], SERIAL)
    with pytest.raises(RuntimeError, match=reason):
        session.exchange(cast(ProtocolContext, context), "inspect", None)
    session.close(True)


@pytest.mark.parametrize("failure", ["cancel", "deadline", "cancel_cleanup", "cleanup"])
def test_worker_cleanup(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """Reap on timeout and preserve cancellation even if cleanup also fails."""
    process = Mock()
    process.poll.return_value = None
    process.wait.return_value = 0
    monkeypatch.setattr(protocol.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(protocol, "_scan_serial", Mock(return_value=SERIAL))
    monkeypatch.setattr(protocol, "_worker_command", lambda: ["worker"])
    monkeypatch.setattr(protocol.select, "select", Mock(return_value=([], [], [])))
    context.delay.side_effect = asyncio.CancelledError
    expected: type[BaseException] = asyncio.CancelledError
    if failure == "deadline":
        monkeypatch.setattr(protocol, "monotonic", Mock(side_effect=[0.0, 31.0]))
        expected = TimeoutError
    if "cleanup" in failure:
        monkeypatch.setattr(
            protocol, "_stop_worker", Mock(side_effect=OSError("cannot reap"))
        )
    if failure == "cleanup":
        expected = OSError
        monkeypatch.setattr(protocol.select, "select", Mock(return_value=([1], [], [])))
        monkeypatch.setattr(
            protocol.os,
            "read",
            Mock(
                return_value=(
                    json.dumps(dict(result(before=TARGET), sequence=1)) + "\n"
                ).encode()
            ),
        )
        monkeypatch.setattr(protocol, "_wait_for_left_identity", Mock())
    with pytest.raises(expected):
        protocol.run(cast(ProtocolContext, context))
    if "cleanup" not in failure:
        process.terminate.assert_called_once()
    process.stdout.close.assert_called_once()


def test_writer_result_must_match_confirmed_before(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject a worker response describing a different pre-write snapshot."""
    worker = protocol._WorkerSession(["worker"], SERIAL)
    monkeypatch.setattr(
        worker,
        "exchange",
        Mock(return_value=dict(result("write", TARGET), tool_refresh_requested=True)),
    )
    with pytest.raises(RuntimeError, match="原身份"):
        protocol._invoke_worker(
            cast(ProtocolContext, context),
            worker,
            "write",
            "left",
            SERIAL,
            BLANK,
            refresh_tools_after_write=True,
        )


ANOMALY = "aa" * 8 + "ff" * 12
MULTI_SERIAL = "P1KMV3620251110A01"


def recovery_inspection(raw: str = ANOMALY, **firmware: object) -> dict:
    """Model the observed D1 multi application and its 20-byte reply."""
    inspection = result(before=raw, serial=MULTI_SERIAL)
    inspection["firmware"] = {
        "node_id": 96,
        "version": 68,
        "shortsha": "540318cb",
        "revision": "d1",
        "subidentifier": 2,
        **firmware,
    }
    return inspection


@pytest.mark.parametrize("post", ["ok", "reset", "changed", "wrong_serial"])
def test_recovery_writes_once_and_checks_after_restart_window(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, post: str
) -> None:
    """Exercise the worker contract from both scans through delayed readback."""
    target = protocol._target_hex(MULTI_SERIAL)
    write = result("write", ANOMALY, MULTI_SERIAL)
    write.update(
        after=identity(target),
        firmware=recovery_inspection()["firmware"],
        tool_refresh_requested=True,
    )
    last = recovery_inspection(target)
    if post == "reset":
        last.update(success=False, status="failure", error="bootloader")
    elif post == "changed":
        last = recovery_inspection(target, version=69)
    elif post == "wrong_serial":
        last = recovery_inspection(NEW_TARGET)
    responses = iter([recovery_inspection() for _ in range(3)] + [write, last])
    process = Mock()
    process.poll.return_value = 0
    process.wait.return_value = 0
    spawn = Mock(return_value=process)
    monkeypatch.setattr(protocol.select, "select", Mock(return_value=([1], [], [])))

    def read(fd: int, size: int) -> bytes:
        response = next(responses)
        return (
            json.dumps(dict(response, sequence=process.stdin.write.call_count)) + "\n"
        ).encode()

    monkeypatch.setattr(protocol.os, "read", read)
    scanner = Mock(side_effect=[MULTI_SERIAL, MULTI_SERIAL])
    recognized = Mock()
    monkeypatch.setattr(protocol, "_worker_command", lambda: ["worker"])
    monkeypatch.setattr(protocol, "_scan_serial", scanner)
    monkeypatch.setattr(protocol, "_wait_for_left_identity", recognized)
    monkeypatch.setattr(protocol.subprocess, "Popen", spawn)
    if post == "ok":
        protocol.run(cast(ProtocolContext, context))
        recognized.assert_called_once_with(context, MULTI_SERIAL, ANY, ANY)
    else:
        with pytest.raises(RuntimeError, match="写后复核失败"):
            protocol.run(cast(ProtocolContext, context))
        recognized.assert_not_called()
    assert scanner.call_count == 2
    spawn.assert_called_once()
    argv = spawn.call_args.args[0]
    assert argv[argv.index("--action") + 1] == "session"
    assert argv[argv.index("--which") + 1] == "left"
    assert argv[argv.index("--serial") + 1] == MULTI_SERIAL
    assert argv[argv.index("--timeout") + 1] == "3.0"
    assert spawn.call_args.kwargs["stdin"] == subprocess.PIPE
    assert spawn.call_args.kwargs["stdout"] == subprocess.PIPE
    requests = [json.loads(c.args[0]) for c in process.stdin.write.call_args_list]
    assert [r["action"] for r in requests] == [
        "inspect",
        "inspect",
        "inspect",
        "write",
        "inspect",
    ]
    assert requests[3]["expected_before_hex"] == ANOMALY
    assert [c.kwargs["seconds"] for c in context.delay.call_args_list] == [2, 2, 4]


@pytest.mark.parametrize(
    "replies,second_scan,reason",
    [
        ([recovery_inspection()], NEW_SERIAL, "两次扫描"),
        ([recovery_inspection(subidentifier=1)], None, "通道类型"),
        ([recovery_inspection(node_id=111)], None, "应用固件"),
        ([recovery_inspection(node_id=112)], None, "应用固件"),
        ([recovery_inspection(shortsha="")], None, "应用固件"),
        ([recovery_inspection("aa" * 7 + "ff" * 13)], None, "损坏"),
        ([recovery_inspection("aa" * 8 + "ff" * 11 + "00")], None, "损坏"),
        ([recovery_inspection(), recovery_inspection(BLANK)], MULTI_SERIAL, "变化"),
        (
            [recovery_inspection(), recovery_inspection(shortsha="83dda170")],
            MULTI_SERIAL,
            "变化",
        ),
        (
            [recovery_inspection(), recovery_inspection(), RuntimeError("掉线")],
            MULTI_SERIAL,
            "掉线",
        ),
    ],
)
def test_recovery_stops_before_any_write(
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    replies: list,
    second_scan: Optional[str],
    reason: str,
) -> None:
    """Reject near matches, different scans, wrong devices and unstable replies."""
    scanner = Mock(side_effect=[MULTI_SERIAL, second_scan])
    worker = Mock(side_effect=replies)
    monkeypatch.setattr(protocol, "_worker_command", lambda: ["worker"])
    monkeypatch.setattr(protocol, "_scan_serial", scanner)
    monkeypatch.setattr(protocol, "_invoke_worker", worker)
    with pytest.raises(RuntimeError, match=reason):
        protocol.run(cast(ProtocolContext, context))
    assert scanner.call_count == (2 if second_scan else 1)
    assert all(c.args[2] == "inspect" for c in worker.call_args_list)


@pytest.mark.parametrize(
    "diagnostic,reason",
    [
        ("bootloader also did not respond. No identity write was sent.", "均未响应"),
        ("bootloader pipette_left_bootloader is responding.", "引导模式"),
    ],
)
def test_failed_inspect_reports_left_communication_state(
    diagnostic: str, reason: str
) -> None:
    """Distinguish no response from a reachable bootloader."""
    reply = result()
    reply.update(
        before=None,
        success=False,
        status="failure",
        error=f"Application pipette_left did not respond; {diagnostic}",
    )
    with pytest.raises(RuntimeError, match=reason):
        protocol._validate_result(json.dumps(reply), 1, "inspect", "left", SERIAL)


@pytest.mark.parametrize(
    "when",
    [
        "before_read",
        "immediate_readback",
        "during_read",
        "during_cache",
        "failed",
        "wrong_identity",
        "wrong_board",
    ],
)
def test_update_after_write(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """A06-style upgrade may change firmware but must not cause a rewrite."""
    target = protocol._target_hex(MULTI_SERIAL)
    initial = recovery_inspection(version=69, shortsha="83dda170")
    final = recovery_inspection(BLANK if when == "wrong_identity" else target)
    if when == "wrong_board":
        final["firmware"]["revision"] = "c2"
    responses: list[object] = [initial] * 3 + [result("write", ANOMALY, MULTI_SERIAL)]
    states: list[Optional[dict]] = [None, None]
    if when == "immediate_readback":
        responses[-1] = protocol._ReadbackTimeout("Readback timed out.")
    if when == "during_read":
        responses.append(protocol._ApplicationUnavailable("bootloader"))
        states.append(None)
    if when == "during_cache":
        responses.append(recovery_inspection(target, version=69, shortsha="83dda170"))
        states.append(None)
    responses.append(final)
    states.extend(
        [
            dict(id="abc", updateStatus="updating"),
            dict(id="abc", updateStatus="failed" if when == "failed" else "done"),
            None,
        ]
    )
    status = Mock(side_effect=states)
    monkeypatch.setattr(protocol, "_update_status", status)
    worker = Mock(side_effect=responses)
    monkeypatch.setattr(protocol, "_invoke_worker", worker)
    monkeypatch.setattr(protocol, "_scan_serial", Mock(return_value=MULTI_SERIAL))
    monkeypatch.setattr(protocol, "_worker_command", lambda: ["worker"])
    hardware = SimpleNamespace(
        cache_instruments=Mock(),
        attached_pipettes={Mount.LEFT: {"pipette_id": MULTI_SERIAL}},
    )
    context._core = SimpleNamespace(get_hardware=lambda: hardware)
    if when in {"failed", "wrong_identity", "wrong_board"}:
        with pytest.raises(RuntimeError, match="复核失败"):
            protocol.run(cast(ProtocolContext, context))
        hardware.cache_instruments.assert_not_called()
    else:
        protocol.run(cast(ProtocolContext, context))
        hardware.cache_instruments.assert_called_once()
        assert worker.call_args.args[2] == "inspect"
    status.assert_any_call("abc")
    assert sum(c.args[2] == "write" for c in worker.call_args_list) == 1


def test_update_timeout(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stuck update cannot cause another write or an endless wait."""
    monkeypatch.setattr(
        protocol,
        "_update_status",
        Mock(return_value=dict(id="abc", updateStatus="queued")),
    )
    monkeypatch.setattr(protocol, "monotonic", Mock(side_effect=[0, 181]))
    with pytest.raises(TimeoutError, match="180"):
        protocol._wait_for_update(cast(ProtocolContext, context))


def test_update_api_is_read_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Follow only the left update and reject unrelated responses."""
    import http.client

    connection = Mock()
    response = connection.getresponse.return_value
    monkeypatch.setattr(http.client, "HTTPConnection", Mock(return_value=connection))
    response.status = 404
    assert protocol._update_status() is None
    connection.request.assert_called_with(
        "GET", "/subsystems/updates/current/pipette_left", headers=ANY
    )
    response.status = 200
    response.read.return_value = json.dumps(
        {"data": {"id": "abc", "subsystem": "pipette_left", "updateStatus": "done"}}
    )
    assert protocol._update_status("abc")
    connection.request.assert_called_with(
        "GET", "/subsystems/updates/all/abc", headers=ANY
    )
    with pytest.raises(RuntimeError, match="不匹配"):
        protocol._update_status("other")


def test_actual_session_entrypoint_with_fake_can(
    context: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Use real pipes, CLI, event loop and request handling without opening CAN."""
    child = tmp_path / "fake_can.py"
    reports = [recovery_inspection() for _ in range(3)]
    target = protocol._target_hex(MULTI_SERIAL)
    reports.append(dict(result("write", ANOMALY, MULTI_SERIAL), after=identity(target)))
    reports.append(recovery_inspection(target))
    child.write_text(
        "from unittest.mock import MagicMock, AsyncMock\n"
        "from hardware_testing.drivers import provision_pipette_protocol as w\n"
        "w.build.driver = MagicMock()\n"
        "w.CanMessenger = MagicMock()\n"
        "w.CanMessenger.return_value.__aenter__.return_value.send = AsyncMock()\n"
        f"w.provision = AsyncMock(side_effect={reports!r})\n"
        "status=w.main()\n"
        "assert w.build.driver.call_count == w.CanMessenger.call_count == 1\n"
        "assert [c.kwargs['action'] for c in w.provision.call_args_list] == ['inspect']*3+['write','inspect']\n"
        "raise SystemExit(status)\n"
    )
    monkeypatch.setattr(protocol, "_scan_serial", Mock(return_value=MULTI_SERIAL))
    monkeypatch.setattr(
        protocol, "_worker_command", lambda: [sys.executable, str(child)]
    )
    recognized = Mock()
    monkeypatch.setattr(protocol, "_wait_for_left_identity", recognized)
    protocol.run(cast(ProtocolContext, context))
    recognized.assert_called_once()


@pytest.mark.parametrize(
    "violation", ["double_write", "changed", "uninspected", "clear", "replay"]
)
def test_driver_rejects_invalid_session_commands(
    monkeypatch: pytest.MonkeyPatch, violation: str
) -> None:
    """Enforce the driver-side snapshot, sequence and one-write limits."""
    from io import StringIO
    from unittest.mock import AsyncMock
    from hardware_testing.drivers import provision_pipette_protocol as driver

    requests = []
    if violation != "uninspected":
        requests.append(dict(sequence=1, action="inspect"))
    if violation == "double_write":
        requests.extend(
            [
                dict(sequence=2, action="write", expected_before_hex=ANOMALY),
                dict(sequence=3, action="inspect"),
            ]
        )
    requests.append(
        dict(
            sequence=1 if violation == "replay" else len(requests) + 1,
            action="clear" if violation == "clear" else "write",
            expected_before_hex=BLANK if violation == "changed" else ANOMALY,
        )
    )
    monkeypatch.setattr(
        sys, "stdin", StringIO("".join(json.dumps(r) + "\n" for r in requests))
    )
    provision = AsyncMock(
        side_effect=[
            recovery_inspection(),
            result("write", ANOMALY, MULTI_SERIAL),
            recovery_inspection(),
        ]
    )
    monkeypatch.setattr(driver, "provision", provision)
    args = driver.build_parser().parse_args(
        ["--action", "session", "--which", "left", "--serial", MULTI_SERIAL]
    )
    with pytest.raises(ValueError):
        asyncio.run(driver._serve_requests(AsyncMock(), args, StringIO()))
    assert sum(c.kwargs["action"] == "write" for c in provision.call_args_list) == int(
        violation == "double_write"
    )
