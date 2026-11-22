# 第5章字段清洗和信息隔离交接说明

本章把官方记录整理成可回放事件，并确保算法只能看到当时已经知道的信息。完成本章后，A可以接着开发第9章设备引擎，B按公开快照编写策略，C按相同结构接收遥测。

这一步没有运行正式充电调度，没有生成LP优于其他策略的结果。公开示例中的已交付量都是0，因为示例只验证事件可见性。

## 先运行这两条命令

在PowerShell中进入自己的项目根目录。A当前目录为 `D:\传感网与物联网技术\ev-charge`；B/C使用各自的项目路径。

```powershell
Set-Location -LiteralPath 'D:\传感网与物联网技术\ev-charge'
.\.venv\Scripts\python.exe -m src.data.normalize --audit
.\.venv\Scripts\python.exe -m src.data.check_chapter5 --check
```

第一条按统一配置重建清洗产物，不修改原始JSON；第二条检查原始哈希、生成文件、所有真实事件时刻的快照和边界用例。成功时输出 `status: passed`，详细结果在 `runs/chapter5/chapter5_check.md` 和同名JSON。第7章已将查询与清洗参数移到`config/data.yaml`；程序仍通过`load_config()`读取。

重新清洗会更新生成文件。不要手动改 `events.jsonl` 或审计表；应修改源程序后重新生成。只有 `manifest.json` 为 `complete` 且产物哈希一致时，才使用该数据集。

## 字段如何处理

| 官方字段 | 清洗后的用途 | 算法何时可以知道 |
| --- | --- | --- |
| `sessionID`、`stationID` | 会话和桩的标识，检查重复与同桩重叠 | 对应车辆接入后 |
| `connectionTime` | 解析带时区时间，内部转UTC，产生PLUGIN | 接入事件发生时 |
| `disconnectTime` | 私有UNPLUG事件及离线历史 | 不能提前知道；发生后车辆从当前快照移除 |
| `userInputs[].modifiedAt` | 原提交时间排序，同时间按原数组索引排序 | 该条更新生效后 |
| `kWhRequested` | 当前累计目标，单位kWh；更新替换旧目标 | 首次有效正目标后；此后允许0取消 |
| `requestedDeparture` | 用户当时申报的离站时间，转UTC，保留原含义 | 对应申报更新发生后；不是实际拔枪时间 |
| `timezone` | 必须是有效IANA时区，用于站点当地日期 | 站点已知配置，不使用电脑默认时区 |
| `kWhDelivered` | `history.jsonl`中的历史实际交付量 | 不进入在线快照，不作为新策略需求或已交付量 |
| `doneChargingTime` | 历史最后非零电流时刻，仅离线保存与审计 | 不作为当前策略完成时间或拔枪时间 |
| `chargingCurrent`、`pilotSignal` | 原历史控制轨迹，若原数据未提供则为null | 不进入在线快照，不照播为新策略的执行反馈 |
| `userID`等未列入白名单字段 | 不进入标准化事件和公开对象 | 不公开给策略 |

时间保留秒及原有小数精度，不向5分钟取整。最多提前插枪5秒的申报夹至插枪时刻，原提交时间与标记保留；偏差更大只拒绝该次申报。即使夹到了同一时刻，仍按原提交时间和原索引执行。

无时区的时间不猜测；缺失或非法站点时区的会话记录排除理由。Windows需要IANA数据库，项目环境已装 `tzdata`，也已列入初始依赖说明。

## 需求和样本的规则

- 没收到有效正目标：状态为 `WAITING`，目标及申报离站均为null，功率应为0。
- 首次只有0：只记录审计，不启动需求。负数、布尔值、非有限数字拒绝。
- 收到5kWh后又改8kWh：累计目标变8，不是13；若本次已交付3，剩余为5。
- 正目标之后改0：取消后续需求，保留已交付量；将来再上调时可以继续服务。
- 目标改到低于已交付量：保留真实已交付量，状态为 `TARGET_MET`，禁止继续增加电量。
- 申报离站早于当前时刻：原申报仍保留，不拿真实拔枪代替。B在第12章按“下一控制点”处理本轮规划截止。
- 主候选资格按“拔枪前曾有有效正目标”建立。后来取消也保留，避免根据最终结果删掉样本。
- 候选清单是离线评估资料。没有申报的会话仍占桩，不能因为不在候选清单里就从运行环境删除。

`audit.csv`新增 `site_timezone`、`connection_local_date`、`first_positive_request_utc`、`waiting_for_request_seconds`、`last_target_cancelled`。无有效正目标时，等待时长记为整个连接时长；其他车辆记为接入至首次正目标的秒数。

日期按记录的站点时区划分。例如 `2019-05-01T01:00:00Z` 在洛杉矶仍是4月30日。不得按中国日期重新划分美国站点的开发与测试日期。当前 `selection.json` 仍只是开发候选，不是正式训练/验证/测试划分。

## 哪些文件谁可以用

| 文件 | 用途 | 在线调度是否读取 |
| --- | --- | --- |
| `data/raw/acn_caltech_raw.json` | 不修改的官方源记录 | 否 |
| `data/raw/manifest.json` | 来源、版本和哈希核验 | 启动验收读取，不能混入策略输入 |
| `data/processed/events.jsonl` | 执行器私有完整队列，即方案中的private_events | 只由A的执行器读取 |
| `data/processed/history.jsonl` | 离线历史统计和核对 | 否 |
| `data/processed/audit.csv`、`selection.json` | 质量审计和离线队列筛选 | 否 |
| `runs/chapter5/public_snapshot_*.json` | 真实样本申报前后公开快照示例 | 可供B/C理解schema，不是在线消息源 |

标准化数据结构版本仍为1；第7章接入统一配置后清洗程序版本为1.1.1，字段语义保持不变。历史文件和审计列已纳入manifest哈希；输出路径也记录在manifest，项目内路径使用相对表示。

## 三个人如何衔接

**A负责私有事件和运行时状态。** 使用 `PrivateEventStream` 接收完整事件，按仿真时刻推进，生成公开快照。完整队列、下一事件时间、审计和历史对象留在执行器侧。

```python
import json
from src.common.config import load_config
from src.data.visibility import PrivateEventStream

config = load_config()
private_events = [json.loads(line) for line in
                  config["paths"]["processed_events"].read_text(encoding="utf-8").splitlines()
                  if line.strip()]
executor = PrivateEventStream(
    private_events, run_id="demo_chapter5",
    capacity_kw=config["capacity_kw"],
    max_vehicle_power_kw=config["max_vehicle_power_kw"],
    control_period_seconds=config["control_period_seconds"],
)
executor.advance_to("2019-05-01T14:43:42Z")  # 当前样本的首次接入
public_snapshot = executor.snapshot()
print(public_snapshot.to_dict())
```

第9章开发时，A需要根据控制点、外部事件和完成时刻分段积分。顺序为：结算上一段本次模型电量，调用 `record_delivery(session_id, delta_kwh)`，再 `advance_to(t)` 释放该时刻事件，最后 `snapshot()`。绝不能跨过真实拔枪或目标完成时刻多算电量。

`next_event_time_utc()`仅供A选择推进时刻；不能加入快照、遥测或策略参数。`record_delivery`拒绝无需求交付和超过剩余需求的增量，但它本身不计算功率积分。投影器对有剩余需求统一给`QUEUED`；第9章已在独立执行报告中结合实际功率提供`CHARGING`，不修改原缓存快照。

**B负责策略，仅接收公开快照。** 已把三个策略入口标为 `schedule(snapshot: PublicSnapshot) -> dict[str, float]`；算法内容仍由B实现。需求字段是 `vehicle.target_energy_kwh`，本次已交付字段是 `vehicle.delivered_energy_kwh`。目标为None或已满足时返回0。当前容量取 `snapshot.capacity_kw`，不能读私有队列推测未来。

**C负责公开消息的序列化和校验。** A发出的 `public_snapshot.to_dict()` 可作为遥测中公开状态的内容。C接收后用 `PublicSnapshot.from_dict(payload)` 校验；顶层或任意车辆出现额外字段都会拒绝，不能把原始记录或审计字典一并塞入。后续MQTT消息仍需按第13章补消息封装与幂等规则。

公开快照包含 `schema_version`、`run_id`、`snapshot_seq`、`sim_time_utc`、`capacity_kw`、`control_period_seconds` 和 `vehicles`。每辆车仅有会话ID、桩ID、当前已知接入时间、当前累计目标、本次交付量、已申报离站、设备上限与状态。对象不可变；`to_dict()`返回独立字典，修改导出的字典不会反向改变执行器。

这属于正常模块合作下的接口隔离。同一Python进程里的恶意代码仍可能主动访问私有变量或文件；本章没有实现操作系统权限隔离。

## 验收内容和下一步

当前真实样本36个会话，33个正需求候选，34次有效更新，106条事件。3个无申报会话保留占桩事件，不填造默认需求。

验收检查真实产物哈希、全部事件时刻快照、历史电量不进入运行状态，并运行边界测试。测试还会改动未来真实离站、未来申报及历史值，核对改动发生前公开输入和确定性分配探针的输出相同，发生后才体现差异。分配探针仅用于隔离验证，不代表正式EDF或LP。

A已完成第9章`src/edge/engine.py`、`device.py`的唯一时钟、实际持续时间积分与完成截断，操作见`chapter9_A_guide.md`。下一步由三人按A接口提案联调：B接入策略与网关，C接入遥测及存储。完整云边闭环、正式数据日期划分和算法对比仍按后续章节执行。
