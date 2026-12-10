# Flex 左侧移液器自动烧录

将移液器安装在左侧，启动协议，扫描与左侧实物对应的目标条码。每次运行处理一支移液器，无需选择操作模式或服务重启选项。

| EEPROM 读取结果 | 协议行为 |
| --- | --- |
| 20 字节全 `FF` 或全 `00` | 写入扫描的目标条码。 |
| 已有有效条码，与目标不同 | 直接覆盖，无需确认。 |
| 已有条码与目标完全一致 | 跳过写入并直接完成。 |
| 读取失败或非空白数据无法解析为有效条码 | 停止并报告原因。 |

写入前，worker 再次核对原身份快照。写入后读回全部 20 字节，请求重新检测工具，并等待机器人识别目标序列号。若读回成功但 30 秒内仍未识别，协议报告识别超时。协议不会触发服务重启。

## 现场部署

在工程根目录运行以下命令。部署后在 App 中上传新版 `provision_pipette_ot3.py`，创建新运行。

```sh
make -C hardware setup push-ot3 host=192.168.6.141
make -C api setup push-ot3 host=192.168.6.141
make -C robot-server setup push-ot3 host=192.168.6.141
make -C hardware-testing setup push-ot3 host=192.168.6.141
```

## 扫码枪与条码

将一支受支持的扫码枪接到 Flex，使用机器人可识别的扫码外设模式。协议等待扫码最长 10 分钟，空读和无效格式会重试。

支持的型号前缀为 `P1KS`、`P1KM`、`P1KP`、`P50S`、`P50M`、`P1KH`、`P50H`、`P2HH`，之后为大写 `V`、两位版本数字和 1–12 位 ASCII 字母或数字。

## 维护终端

如需在终端手动烧录，可使用独立的维护工具。先停止服务，避免多个 CAN 客户端同时访问；工具会手工询问生产系统分配的序列号，读出当前身份，确认后写入并读回验证：

```sh
ssh root@<robot-ip>
systemctl stop opentrons-robot-server.service
cd /opt/opentrons-robot-server
python3 -m hardware_testing.drivers.provision_pipette_manual --which left
systemctl start opentrons-robot-server.service
```

工具不需要现有条码，但必须有生产系统分配的完整目标序列号。`--serial <serial>` 可用于非交互调用；`--yes` 可跳过确认，生产现场应保留默认确认步骤。

**电脑上的文件存在不等于机器人已部署，上传协议也不会自动安装 worker。** 在机器人维护终端，使用与协议相同环境的 `python3` 执行下面的只读定位命令。它只定位新 worker 并打印文件信息，不导入或执行 worker，不访问硬件：

```sh
python3 - <<'PY'
import importlib.util
import sys
from pathlib import Path

try:
    spec = importlib.util.find_spec("hardware_testing.drivers.provision_pipette_protocol")
except (ImportError, ValueError):
    spec = None
if spec is None or not isinstance(spec.origin, str):
    raise SystemExit("当前 Python 环境找不到 hardware_testing.drivers.provision_pipette_protocol")
worker = Path(spec.origin).resolve()
print("Python:", sys.executable)
print("worker 路径:", worker)
print("worker 已存在:", worker.is_file())
PY
```

若终端的 `python3` 不属于协议使用的环境，应先进入相同环境，或使用该环境 Python 的完整路径执行上述命令；不要根据电脑上的路径推测机器人路径。
