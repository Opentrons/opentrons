# 96 通道工装异常处理

适用于 `ninety_six_rail_lifetime_test.py`，报告格式版本为 8。工作高度继续采用系统回架退头高度。

## 默认行为

- `--check-tip` 状态不匹配仍只告警，不中止循环。
- 位置查询抛出超时异常时，默认额外重试两次，间隔 0.25 秒；只重试查询，不重复运动。
- 实机默认 `--fault-policy auto-home`：明确识别为柱塞 P_L 丢步、位置丢失或位置偏差时，停止运动、归档故障，自动 home 左侧 Z/P 和系统 Q，再返回系统退头高度，正常退掉当前吸头，重新执行未完成的那一轮。
- 自动恢复保留吸头装载状态直到正常退头完成，避免未退头就再次取头，也避免在 Z 高位退头散头。
- 同一轮默认最多自动恢复 3 次，每次停止后等待 1 秒再 home；成功完成一轮后该轮重试次数清零。home/恢复过程失败、停止请求失败、超过次数，或其他未识别的故障会暂停，进程继续运行。
- Z 碰撞、无法区分的 Q 卡滞、急停、编码器无效及通信/取消异常不冒充柱塞丢步自动继续；使用后面的人工恢复方式。失败轮不会计为完成。
- Ctrl+C 和 SIGTERM（例如普通 `kill PID`）按主动中断处理，保存 `interruption.json`，正常清理退出，不把取消操作记成移液器故障。
- 同一台机器上的第二个新版 96CH 脚本不能接管正在运行或暂停的进程。

直接沿用原命令即可启用：

```bash
nohup python3 -u -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
  --pipette 1000 --cycles 10000 --progress 1_4 --check-tip \
  --fault-policy auto-home --max-auto-recoveries 3 --home-interval 50 \
  > /data/logs/ninety_six_rail_lifetime_test.log 2>&1 < /dev/null &
```

`--fault-policy pause` 可关闭自动 home，全部故障转人工恢复；`--fault-policy stop` 保留故障后退出的行为。
仿真默认使用 stop；测试自动恢复时显式传入 `--fault-policy auto-home`。
`--max-auto-recoveries` 设置每个未完成轮次的自动恢复上限，`--recovery-delay` 设置停止后等待秒数。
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

`summary.json` 记录 `fault_count`、`recovery_count`、`cycle_attempts`、`position_read_retries`，
以及 `auto_recovery_attempts`、`auto_recovery_count`（分别为自动恢复尝试次数及成功次数）。
自动 home 本身的行程未计入 `plunger_moves.csv` 累计行程，不能把该累计值当作包含所有回零运动的总物理行程。
`completed_cycles` 只累计完整成功轮数；不通过跳过故障伪造寿命轮数。

- `fault.json`：最近一次运动/通信故障。
- `faults/fault-0001.json` 等：每次故障归档，恢复后仍保留。
- `interruption.json`：主动停止时的阶段、已完成轮数和最后已知位置。
- `recovery_events.jsonl`：查询重试、Q 动作开始/结束、暂停、恢复及控制命令处理记录。

最近日志中的第 12 轮 Q 动作 `CancelledError` 与人工 Ctrl+C/重启操作相符，
不能以此判定 Q 或移液器滑轨故障，也不应以捕获取消异常后继续运动的方式处理。

## 定期回零

`--home-interval N`：每完成 N 轮完整测试后，在退头、停车完成后 home 左侧 Z_L、
柱塞 P_L 以及系统 96CH Q 机构，再返回工作高度继续。默认 50，0 关闭，负数不允许。
例如 100 轮默认会在第 50、100 轮结束后各回零一次；故障重试不计入间隔。

`summary.json.periodic_home_count` 记录成功定期回零次数，`last_periodic_home_cycle`
记录最近成功回零的完成轮次；事件写入 `recovery_events.jsonl`。
定期回零不计为测试轮数，回零失败不扣除已完成轮数，也不反复尝试 home；
按故障策略暂停或退出。人工恢复成功后从下一轮继续，故障回零和定期回零分别统计。
