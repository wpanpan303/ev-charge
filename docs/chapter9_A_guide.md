# A的设备引擎与真实事件回放

本次完成A负责的唯一仿真时钟、设备电量积分、人工三车验收、真实事件回放及交接包。B的策略和网关、C的云端和页面仍由各自实现；当前没有宣称G1完整闭环通过。

## 先运行人工样例

在自己的项目根目录打开PowerShell。A当前目录为`D:\传感网与物联网技术\ev-charge`。

```powershell
.\.venv\Scripts\python.exe -m src.edge.main --check-config
.\.venv\Scripts\python.exe -m src.edge.main --fixture-demo
```

第二条应显示3个会话、交付总量7kWh、峰值6kW。人工三车配置放在`data/fixtures/three_cars_case.json`，会话在`three_cars.json`。两者明确属于人工验收；项目默认`base.yaml`仍为单车7kW、容量60kW，没有改成测试值。

手算过程见`chapter9_manual_expected.md`：A车09:30累计2kWh后拔枪，C车09:40达到1kWh，B车10:10达到4kWh，运行继续处理至11:00最后拔枪。完成需求后仍可占桩，实际功率为0。

## 再运行真实事件

```powershell
.\.venv\Scripts\python.exe -m src.edge.main --replay-real
```

该入口核对原始文件、manifest与私有事件哈希，使用统一配置及现有真实事件。真实数据缺失或不匹配会明确失败，不自动改用人工样例。

为了独立验收A的物理模型，当前只向公开快照中首辆待充车辆提供固定测试功率，其余为0。这个发生器不读取未来拔枪或历史交付量，不是B的EDF、均分或LP，也不产生正式调度性能结论。

## 一次完成全部验收

```powershell
.\.venv\Scripts\python.exe -m src.edge.check_model --check
```

验收包含人工手算、真实事件、能量守恒、重复运行及全部回归测试。结果在`runs/chapter9/model_check.json`和`model_check.md`。实际测试数量以本次报告为准。
同时生成`runs/chapter9/A_device_handoff.zip`，包含A源码增量、人工样例、接口文档和三个消息实例。包内有SHA256清单；以第5/7章已同步的项目为基础合并，不包含B/C的模块、真实私有事件、令牌或虚拟环境。

每种回放分别保存在`runs/chapter9/fixture/`和`runs/chapter9/real/`：

| 文件 | 内容 |
| --- | --- |
| `trace.jsonl` | 每段实际功率、供电时长、新增交付量和电网侧电量 |
| `commands.jsonl` | 已接受的设备计划，含运行ID、快照序号和有效期 |
| `decisions.jsonl` | 决策时刻、序号及触发原因 |
| `execution_reports.jsonl` | 实际执行状态，供C对接遥测 |
| `sessions.jsonl` | 已实际拔枪的会话封存结果 |
| `summary.json` | 测试场景、结果和产物哈希 |
| `example_snapshot.json`、`example_plan.json`、`example_execution_report.json` | 三人核对消息结构的实例 |

原始JSON、统一配置和依赖锁不会由模型验收修改。重复运行会重建这些验收输出；正式批量实验和唯一run_id管理由后续实验编排接入。

## 引擎如何计算

`SimulationEngine`持有唯一仿真时钟；`PrivateEventStream`保存唯一会话目标与已交付电量；`device.py`只算本段数学增量，不保存第二套能量状态。

每次取控制点、私有事件、容量变化、计划失效和目标完成中的最近时刻。先把上一段功率积分到该时刻，再处理同刻拔枪、容量、接入和申报更新，最后生成一次新快照。整个分段先在独立状态上验证，失败时不留下半段电量或新旧时钟混合状态。

每个新决策点撤销旧段功率，等待新计划；此时功率为0。这是A设备的安全暂停，不是B的断云EDF接管。`advance_to(t)`若直接跨过多个决策点而未提交新计划，第一个边界以后会保持0。内存联调应使用`run_until(t, controller)`逐点续计划；真实MQTT联调时由B/C在每次新快照后送回计划。

时长单位是秒，电量增量为`功率kW × 秒数 / 3600 × 效率`。完成需求时截断；已交付量不会因为目标调低而倒扣。时间分辨率为1微秒，极短正完成时长至少推进1微秒，电量仍按剩余需求截断。

## A交给B和C什么

详细约定见`chapter9_interface_handoff.md`。`PowerPlan`已实现严格字段校验与不可变功率映射，既有`PublicSnapshot`第1版字段保持不变。新增接口目前是A侧可运行提案，需三人评审后共同冻结。

- A每个决策点仅生成一次快照。重复读`snapshot()`得到同一对象、同一序号。
- B只接收公开快照，输出经网关处理的`PowerPlan`；未列出的当前车辆功率为0，不继承旧命令。
- A防御性拒绝旧运行/旧快照、过期、重复命令、非递增版本、未知会话、等待或完成车辆非零功率以及越限计划，不替B执行限额分配或缓存ACK。
- C读取执行报告的`actual_power_kw`和实际`state`展示设备；快照是该决策点的需求输入。`execution_seq`区分同一快照下的不同执行记录，C可用`(run_id, execution_seq)`去重。
- `next_decision_time()`包含私有未来事件时间，只允许执行器用来推进，不放进策略参数或遥测。

你下一次三人联调需要B提供策略/网关入口，C提供消息接入与日志保存，再核对状态、指令、回执和电量是否成闭环。A现有功率轨迹和三个示例消息可以直接用于这次接口评审。
