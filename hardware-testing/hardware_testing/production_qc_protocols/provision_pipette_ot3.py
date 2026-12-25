"""Scan and provision the identity of one left Flex pipette.

Deploy hardware_testing.drivers.provision_pipette_protocol with hardware-testing.
See provision_pipette_ot3.md for scanner setup and the provisioning workflow.
"""

import asyncio
import importlib.util
import json
import os
import select
from pathlib import Path
import re
import struct
import subprocess
import sys
from time import monotonic
from typing import Any, Callable, Dict, List, Optional

from opentrons.protocol_api import ProtocolContext


metadata = {
    "protocolName": "provision_pipette_ot3",
    "maintenanceProtocol": "pipetteIdentityProvisioning",
}
requirements = {"robotType": "Flex", "apiLevel": "2.20"}

WORKER_MODULE = "hardware_testing.drivers.provision_pipette_protocol"
WORKER_TIMEOUT_SECONDS = 30.0
TOOL_CACHE_TIMEOUT_SECONDS = 30.0
TARGET_MOUNT = "left"
SCAN_TIMEOUT_SECONDS = 600.0
# The observed identity is not blank. Only this exact pattern gets a second scan.
RECOVERY_IDENTITY = "aa" * 8 + "ff" * 12
STABILITY_INTERVAL_SECONDS = 2.0
CAN_TIMEOUT_SECONDS = 3.0
NAME_CODES = {
    "P1KS": 0,
    "P1KM": 1,
    "P50S": 2,
    "P50M": 3,
    "P1KH": 4,
    "P50H": 5,
    "P2HH": 6,
    "P1KP": 7,
}
SERIAL_PATTERN = re.compile(
    r"(P1KS|P1KM|P50S|P50M|P1KH|P50H|P2HH|P1KP)V([0-9]{2})([A-Za-z0-9]{1,12})"
)


def _scanner_reader(ctx: ProtocolContext) -> Callable[[], Optional[str]]:
    """Read the already connected scanner on its hardware loop or remote proxy."""
    from opentrons.hardware_control import SynchronousAdapter
    from opentrons.hardware_control.peripherals.barcode_scanner import BarcodeScanner

    hardware = ctx._core.get_hardware()
    scanners = [
        device
        for device in hardware.attached_peripherals
        if callable(getattr(device, "scan_barcode", None))
    ]
    if not scanners:
        raise RuntimeError("未检测到扫码枪。请将受支持的 USB 扫码枪连接到 Flex 后重新运行。")
    if len(scanners) != 1:
        raise RuntimeError("检测到多支扫码枪。请只保留一支，避免读取错误的输入设备。")
    scanner = scanners[0]
    if isinstance(scanner, BarcodeScanner):
        return SynchronousAdapter(scanner).scan_barcode

    # Remote hardware returns async proxy methods that forward to the daemon.
    # Only these wrappers may use a new event loop; local serial drivers cannot.
    try:
        from opentrons.util.pyro.pyro_client_async_adapter import _ACPO
    except ImportError as error:
        raise RuntimeError("当前软件不支持该扫码枪的硬件代理，请检查机器人软件版本。") from error
    if not isinstance(scanner, _ACPO):
        raise RuntimeError("扫码枪硬件接口不受支持，请检查机器人软件版本。")
    read_barcode = getattr(scanner, "scan_barcode")

    def read_remote() -> Optional[str]:
        return asyncio.run(read_barcode())

    return read_remote


def _scan_serial(
    ctx: ProtocolContext,
    prompt: str = "请扫描左侧移液器实物标签上的完整序列号。",
) -> str:
    """Show the scan step in the App before every read, including retries."""
    read_barcode = _scanner_reader(ctx)
    deadline = monotonic() + SCAN_TIMEOUT_SECONDS
    wait_message = f"{prompt}等待扫码，最长 10 分钟；扫码成功后自动继续。"
    while monotonic() < deadline:
        # Enter the engine before each read so an already stopped run cannot scan.
        ctx.delay(seconds=0.1, msg=wait_message)
        if monotonic() >= deadline:
            break
        # Match the QC scanner workflow: keep the scan prompt as the latest
        # App command while the hardware read blocks, not an unnamed delay.
        ctx.comment(wait_message)
        raw = read_barcode()
        # Check for stop/cancel before accepting a result and starting preflight.
        ctx.delay(seconds=0.1, msg="正在核对扫码内容。")
        if monotonic() >= deadline:
            break
        if raw is not None and not isinstance(raw, str):
            raise RuntimeError("扫码枪返回了非文本数据，请检查扫码枪配置。")
        serial = raw.strip(" \t\r\n") if raw else ""
        if not serial:
            ctx.comment(f"尚未读到条码，请继续扫码。{prompt}")
            continue
        try:
            _target_hex(serial)
        except ValueError:
            ctx.comment(f"扫码内容不是有效的移液器序列号：{serial!r}。{prompt}请重新扫描。")
            continue
        return serial
    raise TimeoutError("10 分钟内未扫到有效的移液器序列号，未开始 EEPROM 操作。请重新运行。")


def _target_hex(serial: str) -> str:
    """Encode the expected identity independently of worker success claims."""
    match = SERIAL_PATTERN.fullmatch(serial)
    if match is None:
        raise ValueError("序列号必须为已知型号前缀 + V + 两位版本 + 1–12 位 ASCII 字母数字尾码。")
    prefix, model, code = match.groups()
    return struct.pack(
        ">HH16s", NAME_CODES[prefix], int(model), code.encode("ascii")
    ).hex()


def _worker_command() -> List[str]:
    """Find the hardware-testing driver without executing it in the protocol."""
    try:
        spec = importlib.util.find_spec(WORKER_MODULE)
    except (ImportError, ValueError):
        spec = None
    if spec is None or not isinstance(spec.origin, str):
        raise RuntimeError(
            f"当前 Python（{sys.executable}）无法定位 {WORKER_MODULE}。"
            "请从工程根目录执行 make -C hardware-testing setup push-ot3 host=<机器人IP>，"
            "部署包含烧录驱动的 hardware_testing，再重新上传本协议并创建新运行。"
        )
    worker_path = Path(spec.origin).resolve()
    if worker_path.suffix != ".py" or not worker_path.is_file():
        raise RuntimeError(f"烧录驱动文件不可用：{worker_path}。请重新部署 hardware-testing。")
    return [sys.executable, "-m", WORKER_MODULE]


def _stop_worker(process: subprocess.Popen) -> None:
    """Reap a child on cancellation or deadline; a sent write cannot be undone."""
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        process.wait(timeout=2)
        return
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=2)


def _identity_hex(result: Dict[str, Any], key: str) -> str:
    """Reject incomplete or internally inconsistent identity results."""
    identity = result.get(key)
    if not isinstance(identity, dict):
        raise RuntimeError(f"烧录程序未返回有效的 {key} 身份。")
    raw_hex = identity.get("raw_hex")
    if not isinstance(raw_hex, str) or not re.fullmatch(r"[0-9a-f]{40}", raw_hex):
        raise RuntimeError(f"烧录程序返回的 {key} 身份不是 20 字节。")
    name, model, data = struct.unpack(">HH16s", bytes.fromhex(raw_hex))
    if (
        type(identity.get("name")) is not int
        or type(identity.get("model")) is not int
        or identity["name"] != name
        or identity["model"] != model
        or identity.get("data_hex") != data.hex()
        or identity.get("blank") is not (raw_hex in ("00" * 20, "ff" * 20))
    ):
        raise RuntimeError(f"烧录程序返回的 {key} 身份字段互相矛盾。")
    return raw_hex


def _stored_serial(raw_hex: str) -> Optional[str]:
    """Decode a serial only if it accounts for all identity bytes."""
    name, model, data = struct.unpack(">HH16s", bytes.fromhex(raw_hex))
    prefix = next((key for key, value in NAME_CODES.items() if value == name), None)
    if prefix is not None and model <= 99:
        try:
            tail = data.rstrip(b"\x00").decode("ascii")
        except UnicodeDecodeError:
            pass
        else:
            serial = f"{prefix}V{model:02d}{tail}"
            if SERIAL_PATTERN.fullmatch(serial) and _target_hex(serial) == raw_hex:
                return serial
    return None


def _identity_label(raw_hex: str) -> str:
    if raw_hex in ("00" * 20, "ff" * 20):
        return f"空白身份（20 字节全 {raw_hex[:2].upper()}）"
    return _stored_serial(raw_hex) or f"非空白身份（无法解析为有效条码，raw_hex={raw_hex}）"


class _ApplicationUnavailable(RuntimeError):
    """The left application did not reply to a read-only inspection."""


class _ReadbackTimeout(RuntimeError):
    """One write was sent, but the immediate CAN readback timed out."""


def _worker_failure(result: Dict[str, Any], action: str, serial: str) -> RuntimeError:
    """Include the observed identity and explain an older worker's write policy."""
    detail = f"烧录程序失败：{result.get('error') or result.get('status')}"
    error = str(result.get("error"))
    if "bootloader also did not respond" in error:
        detail += "。左侧应用和引导程序均未响应，请检查左侧是否已安装并连接。"
    elif "bootloader pipette_left_bootloader is responding" in error:
        detail += "。左侧处于引导模式，须先恢复应用固件，无法写入条码。"
    if result.get("before") is not None:
        before = _identity_hex(result, "before")
        detail += (
            f"。操作前身份：{_identity_label(before)}；扫描条码：{serial}；" f"raw_hex={before}。"
        )
    if action in {"inspect", "write"} and result.get("error") == (
        "Existing identity is nonblank and differs from the requested serial. "
        "Overwrite is not supported."
    ):
        detail += "机器人上的 worker 仍是会拒绝身份差异的旧版；请重新部署 hardware-testing，" "同时上传新版协议并创建新运行。"
    if action == "inspect" and error.startswith(
        "Application pipette_left did not respond;"
    ):
        return _ApplicationUnavailable(detail)
    if (
        action == "write"
        and result.get("write_attempted") is True
        and error.startswith("Readback timed out.")
        and result.get("after") is None
    ):
        return _ReadbackTimeout(detail)
    return RuntimeError(detail)


def _validate_result(
    stdout: str,
    return_code: int,
    action: str,
    which: str,
    serial: str,
) -> Dict[str, Any]:
    """Require a matching response and independently check readback bytes."""
    if action not in {"inspect", "write"}:
        raise ValueError("Unsupported identity operation.")
    try:
        result = json.loads(stdout)
    except (ValueError, TypeError) as error:
        raise RuntimeError("烧录程序未返回单个有效 JSON 结果，无法确认操作成功。") from error
    if isinstance(result, dict) and "invalid choice: 'session'" in str(
        result.get("error")
    ):
        raise RuntimeError("机器人驱动版本过旧，请部署支持 session 的 hardware-testing。")
    if (
        return_code != 0
        and isinstance(result, dict)
        and isinstance(result.get("error"), str)
        and "unrecognized arguments: --refresh-tools-after-write" in result["error"]
    ):
        raise RuntimeError(
            "机器人上的 worker 不支持首次烧录后的工具检测。请重新部署 hardware-testing，" "并重新上传新版协议、创建新运行。"
        )
    if not isinstance(result, dict) or any(
        result.get(key) != value
        for key, value in {
            "schema_version": 1,
            "action": action,
            "which": which,
            "requested_serial": serial,
        }.items()
    ):
        raise RuntimeError("烧录程序返回了不匹配的目标或结果格式。")
    if type(result["schema_version"]) is not int or any(
        type(result.get(key)) is not bool
        for key in ("success", "write_attempted", "changed")
    ):
        raise RuntimeError("烧录程序返回的版本或状态字段类型错误。")
    expected_status = "ready" if action == "inspect" else "success"
    if (
        return_code != 0
        or result.get("success") is not True
        or result.get("status") != expected_status
        or result.get("error") is not None
    ):
        raise _worker_failure(result, action, serial)
    before = _identity_hex(result, "before")
    if action == "inspect":
        if (
            result.get("write_attempted") is not False
            or result.get("changed") is not False
        ):
            raise RuntimeError("只读预检返回了写入标记，拒绝继续。")
    else:
        target = _target_hex(serial)
        if _identity_hex(result, "after") != target:
            raise RuntimeError("EEPROM 读回值与目标身份不一致。")
        expected_change = before != target
        if any(
            result[key] is not expected_change for key in ("write_attempted", "changed")
        ):
            raise RuntimeError("烧录程序的写入标记与前后身份不一致。")
    return result


class _WorkerSession:
    """One cancellable left-only child for all checks on one scanned serial."""

    def __init__(self, command: List[str], serial: str) -> None:
        self.serial = serial
        self.command = command
        self.process: Optional[subprocess.Popen] = None
        self.sequence = 0

    def _start(self) -> subprocess.Popen:
        self.process = subprocess.Popen(
            self.command
            + [
                "--action",
                "session",
                "--which",
                TARGET_MOUNT,
                "--serial",
                self.serial,
                "--interface",
                "socketcan",
                "--channel",
                "can0",
                "--attempts",
                "3",
                "--timeout",
                str(CAN_TIMEOUT_SECONDS),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )
        return self.process

    def exchange(
        self, ctx: ProtocolContext, action: str, expected: Optional[str]
    ) -> Dict[str, Any]:
        """Read one numbered JSON line without blocking cancellation on a partial reply."""
        process = self.process or self._start()
        assert process.stdin and process.stdout
        self.sequence += 1
        request = dict(
            action=action, sequence=self.sequence, expected_before_hex=expected
        )
        try:
            process.stdin.write((json.dumps(request) + "\n").encode())
        except BrokenPipeError as error:
            raise RuntimeError("烧录驱动已退出，请检查 hardware-testing 版本并核对条码。") from error
        deadline = monotonic() + WORKER_TIMEOUT_SECONDS
        data = bytearray()
        while not data.endswith(b"\n"):
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("烧录程序超时。若已发送写入，请先只读核对条码。")
            if not select.select([process.stdout], [], [], min(0.2, remaining))[0]:
                ctx.delay(seconds=0.1)
                continue
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                raise RuntimeError("烧录驱动异常退出，请确认已部署支持 session 的新版 hardware-testing。")
            data.extend(chunk)
            if len(data) > 65536:
                raise RuntimeError("烧录程序返回数据过长。")
        result = _validate_result(data.decode(), 0, action, TARGET_MOUNT, self.serial)
        if result.get("sequence") != self.sequence:
            raise RuntimeError("烧录回复序号不符，请检查驱动版本。")
        return result

    def close(self, failed: bool) -> None:
        """Close stdin on success and terminate immediately on cancellation."""
        process = self.process
        if process is None:
            return
        try:
            if not failed:
                assert process.stdin
                process.stdin.close()
                try:
                    status = process.wait(timeout=3)
                except subprocess.TimeoutExpired as error:
                    raise RuntimeError("烧录驱动未能正常退出。") from error
                if status:
                    raise RuntimeError(f"烧录驱动异常退出（{status}）。")
        finally:
            try:
                _stop_worker(process)
            finally:
                if process.stdin:
                    process.stdin.close()
                if process.stdout:
                    process.stdout.close()


def _invoke_worker(
    ctx: ProtocolContext,
    command: _WorkerSession,
    action: str,
    which: str,
    serial: str,
    expected_before: Optional[str] = None,
    *,
    refresh_tools_after_write: bool = False,
) -> Dict[str, Any]:
    """Require a matching left target and snapshot on every session request."""
    if which != TARGET_MOUNT:
        raise ValueError("本协议只允许配置左侧（left）移液器。")
    if action not in {"inspect", "write"} or serial != command.serial:
        raise ValueError("Unsupported identity operation or target.")
    writing = action == "write"
    if writing != (expected_before is not None) or writing != refresh_tools_after_write:
        raise ValueError("写入必须核对原始身份并刷新工具。")
    result = command.exchange(ctx, action, expected_before)
    if refresh_tools_after_write and result.get("tool_refresh_requested") is not True:
        raise RuntimeError("EEPROM 已验证，但驱动未确认请求工具检测。")
    if (
        expected_before is not None
        and _identity_hex(result, "before") != expected_before
    ):
        raise RuntimeError("写入结果中的原身份与写入前的读数不一致。")
    return result


def _confirm_recovery(
    ctx: ProtocolContext,
    command: _WorkerSession,
    serial: str,
    inspected: Dict[str, Any],
) -> None:
    """Require a second scan and matching left application samples before writing."""
    from opentrons_hardware.firmware_bindings.constants import NodeId, PipetteType

    firmware = inspected.get("firmware")
    if (
        not isinstance(firmware, dict)
        or firmware.get("node_id") != NodeId.pipette_left.value
        or not firmware.get("shortsha")
        or not firmware.get("revision")
        or not firmware.get("version")
    ):
        raise RuntimeError("无法确认左侧应用固件信息，未写入。")
    prefixes = {
        PipetteType.pipette_single.value: ("P1KS", "P50S"),
        PipetteType.pipette_multi.value: ("P1KM", "P50M", "P1KP"),
        PipetteType.pipette_96.value: ("P1KH", "P50H", "P2HH"),
    }
    kind = firmware.get("subidentifier")
    if type(kind) is not int or serial[:4] not in prefixes.get(kind, ()):
        raise RuntimeError("左侧移液器通道类型未知或与扫描条码不符，未写入。")
    confirmed = _scan_serial(ctx, prompt="左侧身份为 8 个 AA 加 12 个 FF，请再次扫描同一支左侧移液器的标签。")
    if confirmed != serial:
        raise RuntimeError("两次扫描条码不一致，未写入。请核对左侧实物标签。")

    # The affected application returned to its bootloader after about 3 seconds.
    for sample in (1, 2):
        ctx.delay(
            seconds=STABILITY_INTERVAL_SECONDS,
            msg=f"正在复核左侧应用固件与身份数据（{sample}/2），请勿更换移液器。",
        )
        check = _invoke_worker(ctx, command, "inspect", TARGET_MOUNT, serial)
        if (
            check.get("firmware") != firmware
            or _identity_hex(check, "before") != RECOVERY_IDENTITY
        ):
            raise RuntimeError("左侧固件或身份数据发生变化，未写入。")


def _update_status(update_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Read the local robot server without initiating any firmware operations."""
    from http.client import HTTPConnection, HTTPException

    path = "current/pipette_left" if update_id is None else f"all/{update_id}"
    connection = HTTPConnection("127.0.0.1", 31950, timeout=2)
    try:
        connection.request(
            "GET", "/subsystems/updates/" + path, headers={"Opentrons-Version": "*"}
        )
        response = connection.getresponse()
        if response.status == 404 and update_id is None:
            return None
        if response.status != 200:
            raise RuntimeError(f"左侧升级状态查询失败（HTTP {response.status}）。")
        data = json.loads(response.read())["data"]
    except (HTTPException, OSError, ValueError, KeyError, TypeError) as error:
        raise RuntimeError("无法读取左侧固件升级状态，请检查机器人服务。") from error
    finally:
        connection.close()
    if (
        not isinstance(data, dict)
        or data.get("subsystem") != "pipette_left"
        or not isinstance(data.get("id"), str)
        or not re.fullmatch("[a-zA-Z0-9_-]+", data["id"])
        or (update_id is not None and data["id"] != update_id)
    ):
        raise RuntimeError("固件升级状态与左侧任务不匹配。")
    return data


def _wait_for_update(ctx: ProtocolContext) -> bool:
    """Follow one active left update by ID, including after it leaves current."""
    state = _update_status()
    if state is None:
        return False
    update_id = state["id"]
    deadline = monotonic() + 180
    while state and state.get("updateStatus") in ("queued", "updating"):
        if monotonic() >= deadline:
            raise TimeoutError("等待左侧固件升级超过 180 秒，请核对升级结果和条码。")
        ctx.delay(seconds=2, msg="左侧固件升级中，等待完成后只读复核，请勿断电或拆卸。")
        state = _update_status(update_id)
    if not state or state.get("updateStatus") != "done":
        raise RuntimeError("左侧固件升级失败或状态未知，请核对升级结果和条码。")
    ctx.delay(seconds=4, msg="左侧固件已升级，等待应用启动并复核条码。")
    return True


def _verify_after_update(
    ctx: ProtocolContext,
    command: _WorkerSession,
    inspected: Dict[str, Any],
    recovery: bool,
    *,
    updated: bool = False,
) -> None:
    """Compare the full identity again after recovery or an observed update."""
    serial = command.serial
    updated = updated or _wait_for_update(ctx)
    if not recovery and not updated:
        return
    try:
        final = _invoke_worker(ctx, command, "inspect", TARGET_MOUNT, serial)
    except _ApplicationUnavailable:
        # The robot may have accepted an update between the status GET and CAN read.
        if updated or not _wait_for_update(ctx):
            raise
        updated = True
        final = _invoke_worker(ctx, command, "inspect", TARGET_MOUNT, serial)
    previous = inspected["firmware"]
    firmware = final.get("firmware")
    if (
        not isinstance(previous, dict)
        or not isinstance(firmware, dict)
        or (not updated and firmware != previous)
        or any(
            previous.get(key) is None or previous[key] != firmware.get(key)
            for key in ("node_id", "revision", "subidentifier")
        )
        or _identity_hex(final, "before") != _target_hex(serial)
    ):
        raise RuntimeError("左侧固件、硬件类型或条码不符，暂勿校准或 QC。")


def _wait_for_left_identity(
    ctx: ProtocolContext,
    serial: str,
    command: _WorkerSession,
    inspected: Dict[str, Any],
) -> None:
    """Confirm the left mount even if a previous run already wrote this serial."""
    from opentrons.hardware_control.errors import InvalidPipetteName
    from opentrons.types import Mount

    hardware = ctx._core.get_hardware()
    deadline = monotonic() + TOOL_CACHE_TIMEOUT_SECONDS
    ctx.comment("EEPROM 已核对，正在等待机器人识别左侧条码，请保持移液器连接。")
    waited = False
    while monotonic() < deadline:
        # Enter the engine on every attempt so cancellation remains effective.
        ctx.delay(seconds=0.5, msg="等待工具检测更新移液器身份。")
        if _wait_for_update(ctx):
            if waited:
                raise RuntimeError("左侧固件重复升级，请核对条码和设备状态。")
            waited = True
            _verify_after_update(ctx, command, inspected, False, updated=True)
            deadline = monotonic() + TOOL_CACHE_TIMEOUT_SECONDS
        try:
            hardware.cache_instruments()
        except InvalidPipetteName:
            # Head detection can still be resolving the pre-write all-FF reply.
            continue
        attached = hardware.attached_pipettes.get(Mount.LEFT) or {}
        if attached.get("pipette_id") == serial:
            ctx.comment(f"机器人已识别左侧移液器条码 {serial}。")
            return
    raise TimeoutError(
        f"左侧 EEPROM 已核对为 {serial}，但机器人在 30 秒内未识别该条码。"
        "未重试写入或重启服务。请检查左侧仪器识别状态，暂勿进行校准或 QC。"
    )


def run(ctx: ProtocolContext) -> None:
    """Provision the scanned identity only when it differs from the EEPROM."""
    if ctx.is_simulating():
        ctx.comment("运行时扫描左侧移液器的目标条码并自动核对身份。")
        return

    argv = _worker_command()
    serial = _scan_serial(ctx, prompt="请扫描要写入左侧移液器的目标条码。")
    command = _WorkerSession(argv, serial)
    try:
        _provision(ctx, command, serial)
    finally:
        failed = sys.exc_info()[0] is not None
        try:
            command.close(failed)
        except Exception:
            if not failed:
                raise


def _provision(ctx: ProtocolContext, command: _WorkerSession, serial: str) -> None:
    target = _target_hex(serial)
    _wait_for_update(ctx)
    inspected = _invoke_worker(ctx, command, "inspect", TARGET_MOUNT, serial)
    before = _identity_hex(inspected, "before")
    updated = False
    if before == target:
        ctx.comment("左侧 EEPROM 与扫描条码一致，跳过写入。")
    else:
        if before == RECOVERY_IDENTITY:
            _confirm_recovery(ctx, command, serial, inspected)
        elif before not in ("00" * 20, "ff" * 20) and _stored_serial(before) is None:
            raise RuntimeError(f"左侧 EEPROM 身份损坏，无法识别原条码。raw_hex={before}")
        if _update_status() is not None:
            raise RuntimeError("写入前检测到左侧固件升级，未写入。请在升级完成后重新扫码。")
        try:
            _invoke_worker(
                ctx,
                command,
                "write",
                TARGET_MOUNT,
                serial,
                expected_before=before,
                refresh_tools_after_write=True,
            )
        except _ReadbackTimeout:
            # A firmware update may start immediately after SetSerialNumber.
            # Only a confirmed update allows another read. Never repeat the write.
            if not _wait_for_update(ctx):
                raise
            updated = True
        if before == RECOVERY_IDENTITY and not updated:
            ctx.delay(
                seconds=2 * STABILITY_INTERVAL_SECONDS,
                msg="已写入并读回条码，正在确认左侧应用持续在线。",
            )
    try:
        _verify_after_update(
            ctx, command, inspected, before == RECOVERY_IDENTITY, updated=updated
        )
    except (RuntimeError, TimeoutError) as error:
        raise RuntimeError(f"写后复核失败，请先核对左侧条码，勿重复写入。{error}") from error
    _wait_for_left_identity(ctx, serial, command, inspected)
