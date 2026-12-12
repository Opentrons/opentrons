# 96 通道工装异常处理

适用于 `ninety_six_rail_lifetime_test.py`，报告格式版本为 6。工作高度继续采用系统回架退头高度。

## 默认行为

- `--check-tip` 状态不匹配仍只告警，不中止循环。
- 位置查询抛出超时异常时，默认额外重试两次，间隔 0.25 秒；只重试查询，不重复运动。
- 真实机器循环中的运动、位置或通信异常：先停止运动，保存故障和已完成轮数，进入 `paused`，进程继续运行。
- 不自动重复取头、吸液或 Q 退头。失败轮不计为完成；人工确认工装复位后重新执行该轮。
- Ctrl+C 和 SIGTERM（例如普通 `kill PID`）按主动中断处理，保存 `interruption.json`，正常清理退出，不把取消操作记成移液器故障。
- 同一台机器上的第二个新版 96CH 脚本不能接管正在运行或暂停的进程。

直接沿用原命令即可启用：

```bash
nohup python3 -u -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
  --pipette 1000 --cycles 10000 --progress 1_4 --check-tip \
  > /data/logs/ninety_six_rail_lifetime_test.log 2>&1 < /dev/null &
```

`--fault-policy stop` 保留故障后退出的行为；仿真默认使用 stop，避免无人操作时一直等待。
`--read-retries 0` 可关闭查询重试。初始化配置错误仍退出并说明原因。

## 暂停后恢复

日志打印 `PAUSED`，`summary.json.status` 为 `paused`，并给出本次故障专属的恢复命令。
先清除喷嘴上和工装内残留吸头、移除液体，确认吸头架排列完整且与喷嘴对齐。
再复制日志中的命令，将 JSON 写入该次报告目录的 `control.json`：

```json
{"action":"resume","fault_id":"日志中的本次故障ID","fixture_ready":true}
```

这条命令确认工装已可重新回零和取头。脚本只回零左侧 Z/P 和系统 96CH Q 机构，
恢复工作高度，从未完成的那一轮重新开始。恢复失败会再次暂停并生成新的故障 ID，
不会沿用旧命令继续运动。没有该确认时不执行恢复运动。

如需结束暂停，可按 Ctrl+C 或给该进程发送 SIGTERM；也可写入：

```json
{"action":"stop","fault_id":"日志中的本次故障ID"}
```

进程退出后文件锁自动释放。强制断电、SIGKILL 或操作系统重启不能保证清理逻辑执行，
应以落盘的最后完成轮数为准；不会开机自动恢复运动。

## 记录

`summary.json` 新增 `fault_count`、`recovery_count`、`cycle_attempts`、`position_read_retries`。
`completed_cycles` 只累计完整成功轮数；不通过跳过故障伪造寿命轮数。

- `fault.json`：最近一次运动/通信故障。
- `faults/fault-0001.json` 等：每次故障归档，恢复后仍保留。
- `interruption.json`：主动停止时的阶段、已完成轮数和最后已知位置。
- `recovery_events.jsonl`：查询重试、Q 动作开始/结束、暂停、恢复及控制命令处理记录。

最近日志中的第 12 轮 Q 动作 `CancelledError` 与人工 Ctrl+C/重启操作相符，
不能以此判定 Q 或移液器滑轨故障，也不应以捕获取消异常后继续运动的方式处理。
