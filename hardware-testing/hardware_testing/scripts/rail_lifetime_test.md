# 移液器本体寿命测试记录

适用于 `eight_channel_rail_lifetime_test.py` 和
`ninety_six_rail_lifetime_test.py`。被测对象是移液器内部柱塞导向和传动机构；
8 和 96 通道均使用 Z 轴辅助装头，Z 不纳入柱塞诊断行程统计。

## 运行

8 通道通过 `--mount left` / `--mount right` 选择安装位，默认仍为左侧。
右侧仅使用 `Z_R` 和 `P_R`，右侧系统安装/喷嘴偏移用于高度换算，传感器也读取
右侧移液器。左侧缺失或位置无效时不会回退到左侧运动。运行前会检查所选侧
的型号和电机是否存在；同时挂载 96 通道时会拒绝启动，避免系统回零流程加入 Q。
96 通道仅支持左侧（系统 Q 装卸头机构位于左侧），使用 Z_L/P_L/Q，
没有 `--mount` 参数，不发送 X/Y 或其他安装位的移动和回零命令。

右侧先运行一轮：

```sh
python3 -u -m hardware_testing.scripts.eight_channel_rail_lifetime_test \
  --mount right --pipette 1000 --cycles 1 --progress 1_4 --check-tip
```

右侧后台长测：

```sh
mkdir -p /data/logs
nohup python3 -u -m hardware_testing.scripts.eight_channel_rail_lifetime_test \
  --mount right --pipette 1000 --cycles 10000 --progress 1_4 --check-tip \
  > /data/logs/eight_channel_rail_lifetime_test_right_1_4.log 2>&1 < /dev/null &
```

8 通道结果目录增加 `_left` / `_right` 标记，汇总记录 `mount`、`z_axis` 和
`plunger_axis`，子动作 CSV 的 `axis` 为实际使用的 `P_L` 或 `P_R`。

在既有 OT-3 工装控制环境中运行。例如：

```sh
python -m hardware_testing.scripts.eight_channel_rail_lifetime_test \
  --pipette 1000 --cycles 10 --check-tip

python -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
  --pipette 200 --cycles 10 --check-tip
```

8 通道省略 `--pickup-height` 时，按所选型号对应的官方 Flex 吸头架（1000/50 µL）
直接放在标准 OT-3 地板高度面上计算装头位置，不要求真实槽位。无适配器或
垫高时，定义中的吸头顶部高度为 99 mm；通过系统安装偏移、无吸头喷嘴偏移及
机器人坐标变换换算为所选侧的 Z_L 或 Z_R。1000 µL 型号在系统默认配置下约为 151 mm，
不是把台面高度 99 mm 直接当机器坐标使用。结果写入日志及 `summary.json` 的
`pickup_geometry`。非标准高度仍可显式传入 `--pickup-height` 覆盖；系统校准
含有 X/Y 对 Z 的倾斜修正而固定工位坐标未知时，需要使用实测机器高度。

96 通道也自动计算高度，默认使用所选型号对应的官方 1000/200 µL 吸头架，
叠放在官方 `opentrons_flex_96_tiprack_adapter` 上，适配器直接落在标准 OT-3
地板高度面。定义中吸头架高 99 mm，适配器高 132 mm，重叠 121 mm，
吸头顶部距地板为 **110 mm**；这不是 Z_L 机器坐标，脚本仍通过系统偏移换算。
非标准安装可用 `--pickup-height` 指定吸头架顶部对应的机器坐标。

8 通道设置 `--z-lift-every 1` 时，装头后抬升到整支吸头离开支架的位置：

```text
safe_machine_z = pickup_machine_z - full_system_tip_length - clearance
```

8 通道固定孔位工装可用 `--z-lift-every` 减少大幅抬升：

- `1`：保持每轮装头后完整吸头净空、退头后高位停车。
- `0`（默认）：每轮仅在架顶附近的工作、退头高度间短行程运动，不额外大幅抬升。
- `N`（例如 `100`）：采用短行程工作，每 N 个循环在退头后抬到完整净空高度一次。

短行程工作高度按系统回架位置及喷嘴间隙计算；1000 µL 默认配置约为 Z=141 mm，
完整抬升高度约为 Z=45.4 mm。吸头仍在原架孔内，要求工装在这个高度提供液路。
系统压装/回撤始终保留，不能取消 8 通道装头必需的短行程 Z 动作。
`--safe-height` 继续控制启动及周期性大幅抬升的目标，不覆盖短行程工作高度。
启动仍回零并抬到安全高度一次；周期抬升计数从本进程第 1 个循环开始。
异常不自动抬升：Z 位置无效、碰撞或编码器失效时先停止并保存证据。
周期性抬升不会回零，也不保证修复位置状态异常。

例如在其余启动参数后添加 `--z-lift-every 100`；summary 记录该间隔、
工作高度、`full_z_lifts`（不含启动）及 `last_park_full_lift`。

**96 通道固定工装默认使用系统回架退头高度作为装头后、吸液、吐液、退头和停车的位置。**
吸头允许仍在原来的孔位内，不要求整支吸头拔出吸头架。装头/Q 对接完成后上抬到此位置，
然后执行移液和退头；无需每轮先抬到接近 Z 原点的位置。
96 通道 `--clearance` 为喷嘴端面至架顶的最小间隙（默认 10 mm）；若系统回架高度
的喷嘴间隙不足此值，工作和停车位置会再向上调整，退头位置仍使用系统值。
8 通道默认短行程模式的 `--clearance` 为喷嘴端面至架顶的最小间隙；
`--z-lift-every 1` 时表示整支吸头脱离架顶后的额外间隙。

退头位置按官方吸头长度、系统最新吸头重叠量和 return-tip 比例计算：

```text
effective_tip_length = rack_tip_length - system_tip_overlap
eject_machine_z = pickup_machine_z - effective_tip_length + rack_tip_length * return_tip_scale
```

这与协议引擎 `well.top(-rack_tip_length * return_tip_scale)` 的吸头末端位置一致。
96CH 1000 µL 装头顶部 Z=140 mm、Q 对接 Z=147 mm；测试机当前系统 return-tip 比例
为 0.69 时，默认工作/退头/停车 Z≈120.574 mm（系统默认比例 0.71 时约 122.486 mm）。
按机器实际配置计算，不固定写死坐标，也不使用照片推算坐标。

可用 `--safe-height` 覆盖工作/停车机器坐标，0 表示 Z 原点；不改变系统退头高度。
Z 机器坐标向下为正，数值越小位置越高。8 通道启动/周期性大幅抬升仍要求完整吸头净空；
96 通道要求喷嘴与架顶保持 `--clearance` 间隙，所有端点必须在轴行程内。

`summary.json.pickup_geometry` 记录各位置、safe_height_source、full_tip_clearance_required、
nozzle_above_rack_at_safe_height_mm 和 tip_end_above_rack_at_safe_height_mm。
最后一项为负值表示吸头末端仍在架顶下方，在 96 通道固定孔位工装中是允许的。
工装需在所选工作高度供液，吸头架应保持与喷嘴阵列对准，且无遮挡回架路径。
软件几何检查无法验证未知的工装突出物或吸头实际是否脱落。

省略 `--volume` 时，每通道按所选型号最大量程
吸液和吐液；手动传入时仍不能超过最大量程。添加 `--simulate` 仅验证软件流程，
不产生实测机械或液量数据。可用 `--output-dir` 指定报告根目录。
省略 `--cycles` 时默认运行 10000 次，显式指定时使用传入的循环次数。

两个脚本都加载工装已保存的系统机器人配置。8 通道装头的压装次数、递增距离、
压装速度和电流来自系统移液器定义及当前吸头/喷嘴配置；装头动作未指定速度
时使用系统 Z 轴速度，不使用工装接近速度代替。吸液速度、体积到柱塞位移的
换算、加速度和电流使用系统原生吸液规划；`--rate` 默认 1，不缩放系统流速。
显式传入 `--rate` 仍会缩放系统流速。吸液前柱塞准备采用系统 P 轴速度及原生
消隙距离/准备电流。`--z-speed` 仅控制工装接近、液路定位和退头后的停车运动。
固定工装使用换算或显式指定的装头高度及固定液路位置，不执行整机 X/Y
摇动或台面定位。默认工装接近、液路定位和停车运动使用系统 Z 轴正常速度
（当前默认配置为 100 mm/s），可通过 `--z-speed` 显式覆盖；系统压装速度仍
单独来自原生装头配置，不会用接近速度强行替代。实际接近速度写入
`summary.json` 的 `resolved_z_speed_mm_s`。
96 通道的接近、对接和抬升同样默认使用系统 Z 速度；Q 机构的速度、电流和
行程按系统 96 通道装头/退头规划执行。两者的柱塞准备按系统条件进行消隙；有湿吸头且柱塞在 bottom 以下时，
返回 bottom 使用系统吸液速度，其余准备使用系统 P 轴正常速度。
吸排液速度、电流、加速度及位移由系统原生规划给出。

### nohup 后台运行并保存日志

```sh
mkdir -p /data/logs

nohup python3 -u -m hardware_testing.scripts.eight_channel_rail_lifetime_test \
  --pipette 1000 --cycles 10000 --progress 1_4 --check-tip \
  > /data/logs/eight_channel_rail_lifetime_test_1_4.log 2>&1 < /dev/null &

nohup python3 -u -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
  --pipette 1000 --cycles 10000 --progress 1_4 --check-tip \
  > /data/logs/ninety_six_rail_lifetime_test_1_4.log 2>&1 < /dev/null &
```

以上是两套工装各自的命令；同一个控制端一次只运行一个硬件测试。
`-u` 让标准输出和错误及时写入日志。8 通道命令默认采用上述标准高度自动换算。
8 通道 50 µL 型号使用 `--pipette 50`，96 通道 200 µL 型号使用 `--pipette 200`。

`--progress` 支持 `1_4`、`1_2`、`3_4`、`1_1`；`1` 等同于 `1_1`。
这是本次测试的寿命阶段标签，不会自动计算或修改 `--cycles`，也不会自动续跑。
标签写入结果目录后缀 `_progress-1_4` 以及 `summary.json` 的 `progress` 和
`parameters.progress`。省略时默认为 `1_4`（1/4 寿命阶段）。

查看实时日志：

```sh
tail -f /data/logs/eight_channel_rail_lifetime_test_1_4.log
tail -f /data/logs/ninety_six_rail_lifetime_test_1_4.log
```

## 协议执行顺序

每轮按系统硬件 API 的取头/移液/退头语义执行，并保留工装固定液路：

1. `PickUp`：取头前将空柱塞定位到 bottom 并按条件消隙，再装吸头并抬升到工作高度（8CH 默认短行程架顶附近，96CH 默认系统回架退头高度）。
2. `Prepare`：已装头后再次执行系统吸液准备，完成后才设置 ready_to_aspirate。
3. `Aspirate`：按系统规划吸液，并更新逻辑体积。
4. `Dispense`：按系统全量吐液规划执行，使用默认 push-out（不是额外 blow-out），逻辑体积归零。
5. `Eject`：先在安全高度按系统复位柱塞，再下降到系统回架位置，将吸头插入原孔位，执行原生柱塞退头或 Q 退头。
6. `Park`：退头结束后到达停车位置，再进入下一轮；96CH 默认停车位与退头位相同。

工装不执行整机跨槽位移动或 X/Y 摇动。液体必须在**装头后的安全高度**
供给；不能仅靠执行吸液动作保证液体实际进入吸头。位置见
pickup_geometry.liquid_machine_z_mm。

## 96 通道老化后电流测试

默认在本次指定循环全部完成、退头停车且老化报告保存后，原位执行电流测试。
不移动 X/Y/Z，不要求输入操作员或确认指示灯。老化中断、失败或仍在保护暂停时不会启动。
老化阶段原有的故障恢复确认仍然有效。使用 `--skip-current-test` 可单独运行老化。

已经完成老化的工装可用以下命令单独补测。工装应已停在安全位置，喷嘴无吸头、无液体。
P200 使用 `--pipette 200`。加 `--simulate` 可模拟执行。

```sh
python3 -m hardware_testing.scripts.ninety_six_rail_lifetime_test \
  --pipette 1000 --current-test-only
```

电流阶段独立检查退头状态，即使未启用老化的 `--check-tip` 也会读取传感器。
传感器未确认 ABSENT、反馈缺失、超时或首个不合格项会停止测试并保留已有数据。
`--action-timeout` 分别限制预检和每组完整往返的时间，单位为秒。

| 轴 | 运行电流设定值（A） | 速度（mm/s） | 自动判定 |
| --- | --- | --- | --- |
| P_L 柱塞 | 0.8、0.7、0.6 | 5、15、22 | 回零、到达 blow-out 和返回 0 时，电机位置、编码器位置和目标两两偏差均小于 0.1 mm |
| Q 夹爪 | 1.5、0.7 | 8、12 | 回零、退回 0.25 mm、到达 29.8 mm、返回 0.25 mm，控制器位置偏差小于 0.1 mm，最后重新回零 |

电流字段记录驱动设定值，未采集实际耗电。Q 的 0.1 mm 是本脚本使用的控制器位置检查阈值，
尚未实机验证。Q 缺少独立的左右限位灯读数，`q_endstop_leds` 固定为 `NOT_VERIFIED`。
运动 PASS 不能证明双侧指示灯功能或夹爪机械对齐。原装配 QC 的人工检查入口保持不变。

电流报告在本次运行目录的 `current_test/` 下独立保存。
`current_results.csv` 每组一行，含设定值、速度、各位置反馈、最大偏差及失败步骤。
`current_summary.json` 记录 SN、阶段、计划和通过组数、`motion_result` 及异常。
电流失败时脚本报错退出，老化报告仍为已完成，电流动作不计入老化循环或行程。
单独补测创建新目录，只写电流报告。

## 输出文件

每次运行创建独立目录：

| 文件 | 内容 |
| --- | --- |
| `samples.csv` | 每个阶段一行，保留原有字段，并新增位置来源、采样时间、阶段耗时和结构化错误 |
| `plunger_moves.csv` | 每个 P_L 子动作一行，包含无位移动作及失败动作 |
| `summary.json` | 参数、SN、循环计数、最终状态、累计行程及分动作参考统计；8CH 格式版本为 4，96CH 为 8 |
| `fault.json` | 仅异常时生成，包含失败阶段、最后已知位置、最后一段柱塞动作、异常码/详情及调用栈 |

`samples.csv` 中的 `plunger_sample_source`：

- `fresh_phase_end`：阶段结束后成功取得并检查的位置。
- `last_known`：故障前最后一次取得的位置，时间见 `plunger_sample_elapsed_s`；
  不保证是故障发生位置，必须与子动作记录一起判断。
- `unavailable`：尚未成功取得任何柱塞位置。

## 柱塞子动作

| 阶段 / step | 动作 |
| --- | --- |
| `PickUp、Prepare、Eject / BacklashTakeup` | 按原生条件和配置进行消隙运动 |
| `PickUp、Prepare、Eject / BottomReturn` | 返回柱塞 bottom |
| `Aspirate / LiquidStroke` | 吸液行程 |
| `Dispense / LiquidStroke` | 系统全量吐液（含默认 push-out） |
| `Eject / EjectPress` | 8 通道柱塞退头 |
| `Eject / EjectReturn` | 8 通道退头后柱塞返回 |

当前默认配置下，8 通道每轮通常 9 行，96 通道 1000 µL 每轮通常 7 行、
200 µL 每轮通常 8 行。
准备动作遵循系统条件判断，实际行数随起点和配置变化。柱塞数据来自所选侧的 P_L/P_R。
装卸头使用 Q 的 96 通道
不会把 Q 行程计入柱塞行程。初始回零不计入子动作行程；此统计也不是产品从
出厂起的累计里程。

主要字段：

- `target_mm`、`start_*_mm`、`end_*_mm`：目标以及动作前后电机/编码器位置。
  `direction` 为机器坐标的正向、负向或不动，不表示液体流向。
- `start_*_valid`、`end_*_valid`：反馈有效状态。即使无效也尽可能保留收到的数值，
  无效值不能作为可靠位移。
- `end_error_mm`：终点电机位置减编码器位置。
- `end_max_position_error_mm`：终点的电机/编码器差、目标/编码器差、目标/电机差
  三者绝对值的最大值；**不是运动过程中的峰值误差**。
- `end_sample_available`：是否取得动作后的反馈。底层运动报错或超时后不再额外
  请求反馈，以免推迟停止；此时终点字段为空，不用动作前的位置填充终点。
- `last_known_*`：最后已知反馈及其采样时间，可能来自动作前。
- `move_duration_s`：等待底层运动命令返回或取消的耗时，含通信和调度开销，
  并非纯机械运行时间。未下发运动时为空。
- `duration_s`：整个子动作调用耗时，包含位置读取和检查。
- `speed_mm_s`、`acceleration_mm_s2`、`run_current_setpoint_a`：命令或配置设定值；
  电流字段不代表实测电流、力矩或摩擦力。
- `commanded_travel_mm`：已下发运动的目标与起点电机位置之差的绝对值。
- `observed_encoder_travel_mm`：前后编码器有效时，两端位置差的绝对值；
  不包含途中轨迹、振动或反复运动，缺少有效反馈时为空。
- `cumulative_*_travel_mm`：本次运行以上两种行程各自的累计值。
- `status`：`OK` 为动作及位置检查通过，`SKIPPED` 为无需下发运动但检查通过，
  `FAIL` 为动作失败。`SKIPPED` 不计入行程和成功运动参考值。
- `error_details_json`：底层提供的错误码、名称、详情及嵌套异常；底层没有提供的
  原始固件信息不会被推测补齐。

`--check-tip` 在两个脚本中都仅记录传感器状态，不再因状态不匹配停止测试。
`PickUp` 期望 `PRESENT`、`Eject` 期望 `ABSENT`；不匹配时日志打印 WARNING，
阶段 CSV 的 `status` 为 `WARN`，增加 `tip_expected`、`tip_actual`、
`tip_check_result`（MATCH/MISMATCH）字段。其他阶段为 NOT_SAMPLED，未启用
检查时为 NOT_CHECKED；每阶段独立记录，不复用上一阶段的检测结果。
`summary.json.tip_checks` 累计 matched/mismatched 次数。即使状态不匹配，
程序仍按预定动作更新逻辑吸头状态并继续吸排液；完成循环不代表物理吸头安装
或实际移液成功。传感器状态匹配不作为运动合格判据。

8 通道在电机堵转、位置超差、超时以及通信或硬件读取异常时保存故障记录并停止。
96 通道实机默认使用 `--fault-policy continue`。额外采样超时及部分吸头传感器异常记为
`WARN`，缺失的吸头读数标记为 `READ_ERROR`。明确的柱塞位置故障会尝试自动恢复，
其他运动故障暂停等待确认。详见[96 通道异常处理](rail_lifetime_recovery.md)。
动作超时会在子动作中记录 `CancelledError`，外层阶段和 `fault.json` 记录
`TimeoutError`，两者是同一次超时在不同调用层的表现。

## 参考值和判定范围

`summary.json` 的 `plunger_motion.steps` 按阶段和子动作分组，保存成功/失败/
跳过次数、已记录的最大终点误差，以及第一次成功且实际下发运动的参考值。

`baseline_encoder_delta_mm` 为当前终点编码器位置与该参考终点的差。
`baseline_duration_delta_s` 仅在起点、目标、速度、加速度和电流设定均与参考值
匹配时提供，避免把行程不同误判成速度变化。首轮消隙动作的起点可能与后续
循环不同，因此其耗时差可能为空。

这些参考值仅来自本次运行，**不代表已验证的健康移液器基线**。健康基线和
滑轨合格阈值需要通过指定健康样机、型号、速度、电流、工装和温度等受控条件
实测确认。当前不自动给出“滑轨合格”或“滑轨损坏”的结论。

`--position-tolerance` 默认值为 0.5 mm。8 通道以此作为运动停止阈值。96 通道老化期间关闭堵转检测，有效的 Z 或柱塞反馈超差时记录告警并继续。如果固件仍以碰撞错误中断动作，脚本会自动回零、在吸头架处检查吸头并按需退头，然后重试本轮。只有完整执行的循环计入完成数。

累计行程中，`moves_without_valid_travel_feedback` 大于 0 表示存在无法计算
可靠编码器位移的已下发动作，累计观测行程不完整。失败动作的命令行程不等于
实际完成行程。

`volume_ul` 仍是软件状态。位置正常不能证明吸排液准确、各通道一致或气密性
正常；这些故障需要压力、称重或其他独立测量。

## 高位退头散头故障（2026-12-12）

旧版在安全高度直接退头，吸头可能散落在架顶，下一轮下降取头时触发碰撞。
`--check-tip` 的 ABSENT 只能证明传感位置已脱头，不能证明 96 支吸头已全部落回原孔。
已改为系统回架退头；96CH 进一步按工装需求复用退头高度进行吸吐液和停车。若已发生散头，运行前应人工清除架顶及喷嘴残留吸头，
检查吸头、喷嘴和工装，换用排列完好的吸头架；软件不能自动整理散乱吸头。
应先用 `--cycles 1 --check-tip` 观察装头后上抬、工作位置和退头，再验证多轮重复。

## 8CH 取针阶段 Z 位置无效（2026-12-12）

192.168.6.73 上一轮在第 14433 次 PickUp 读取 Z_R 状态时报 POSITION_UNKNOWN，
完整完成 14432 次；此前 P_R 子动作均无失败，最大已记录位置误差约 0.005 mm。
该记录说明停止通道是 Head 右 Z，不支持将其判为柱塞滑轨丢步。
旧故障文件没有保留失效瞬间的 Z 数值，不能据此区分接触后的状态失效、机械阻力或驱动问题。

8CH 对刚完成预期接触压装的 Z 状态增加一次有限重新同步：只有电机位置无效、
编码器有效、反馈有限且处于刚下发压装行程（加位置容差）内才允许。
只更新所选 Z 的电机位置估计，不重发动作、不自动回零；重新读取后仍无效则停止。
每次运行最多 3 次额外同步，计入 summary 的 z_contact_resync_count，保留
last_z_contact_resync。普通接近/回撤异常、编码器失效、硬件报错及通信超时不进入此恢复。

summary/fault 增加 last_z_position、last_z_move 和 pickup_substep，记录位置有效标志、
命令目标及具体压装步骤。这些字段用于解释工装辅助轴故障，不作为移液器滑轨合格判定。
此优化针对特定接触状态问题，不能保证避免真实机械或电子故障。
