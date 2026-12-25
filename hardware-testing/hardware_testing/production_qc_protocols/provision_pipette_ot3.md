# Flex 左侧移液器自动烧录

将移液器安装在左侧，启动协议，扫描与左侧实物对应的目标条码。每次运行处理一支移液器，无需选择操作模式或服务重启选项。

| EEPROM 读取结果 | 协议行为 |
| --- | --- |
| 20 字节全 `FF` 或全 `00` | 写入扫描的目标条码。 |
| 已有有效条码，与目标不同 | 直接覆盖，无需确认。 |
| 已有条码与目标完全一致 | 跳过写入，仍需确认机器人识别到左侧目标序列号。 |
| 恰好是 8 字节 `AA` 后接 12 字节 `FF` | 进入下述二次扫码流程。 |
| 读取失败或其他无法解析的身份 | 停止并报告原因。 |

写入前，worker 再次核对原身份快照。写入后读回全部 20 字节并请求重新检测工具。无论是否写入，协议都会刷新仪器缓存，等待左侧序列号与扫描条码一致。若 30 秒内仍未识别，协议报告超时，不会重试写入或重启服务。

## 异常身份的二次扫码

协议会核对左侧应用固件和条码对应的通道类型。看到二次扫码提示后，再扫一次同一支左侧移液器的实物标签。两次有效条码必须完全一致。请勿在运行中更换移液器。

第二次扫码后，协议每隔 2 秒复查一次，共两次。两次的固件信息和 20 字节身份都必须与首次预检一致。写入前驱动还会核对原身份。协议只写一次条码，立即读回后再等 4 秒复核固件和目标身份。写后复核失败时，条码可能已经生效，请先检查左侧状态，暂勿校准或做 QC。

每次 CAN 请求的超时为 3 秒。若应用和引导程序均无响应，检查左侧是否已安装并连接。若只有引导程序响应，须先恢复应用固件。此协议不会启动固件更新或清空 EEPROM。

## 现场部署

从之前的自动烧录版本升级时，需要同步部署本分支的 `hardware-testing` 和 `api`，再重新导入 `provision_pipette_ot3.py` 并创建新运行。只有新版驱动支持 `--action session`。每次协议运行仅启动一个子进程，复用同一条 CAN 连接，结束或取消时释放。驱动只接受左侧请求，每次运行最多写一次。

新版 API 会在本协议执行前跳过初始回零。保留协议名称 `provision_pipette_ot3` 和维护标记 `pipetteIdentityProvisioning`，仅用于无运动的烧录操作。正常校准、QC 和运行结束时的清理保持原有行为。Smartscan 收到完整控制帧且没有条码时不再延长本轮等待，分段条码仍可继续接收。

协议通过本机机器人服务的 GET 接口检查左侧更新状态。写入前若刚开始升级，协议停止且不写入，升级完成后请重新扫码。写后若遇到升级，协议跟踪对应任务，最多等 180 秒，升级成功后再等 4 秒，只读核验左侧硬件、完整条码和实际识别结果。若升级失败、超时或左侧仅有引导程序响应，请先核对固件和条码，勿反复写入。

首次部署整套生产软件时，在工程根目录运行以下命令，并替换示例 IP。部署后在 App 中上传新版 `provision_pipette_ot3.py`，创建新运行。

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
