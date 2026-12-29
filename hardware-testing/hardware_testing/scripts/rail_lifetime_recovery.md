# 96 通道工装异常处理

适用于 `ninety_six_rail_lifetime_test.py`，报告格式版本为 8。工作高度继续采用系统回架退头高度。

## 默认行为

实机默认使用 `--fault-policy continue`。旧命令中如果写了 `--fault-policy auto-home`，请改成 `--fault-policy continue` 或删掉该选项。

- `--check-tip` 状态不匹配仍只告警，不中止循环。
- 位置查询抛出超时异常时，默认额外重试两次，间隔 0.25 秒；只重试查询，不重复运动。
- 只有在运动已经完成后，额外的阶段末采样超时才记为 `WARN` 并继续。缺失的读数留空。运动前后必需的位置检查仍须通过。
- 吸头传感器底层查询超时按 `--read-retries` 重试。重试耗尽、双传感器读数冲突或检测器缺失时，若 Q 已正常返回，记录 `READ_ERROR` 并继续。不会因补读重做 Q 动作。该轮只代表完成了动作，不能确认吸头状态或移液成功。
- 老化期间关闭堵转检测。有效的 Z 和柱塞位置读数超差时记录告警，继续执行动作。固件仍上报碰撞时，脚本会归档故障，自动回零并在吸头架处核对吸头状态，按需退头后重试被中断的循环。碰撞重试不受 `--max-auto-recoveries` 限制。
- 启动回零或首次停车遇到其他故障时，进程暂停在第 0 轮，人工确认后恢复并开始第 1 轮。参数、型号、序列号和工装范围检查失败时仍退出。
- 明确识别为柱塞 P_L 丢步或位置丢失时，停止运动、归档故障，自动 home 左侧 Z/P 和系统 Q，再返回系统退头高度，正常退掉当前吸头，重新执行未完成的那一轮。
- 自动恢复保留吸头装载状态直到正常退头完成，避免未退头就再次取头，也避免在 Z 高位退头散头。
- 柱塞位置故障在同一轮默认最多自动恢复 3 次，每次停止后等待 1 秒再 home；成功完成一轮后该轮重试次数清零。home/恢复过程失败、停止请求失败、超过次数，或其他未识别的故障会暂停，进程继续运行。
- 急停、编码器无效及其他运动故障按所选故障策略处理。完成轮数只统计执行完全部动作的循环。
- Ctrl+C 和 SIGTERM（例如普通 `kill PID`）按主动中断处理，保存 `interruption.json`，正常清理退出，不把取消操作记成移液器故障。
- 同一台机器上的第二个新版 96CH 脚本不能接管正在运行或暂停的进程。

后台运行示例

```bash
nohup python3 -u -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
  --pipette 1000 --cycles 10000 --progress 1_4 --check-tip \
  --fault-policy continue --max-auto-recoveries 3 --home-interval 50 \
  > /data/logs/ninety_six_rail_lifetime_test.log 2>&1 < /dev/null &
```

`--fault-policy auto-home` 保留原有的柱塞自动恢复逻辑，额外采样异常仍暂停。
`--fault-policy pause` 关闭自动 home，循环故障转人工恢复。`--fault-policy stop` 在故障后退出。
仿真默认使用 stop；测试新策略时显式传入 `--fault-policy continue`。
`--max-auto-recoveries` 设置每个未完成轮次的自动恢复上限，`--recovery-delay` 设置停止后等待秒数。
`--read-retries 0` 可关闭查询重试。初始化配置错误仍退出并说明原因。

## 取头接合速度

`--connect-speed` 单独限制从吸头架顶部到 Q 装头前的 Z 下降速度，单位为 mm/s。
省略时沿用 Z 速度，指定时取该值和 Z 速度的较小值。接近、回撤和其他 Z 动作仍按原速度执行。
该参数保留原取头深度、Q 装卸头动作、柱塞行程和吸排液设置，可能改变每轮耗时。
例如在 Z 速度为 35 mm/s、接合行程为 7 mm 的工装上，`--connect-speed 10` 只将这 7 mm 降至 10 mm/s。

`summary.json` 中的 `resolved_connect_speed_mm_s` 是实际使用的接合速度设置。
取头阶段的故障记录包含 `pickup_substep`、`last_z_move` 和 `last_z_position`。
最后一次有效反馈可能来自动作之前，不能据此推断故障发生的精确位置。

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

`summary.json.read_warning_count` 统计跳过的额外采样和吸头检测次数。
`tip_read_retries` 和 `tip_checks.read_errors` 分别在发生时记录吸头传感器重试次数和缺失读数次数。
在 `recovery_events.jsonl` 中查找 `read_warning` 可定位轮次、阶段、来源和异常详情。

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
