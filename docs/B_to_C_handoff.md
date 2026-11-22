# B → C 交接说明（第一批）

B 交给 C 的是**"算计划 + 判计划"**这两件事的成品：云端调用的策略函数、把策略结果打包成
第13章消息的构造函数，以及边缘网关对计划的受理/拒绝契约。C 负责把消息落库、查询和展示，
**不做功率决策、不改计划**。

所有 JSON 样例都在 `examples/b_to_c/`，由 `scripts/export_b_to_c_examples.py` 从真实运行记录
和真实网关调用导出——不是手写的，所以不会和代码漂移（`tests/test_c_contract.py` 会校验）。

## 1. 职责边界

| 事项 | A | **B** | C |
| --- | --- | --- | --- |
| 数据清洗、唯一时钟、实际电量 | ✅ | | |
| 策略算功率（均分/EDF/LP） | | ✅ | |
| 计划校验、限额裁剪、幂等、断云模式 | | ✅ | |
| 计划消息落库、回执落库、页面展示 | | | ✅ |
| 公开快照 / 执行报告的生产 | ✅ | | |
| SQLite 唯一写者、HTTP API、看板 | | | ✅ |

**B 不写数据库，C 不算功率。** C 若自己改功率，会被网关裁剪，且 ack 里
`requested_power_kw ≠ accepted_power_kw` 会暴露出来。

## 2. C 需要调用的三个函数

```python
from src.common.schemas import PublicSnapshot
from src.algorithms import schedule                    # ← 策略统一入口（第8章）
from src.edge.plan_builder import build_plan_message  # ← 打包成第13章消息

snapshot = PublicSnapshot.from_dict(payload)          # 1. 白名单校验，额外字段会报错
power_kw = schedule("rolling_lp", snapshot)           # 2. 算出 {session_id: kW}
message  = build_plan_message(                         # 3. 打包成可发布的消息
    snapshot, power_kw,
    command_id=f"{snapshot.run_id}:cloud:{version:04d}",
    plan_version=version,
)
```

- `schedule(name, snapshot)`：`name ∈ {equal_share, edf, rolling_lp, asap}`。
  直接吃 `PublicSnapshot` 或它的白名单字典，返回 `session_id → kW`。
  `asap` 只用于离线参考，**不要发布它的计划**（会超站级容量）。
- `build_plan_message(...)`：自动填 `valid_from_sim = sim_time`、
  `expires_at_sim = sim_time + control_period_seconds`，并把未列出的当前车辆补 0。
- 指标与图表：`from src.experiments.metrics import calculate_run_metrics`、
  `from src.experiments.figures import bar_chart_svg, step_line_svg`（返回 SVG 字符串，可直接嵌页面）。

## 3. 三种消息的字段

### 3.1 计划消息 `ev/site/command`（C 发给 edge）

见 `examples/b_to_c/command_message.json`：

| 字段 | 类型 | C 生成规则 |
| --- | --- | --- |
| `schema_version` | int | 固定 `1` |
| `run_id` | str | 与当前 run 一致，**旧 run 的命令会被拒绝** |
| `command_id` | str | C 生成全局唯一；**重发必须复用同一个 ID** |
| `snapshot_seq` | int | 触发本轮调度的快照序号，必须是**当前**快照 |
| `plan_version` | int | 同一 run 内**严格递增**，重启后从未完成的最大值续上 |
| `valid_from_sim` | str | UTC ISO，等于快照的 `sim_time_utc` |
| `expires_at_sim` | str | UTC ISO，等于 `sim_time + control_period_seconds` |

白名单严格：多一个字段、少一个字段都会被 `PowerPlan.from_dict` / 网关拒绝。

### 3.2 回执 `ev/site/ack`（edge 发给 C）

见 `examples/b_to_c/ack_accepted.json`、`ack_accepted_clipped.json`、
`ack_rejected_same_id_different_content.json`。**受理与拒绝的字段集合完全相同**
（`tests/test_c_contract.py` 会断言），C 可以用一套解析代码：

| 字段 | 说明 |
| --- | --- |
| `status` | `ACCEPTED` / `ACCEPTED_CLIPPED` / `REJECTED` |
| `requested_power_kw` | C 原本要的功率（**保留**，不要覆盖） |
| `accepted_power_kw` | 网关实际采用的功率（`REJECTED` 时为空） |
| `reason` | 拒绝原因或裁剪说明，`ACCEPTED` 时为 `null` |
| `gateway_mode` | `CLOUD` / `FALLBACK` / `RESYNC` |
| `site_cap_enforced` | `false` 只出现在离线参考模式 |
| `duplicate` | `true` 表示命中缓存，**C 不得重复累计** |
| `source` | `cloud`（正常）或 `edge_fallback`（本地接管，见 §5） |

### 3.3 执行报告（edge 发给 C，A 定义）

每个 run 的 `execution_reports.jsonl` 就是这个结构，字段：

`run_id`、`snapshot_seq`、`execution_seq`、`sim_time_utc`、`public_snapshot`、
`command_id`、`site_power_kw`、`capacity_kw`、`vehicles[]`。

`vehicles[]` 里每条含 A 的公开车辆字段 **加上** `actual_power_kw` 与
`excess_delivered_kwh`。**页面展示实际功率必须读 `actual_power_kw`，不要拿计划值顶替。**

## 4. 去重键（最容易写错的地方）

| 数据 | 去重键 | 注意 |
| --- | --- | --- |
| 公开快照 | `(run_id, snapshot_seq)` | 同一快照只触发**一次**调度 |
| 计划命令 | `(run_id, command_id)` | 重复命令返回缓存回执，`duplicate=true` |
| 回执 | `command_id` | 网关保证同 ID 同内容幂等；同 ID 异内容直接拒绝 |
| 执行报告 | `(run_id, execution_seq)` | ⚠️ **不能只按 `snapshot_seq`**：同一快照下先有"边界清零"报告、再有"计划受理后"报告，两个都要留 |
| 断网补传 | `(run_id, edge_seq)` | 带 `replay=true`，**只入库审计，不得触发调度** |

## 5. 一轮完整时序

1. edge 发布遥测，其中 `public_snapshot` 是 A 的公开快照 v1
2. C 用 `PublicSnapshot.from_dict` 校验 → 按 `(run_id, snapshot_seq)` 去重
3. C 调 `schedule(strategy, snapshot)` 得到功率
4. C 组消息（`command_id`、`plan_version` 自增），发 `ev/site/command`，**QoS1、不 retain**
5. edge 网关校验/裁剪/幂等 → 回 `ev/site/ack`
6. C 按 `command_id` 关联落库：`requested` 与 `accepted` **分列**
7. edge 发布执行报告 → C 按 `(run_id, execution_seq)` 落库
8. 回到第 1 步

## 6. 断云时 C 会看到什么

- 云端侧表现为**心跳/遥测缺失**（这是 C 判断"链路中断"的依据）；
- 断网期间 edge 切 `FALLBACK`，由本地受限 EDF 接管，**不会再有任何 command/ack 往返**；
- 恢复后 edge 先发一条 `resync_required`，带：
  `offline_record_count`、`offline_seq_span`、`offline_missing_sequences`
  （缺口为空表示 `edge_seq` 连续；不为空说明有记录丢失，要告警）；
- 随后**按 `edge_seq` 升序补传**历史记录，每条带 `replay: true`、
  `replay_reason: "offline_backlog"`。C 只做审计入库，**绝不能因为补传而重跑过去的调度**；
- C 发下一条计划时，必须基于**新快照**（`snapshot_seq` 更大）。旧快照的计划会被
  `RESYNC requires a newer snapshot version` 拒绝。

## 7. C 的开发起点（约 20 行伪代码）

```python
from src.common.schemas import PublicSnapshot
from src.algorithms import schedule
from src.edge.plan_builder import build_plan_message

STRATEGY = "rolling_lp"

def on_telemetry(payload: dict) -> None:
    snapshot = PublicSnapshot.from_dict(payload["public_snapshot"])
    key = (snapshot.run_id, snapshot.snapshot_seq)
    if store.has_snapshot(*key):          # 幂等：同一快照只调度一次
        return
    store.save_snapshot(snapshot)

    plan = schedule(STRATEGY, snapshot)
    version = store.next_plan_version(snapshot.run_id)   # 严格递增
    message = build_plan_message(
        snapshot, plan,
        command_id=f"{snapshot.run_id}:cloud:{version:04d}",
        plan_version=version,
    )
    store.save_command(message)                          # requested 侧
    publish("ev/site/command", message, qos=1, retain=False)

def on_ack(payload: dict) -> None:
    # 用一套代码解析 ACCEPTED / ACCEPTED_CLIPPED / REJECTED
    store.save_ack(payload)                              # accepted 侧，分列保存
```

## 8. 联调前 C 要准备好的东西

- broker：`& 'C:\Program Files\mosquitto\mosquitto.exe' -c config/mosquitto.conf -v`（端口 **1884**）
- cloud：`python -m uvicorn src.cloud.main:app --host 127.0.0.1 --port 8000 --workers 1`（**不要加 `--reload`**）
- edge：`python -m src.edge.edge_node --run-id <同一个run_id>`
- `.env` 不进仓库；`config/base.yaml` 里的 `mqtt.topics` 是唯一主题来源，别写死字符串

## 9. 已知坑

1. **计划消息是严格白名单**，多一个调试字段就整单拒绝。
2. **同一 `snapshot_seq` 下执行报告有多条**，只按快照序号去重会丢掉"计划受理后"那条。
3. **`duplicate=true` 的回执不能再累计一次**，它只是重发。
4. **计划的键是 `session_id`**，不是桩编号、不是车辆序号。
5. **`plan_version` 非递增会被拒绝**；C 的 cloud 重启后必须从未完成的最大值续上。
6. **补传记录（`replay=true`）只能审计入库**，拿它跑调度会重放历史并破坏电量。
7. 页面必须是只读的：刷新不能新建引擎、不能触发调度、不能写库。

## 10. C 侧验收清单

- [ ] 用 `PublicSnapshot.from_dict` 校验 A 的快照，多余字段被拒
- [ ] 调 `schedule` 生成的消息能通过 `PowerPlan.from_dict`
- [ ] 发出去能被网关受理，`requested_power_kw` 与 `accepted_power_kw` 分列落库
- [ ] 重复 `command_id` 收到 `duplicate=true`，且不重复累计
- [ ] 执行报告按 `(run_id, execution_seq)` 去重，两种报告都保留
- [ ] 断云 10 分钟后恢复：看到 `resync_required` + 带 `replay` 的补传，且**没有**重跑过去调度
- [ ] 页面刷新不新建引擎、不写库，数据中断能显示"连接中断/数据陈旧"
- [ ] 用真实 run（`runs/b_real_e1/b_real_rolling_lp_cap60`）回放入库，指标与 `metrics.json` 一致

有问题先看 `README_B.md` 第 3、6 节；接口要改就先改样例再同步三端，别口头约定。
