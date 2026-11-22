# 第9章A侧设备引擎接口交接提案

本页交付A侧设备模型、唯一仿真时钟、公开快照及执行轨迹的对接约定。它承接第5章已使用的`PublicSnapshot` v1，并按第8/13章字段方向实现独立`PowerPlan`接口。下文方法与字段对应本次A实现；B、C尚需逐项确认，不能将本文写成全组已冻结接口或已通过G1。

本阶段不实现B的调度、命令网关裁剪、幂等ACK或fallback，也不实现C的MQTT、数据库或看板。人工功率发生器只用于验收A的设备与引擎。

## 1. 模块责任

| 内容 | A提供 | 对方负责 |
| --- | --- | --- |
| 数据回放 | 私有接入、申报、拔枪事件；当前模型状态 | B/C不得读取完整私有事件文件 |
| 唯一时钟 | `advance_to`推进及`next_decision_time`选取下一决策时刻 | B/C不得另起一套仿真时间或以墙钟冒充仿真秒 |
| 公开状态 | 决策点生成一次并缓存的`PublicSnapshot` v1 | B使用快照计算；C序列化并校验同一份快照 |
| 控制计划 | 独立`src/common/control.py`中的`PowerPlan`及设备执行入口 | B完成策略与网关校验后提交计划 |
| 防御检查 | `apply_validated_plan`再次检查时效、快照及物理约束，非法整单拒绝 | B负责进入该入口前的计划整理、裁剪、幂等与fallback |
| 实际执行 | 精确功率积分、完成/拔枪停供、实际轨迹与`ExecutionReport` | C按实际执行报告展示和落库，不拿计划值替代实际值 |

`apply_validated_plan`中的“validated”表示调用方应已完成B网关校验，并不表示A跳过防御检查。A侧不自动修正不合法计划，检查失败不允许半数车辆已更新、半数仍为旧命令。

## 2. PublicSnapshot v1保持不变

现有`src/common/schemas.py`是公开状态的字段来源。本阶段不往v1中增添实际功率、完整计划、未来事件或下一事件时间。

顶层白名单：`schema_version`、`run_id`、`snapshot_seq`、`sim_time_utc`、`capacity_kw`、`control_period_seconds`、`vehicles`。

车辆白名单：`session_id`、`station_id`、`connection_time_utc`、`target_energy_kwh`、`delivered_energy_kwh`、`requested_departure_utc`、`max_power_kw`、`state`。

车辆状态使用现有`WAITING`、`QUEUED`、`CHARGING`、`TARGET_MET`。实际完成后仍占桩的车辆可以继续出现在快照中；真实拔枪后移除。首次有效正目标前保留占桩，但目标与申报离站为空、功率为0。

每个决策点先结算已发生的模型交付，再释放同刻已发生事件，最后生成一次快照。B、C共享该缓存快照；不得分别调用一个会增长序号的新建快照操作。提交计划后产生的新实际执行信息通过执行报告发送，不回写已经发出的不可变快照。

申报离站虽然可能晚于当前时刻，但它是用户已经提交的信息，可以公开。真实未来拔枪、未来用户修改、尚未接入车辆、下一事件/下一决策时间、历史实测最终电量及历史电流/pilot仍留在A私有侧。

## 3. 独立PowerPlan v1提案

由`src/common/control.py`定义，与`PublicSnapshot`分别维护版本。`PowerPlan`是不可变对象，`to_dict()`返回独立字典，`from_dict()`严格拒绝缺失或额外字段。B/C后续仍须确认这些A侧接口约定。

| 字段 | 提案语义 |
| --- | --- |
| `schema_version` | 整数1，不能用布尔值代替 |
| `run_id` | 必须匹配正在执行的运行 |
| `command_id` | 非空命令标识，便于B/C关联日志与ACK |
| `snapshot_seq` | 对应A当前缓存决策快照，不能引用旧快照 |
| `plan_version` | 正整数，在同一run内必须递增；A拒绝非递增版本，B负责重复消息的缓存幂等ACK |
| `valid_from_sim` | 带UTC时区的仿真生效时间 |
| `expires_at_sim` | 带UTC时区的仿真过期时间，必须晚于生效时间 |
| `power_kw` | `session_id → kW`映射，数值有限且非负；不是电量、桩电流或历史pilot |

有效区间采用`[valid_from_sim, expires_at_sim)`；到过期时间即不再有效。示例仅表示09:00这一决策点的人工验收计划：

```json
{
  "schema_version": 1,
  "run_id": "fixture_manual_three_cars",
  "command_id": "manual-0001",
  "snapshot_seq": 1,
  "plan_version": 1,
  "valid_from_sim": "2019-05-01T09:00:00Z",
  "expires_at_sim": "2019-05-01T09:05:00Z",
  "power_kw": {
    "fixture_A": 4.0,
    "fixture_B": 2.0
  }
}
```

示例没有C，因为09:00它尚未接入。`power_kw`以会话ID绑定当前车辆，避免同一桩换车后沿用旧会话命令。A已实现完整覆盖语义：没有列出的当前车辆功率为0，不继承旧功率；空映射表示全部当前车辆为0。B需要确认并使用同一约定。

## 4. A执行入口的防御边界

收到B已校验计划后，A至少再次检查：

1. schema、运行ID和字段白名单正确，功率不是布尔、NaN或Infinity。
2. 当前仿真时刻位于有效区间，`snapshot_seq`匹配当前缓存决策快照。过期或引用旧状态的命令不能套用到新车辆上。
3. 映射只涉及当前连接的会话；等待需求、取消或已满足目标的车辆不能获得正功率。
4. 每车功率不超过其模型上限，总功率不超过当前站级限额。
5. `command_id`在同一run内不得重复，`plan_version`必须严格大于该run已接受的最近版本。A拒绝重复提交，不生成或缓存幂等ACK。
6. 任一项失败时以`ValueError`整单拒绝并给出原因，由调用方记录与回执；不在A入口做比例裁剪，不偷偷调用某个策略作为补救。

计划有效期、旧版本及拒绝后的处理必须与B明确分工：B的网关负责幂等、ACK、裁剪与fallback。A在决策边界清除上一段功率与计划，等待新快照的新计划；不自动运行EDF或均分，也不把旧计划延长。这是确定的设备执行契约，不是断云fallback。到达新决策点后，即使旧计划原定过期时间尚未来临，它也不会继续沿用。不能把未实现的B降级机制写成A已经完成。

物理执行仍有最后的精确停供：即使计划尚未过期，只要模型目标达到或真实拔枪发生，就立即停止该会话供电。该停供是设备模型约束，不是对非法计划进行网关裁剪。

## 5. 唯一时钟、缓存与实际执行报告

引擎类位于`src/edge/engine.py`，构造接口为：

```python
SimulationEngine(
    private_events, *, run_id, capacity_kw, max_vehicle_power_kw,
    control_period_seconds=300, efficiency=1,
    enforce_site_cap=True, capacity_events=(),
)
```

`private_events`和`capacity_events`由A驱动器保存，不传给controller或C。正式受限场景使用`enforce_site_cap=True`；关闭站级上限只能用于明确标注的无约束离线参考，不能据此宣称满足站级容量。

| 方法 | 返回与调用约定 |
| --- | --- |
| `start(at=None)` | 启动并返回当前决策点缓存的`PublicSnapshot`；应先启动，再读快照或推进 |
| `snapshot()` | 重复调用返回同一个缓存对象、同一`snapshot_seq`，不会自行推进时钟 |
| `advance_to(at)` | 按实际边界分段推进，返回终点缓存快照；时间不得倒退 |
| `next_decision_time()` | 返回严格晚于当前时刻的UTC字符串，只供A执行器推进 |
| `run_until(at, controller)` | 内存联调驱动；逐个边界调用controller并补计划，返回终点缓存快照 |
| `apply_validated_plan(plan)` | 接收`PowerPlan`，防御检查后完整替换当前计划，并返回执行报告字典 |
| `execution_report()` | 返回当前实际执行报告，供C读取实际功率 |
| `trace()` | 返回已发生分段执行轨迹的独立副本 |
| `command_log()`、`decision_log()` | 分别返回已接受计划、已经历决策的独立副本 |
| `completed_sessions()` | 返回已经真实拔枪、完成结算的会话副本；仅达到目标但仍连接的车辆仍在当前状态中 |
| `telemetry_log()` | 返回已生成执行报告的独立副本 |

`advance_to`在控制点、已发生会话事件、容量变化、目标完成及计划有效期边界分段，结算实际持续秒数，不跨过拔枪或目标完成多供电。每到决策点先清零并生成一次新缓存快照。若调用方一次跨越多个边界却未补计划，只有首个边界之前按已接受计划执行，其后保持0；即使直接推进到11:00，也不等于自动跑完手工时间表。

`next_decision_time()`可能由私有未来事件推导，不得提前发给B/C。它不是“仿真已结束”的判断器：即使车辆已空，常规控制时钟仍可有下一个时间；驱动器须显式给出本次运行终点，并按验收要求处理末尾拔枪。

`run_until`的controller只接收`PublicSnapshot`，返回`PowerPlan`或`Mapping[str, float]`。映射返回仅是人工内存联调便捷入口，引擎会替它生成匹配当前快照的计划；这不是B调度实现、网关裁剪或正式MQTT链路。B正式接入应提供已校验的`PowerPlan`。

### ExecutionReport当前字段

执行报告是字典，顶层为：

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 整数1 |
| `run_id`、`snapshot_seq` | 关联当前运行与缓存决策快照 |
| `execution_seq` | 同一run内递增的实际执行记录序号；重复读取报告不增加 |
| `sim_time_utc` | 报告对应的当前仿真时间 |
| `public_snapshot` | 该决策点原缓存快照的白名单字典 |
| `command_id` | 当前接受的计划标识；等待新计划时为null |
| `site_power_kw`、`capacity_kw` | 当前实际站点功率与当前容量 |
| `vehicles` | 当前已知且仍连接车辆的执行状态列表 |

报告中的每辆车包含现有公开车辆字段，并增加`actual_power_kw`和`excess_delivered_kwh`。后者为当前累计交付超过当前累计目标的部分，主要用于用户降低目标之后的记录，不把过去已交付量撤回。实际正功率供电时，报告车辆的`state`为`CHARGING`。

`public_snapshot`保持计划提交前决策状态，不含实际功率；C显示执行情况应读取报告的`vehicles[].actual_power_kw`及`site_power_kw`。同一`snapshot_seq`可以先有边界清零报告，再有计划接受后的报告，不能只以`snapshot_seq`作为执行报告唯一键而丢掉后者。A提供`execution_seq`，C可按`(run_id, execution_seq)`去重；正式MQTT封装与落库规则仍需B/C确认，不为此扩展快照v1。

### trace当前字段

每条已发生区间包含`start_sim`、`end_sim`、`elapsed_seconds`、`capacity_kw`、`power_kw`、`active_seconds`、`delivered_delta_kwh`、`grid_energy_kwh`、`command_id`、`snapshot_seq`。车辆相关数值按会话ID映射。

`active_seconds`记录车辆在该段真正受电的秒数，可能小于区间总秒数；模型交付与输入电量分别读取`delivered_delta_kwh`和`grid_energy_kwh`。不要简单用全段功率乘总时长替代已经完成截断的实际轨迹。C绘制历史功率、电量曲线及核对积分时应使用这些已发生分段。

报告和轨迹不能附带未来事件、整份私有队列、下一真实拔枪、原始用户对象或历史最终交付量。缓存快照与执行报告可以关联同一运行及决策序号，但不能为方便展示而临时扩展`PublicSnapshot` v1白名单。

## 6. B需要接什么

- 以`PublicSnapshot`作为唯一状态输入；没有有效目标或目标已满足时输出0。
- 将策略结果整理为`PowerPlan`，携带正确`run_id`、`snapshot_seq`和仿真有效期。
- 明确会话ID键、遗漏车辆置0、有效期边界、版本及整单拒绝规则。
- 在B网关实现裁剪、幂等ACK与fallback，再调用A的`apply_validated_plan`。
- A拒绝时记录原因并按B约定处理，不直接修改A私有电量、设备状态或时钟。

## 7. C需要接什么

- 对A同一份缓存快照使用`PublicSnapshot.from_dict()`白名单校验，并保留运行及序号关联。
- 单独接收`ExecutionReport`/实际轨迹，以实际值展示功率、电量、完成与拔枪。
- 完成MQTT封装、消息验证、存储、看板和ACK展示；不从源文件猜未来车辆或需求。
- 遥测、命令、ACK、心跳的主题、QoS、序号去重及仿真时间/墙钟字段，按第13章与B/A确认后再连通。

## 8. 待确认与验收清单

| 项目 | 需确认方 | 当前状态 |
| --- | --- | --- |
| `PowerPlan`会话ID键、缺键置0、有效窗及版本规则 | A、B | 提案，待确认 |
| `apply_validated_plan`、`advance_to`、`next_decision_time`签名 | A、B | A实现已列明，待B对接确认 |
| `ExecutionReport`字段、单位和序列化读取 | A、C | A实现已列明，待C对接确认 |
| 同一决策点只生成一次快照、B/C接收同份内容 | A、B、C | 需要对接验证 |
| B网关裁剪、ACK、幂等、超时与fallback | B | 不属于本次A实现 |
| MQTT、数据库、看板、运行日志关联 | C、B | 不属于本次A实现 |
| 人工三车A设备验收及真实样本回放 | A | 按对应验收产物记录实际结果 |
| G1及全组接口冻结 | A、B、C | 本页不作通过声明 |

A可先用`chapter9_manual_expected.md`与人工发生器完成自身设备验收，再交付真实回放轨迹和最小对接样例。B/C接入后还需独立完成各自模块及全链路测试，不能将A侧测试通过等同于完整云边系统已经完成。
