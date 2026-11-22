# B 侧：算法与边缘网关 —— 交付说明与复跑

本文件是 B 第一批回交的第4项（可直接复跑的运行说明）与第5项（接口确认/未完成问题）。
人工场景为验收 fixture，真实场景为 Caltech 真实会话；两者分开标注，**不互相外推**。

## 1. 直接复跑

```powershell
cd D:\ev-charge

# 全量测试（A 的公共代码与设备引擎 + B 的策略/网关/闭环/断云/图表）
.\.venv\Scripts\python.exe -m pytest tests -q

# 指标一致性校验：从 sessions 独立重算，查口径、记录包与不变量
.\.venv\Scripts\python.exe scripts\verify_runs.py

# A 的统一配置自检与人工三车设备验收
.\.venv\Scripts\python.exe -m src.edge.main --check-config
.\.venv\Scripts\python.exe -m src.edge.check_model --check

# 第10章两车手算对照（ASAP 会自动切到无约束参考模式）
.\.venv\Scripts\python.exe -m src.edge.integration --case-file two_cars_case.json `
    --strategies asap equal_share edf rolling_lp --asap-reference --output runs\b_two_cars

# 人工三车：人工时间表 + 三种受限策略，容量 6kW
.\.venv\Scripts\python.exe -m src.edge.integration --strategies manual equal_share edf rolling_lp --output runs\b_cap6

# 断云 30 分钟：本地受限 EDF 接管 + 恢复后旧计划探针（G3）
.\.venv\Scripts\python.exe -m src.edge.integration --strategies edf equal_share `
    --outage-start 2019-05-01T09:05:00Z --outage-end 2019-05-01T09:35:00Z `
    --stale-plan-probe --output runs\b_outage

# 真实数据：体检 → 清洗 → E1 容量扫描（含 ASAP 参考与削峰比例）
.\.venv\Scripts\python.exe scripts\inspect_dataset.py
.\.venv\Scripts\python.exe -m src.data.normalize --sync-config --audit
.\.venv\Scripts\python.exe -m src.edge.integration --data-mode real `
    --strategies equal_share edf rolling_lp --capacities 210 126 60 --asap-reference `
    --output runs\b_real_e1
```

每个 run 在 `runs\<组>\<run_id>\` 下产出第18章要求的记录包：
`run_config.json`、`trace.jsonl`、`commands.jsonl`、`decisions.jsonl`、
`execution_reports.jsonl`、`acks.jsonl`、`sessions.jsonl`、`link_events.jsonl`、
`edge_events.jsonl`、`metrics.json`、`cohort.json`、`telemetry.csv`、
`software_versions.txt`、`figures\site_power.svg`、`summary.json`；
多策略时另写 `comparison.json`、`comparison.md`、`figures\satisfaction.svg`。

## 2. 代码归属与改动

### 合并 A 的完整仓库

从 A 的 GitHub 仓库取正式公共代码、数据层、设备引擎、统一配置、文档与 A 的全部测试（56 项）；
6 个核心文件与 `handoff_manifest.json` 逐字节一致。A 仓库里 `src/algorithms/`、
`src/edge/gateway.py`、`src/experiments/metrics.py`、`src/cloud/`、`ui/` 都只是**占位桩**，
按"逐项合并、保留 B/C 已有实现"一律不取，已逐个核验未被覆盖。

### B 的文件

| 文件 | 内容 |
| --- | --- |
| `src/algorithms/__init__.py` | **统一策略接口** `schedule(name, snapshot)`（第8/20章），保留原函数名 |
| `src/algorithms/equal_share.py` | 受限水位均分 + 资格过滤（无需求/已完成不参与分配） |
| `src/algorithms/edf.py` | EDF：申报离站 → 接入时间 → session_id 稳定排序 |
| `src/algorithms/rolling_lp.py` | 两阶段LP（min Σuᵢ → 尽早交付），5 个降级点 + `on_fallback` 回调 |
| `src/algorithms/unconstrained.py` | ASAP 参考；**修正**为"每车给单车上限"（原实现量纲错误，两车例子给不出 12kW） |
| `src/algorithms/adapter.py` | `PublicSnapshot` v1 → 策略视图（目标减已交付→`remaining_kwh`、申报离站→`steps_left`） |
| `src/edge/gateway.py` | 校验/裁剪/幂等ACK/同ID异内容拒绝/plan_version递增/容量突降重裁/断云模式机；`enforce_site_cap=False` 支持ASAP参考 |
| `src/edge/plan_builder.py` | 策略结果 + 快照 → A 侧 `PowerPlan` |
| `src/edge/integration.py` | 闭环驱动：A引擎+B策略+网关，提交点唯一，含断云场景与指标/记录包生成 |
| `src/edge/command_router.py` | 命令/遥测路由（无 MQTT 依赖，可单测） |
| `src/edge/offline_buffer.py` | 断网补传缓冲：按 `edge_seq` 升序、带 `replay` 标记、可查缺号 |
| `src/edge/edge_node.py` | MQTT 接线：配置驱动、无硬编码、恢复后先同步再按序补传 |
| `src/edge/event_log.py` | 边缘事件 JSONL（`edge_seq` 连续，断网照写） |
| `src/experiments/metrics.py` | 指标：缺电/P90/超限/超交付/覆盖率/P50-P95/**削峰比例**/降级计数 |
| `src/experiments/figures.py` | 零依赖 SVG：站点功率阶梯图 + 策略比较柱状图 |
| `scripts/inspect_dataset.py` | ACN 原始导出体检（分页完整性/覆盖率/时区偏移/同桩重叠/窗口命中） |
| `scripts/verify_runs.py` | **指标一致性校验**：从 sessions 独立重算满足率/缺电、查记录包、查不变量、拒绝超容量 |
| `docs/B_manual_expected.md` | **第10章两车手算对照**的书面依据 |

### 交给 C 的东西

- **接口说明**：`docs/B_to_C_handoff.md`（字段表、去重键、时序、断云表现、验收清单）
- **真实消息样例**：`examples/b_to_c/`（`command_message.json`、`ack_accepted.json`、
  `ack_accepted_clipped.json`、`ack_rejected_same_id_different_content.json`、
  `strategy_output.json`、`command_from_strategy.json`）
  这些样例由 `scripts/export_b_to_c_examples.py` 从真实运行记录导出，`tests/test_c_contract.py`
  会校验它们仍能被当前代码原样解析，防止文档与代码漂移。
- **可调用函数**：`src.algorithms.schedule(name, snapshot)`、
  `src.edge.plan_builder.build_plan_message(...)`、
  `src.experiments.metrics.calculate_run_metrics(...)`、
  `src.experiments.figures.bar_chart_svg/step_line_svg`。

### 与 A 的正式接口对齐的三处语义

1. `utc_time` 只接受 UTC 表示，拒绝非零偏移；
2. `PublicVehicle` 要求状态自洽：`delivered >= target` 必须且只能是 `TARGET_MET`；无需求必须 `WAITING`、不带申报离站、交付量为 0；
3. `PublicSnapshot.vehicles` 必须是 `PublicVehicle` 组成的不可变 `tuple`，且不能含尚未接入车辆。

另删除 `tests/__init__.py`：A 的测试用平铺导入，A 仓库里也没有该文件。

## 3. 手册要求 → 现状对照

| 手册要求 | 位置 | 状态 |
| --- | --- | --- |
| 统一策略接口 `schedule(snapshot)->plan` | 第8章/第20章 | ✅ `src/algorithms/__init__.py` |
| 受限均分（达标后余额再分配） | 第10章 | ✅ + 资格过滤 |
| EDF（离站→接入→session_id） | 第10章 | ✅ |
| 两阶段滚动LP + ε容差 | 第11章 | ✅（时间网格见"未完成"） |
| 求解失败/超时→受限EDF | 第12章 | ✅ 5 个降级点可观测 |
| 网关校验/裁剪/ACL、同ID异内容拒绝 | 第13章 | ✅ |
| 下发值与实际执行值分列 | 第13章 | ✅ `requested_power_kw` / `accepted_power_kw` |
| 断云 CLOUD/FALLBACK/RESYNC/恢复 | 第15章 | ✅ 含旧计划拒绝探针 |
| 断网事件落盘 + 恢复按序补传 | 第15章 | ✅ `EdgeEventRecorder` + `OfflineBuffer` |
| 削峰比例（相对 ASAP 参考） | 第18章 | ✅ `peak_reduction_percent` |
| 第18章 run 记录包 | 第18章 | ✅ 见第1节清单 |
| 算法手算对照 | 回交清单第2项 | ✅ `docs/B_manual_expected.md` |
| 指标函数 + 策略比较组件 | 第20章 | ✅ metrics + SVG 图 |
| 两阶段模型说明 | 第20章 | ✅ `docs/B_lp_model.md`（符号/约束/目标/降级/逐项对照） |
| LP 时间网格含各车截止时刻 | 第11章 | ✅ `build_grid()`：把每车 `d̂_i` 作为边界，末段可不足 5 分钟 |
| MQTT 三端联调 | 第13/22章 | ❌ 依赖 C 的 cloud |

## 4. 结果

> 全部数字由 `runs/*/metrics.json` 生成，并用 `scripts/verify_runs.py` 校验过：
> 23 个 run 的**满足率与缺电口径一致、可从 sessions 独立重算、第18章记录包齐全、不变量全通过**。

### 第10章两车手算（`data/fixtures/two_cars*.json`）

| 策略 | 交付/目标 | 满足率 | 完成率 | 峰值kW | 削峰% | 与手册对照 |
| --- | --- | --- | --- | --- | --- | --- |
| ASAP（参考） | 6.0/6.0 | 100% | 100% | **12.0** | — | 手册"初始总功率12kW" ✅ |
| 受限均分 | **5.5/6.0** | **91.667%** | **50%** | 6.0 | 50.00 | 手册"5.5kWh/91.67%/50%" ✅ |
| EDF | 6.0/6.0 | 100% | 100% | 6.0 | 50.00 | 手册"EDF也能使两车完成" ✅ |
| 滚动LP | 6.0/6.0 | 100% | 100% | 6.0 | 50.00 | 手册"两车均完成、峰值仍6kW" ✅ |

### 人工三车（A 的设备验收场景，6kW）

| 策略 | 交付/目标 kWh | 满足率 | 完成率 | 缺电 kWh | 峰值 kW |
| --- | --- | --- | --- | --- | --- |
| 人工时间表 | 7.0/7.0 | 100% | 100% | 0.0 | 6.0 |
| 受限均分 | 6.167/7.0 | 88.095% | 66.67% | 0.833 | 6.0 |
| EDF | 7.0/7.0 | 100% | 100% | 0.0 | 6.0 |
| 滚动LP | 7.0/7.0（原始积分 6.999999） | 100% | 100% | 0.0 | 6.0 |

人工时间表复现了 A 的验收（2/4/1 kWh、总7 kWh、峰值6 kW、完成时刻 09:30/10:10/09:40 全对）。
LP 的 6.999999 vs 7.0 是第二阶段 ε 容差留下的数值残差（约 1 μkWh），按 `energy_tolerance_kwh`
判为已完成，所以满足率与缺电都是干净值——**这是口径，不是粉饰**，原始积分值也一并列出。

### 真实数据（Caltech 自导出，38 会话 / 112 事件 / 目标 652.33 kWh）

ASAP 参考峰值 **154.0 kW**（实测同刻需求峰值，不是并发车数×上限）。

| 容量kW | 相当于ASAP | 策略 | 交付kWh | 满足率 | 完成率 | 缺电kWh | 峰值kW | 削峰% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 210 | 136% | 受限均分 | 624.771 | 95.775% | 97.14% | 27.559 | 154.0 | 0.00 |
| 210 | 136% | EDF | 624.771 | 95.775% | 97.14% | 27.559 | 154.0 | 0.00 |
| 210 | 136% | 滚动LP | 624.771 | 95.775% | 97.14% | 27.559 | 154.019 | −0.01 |
| 126 | 82% | 受限均分 | 623.215 | 95.537% | 94.29% | 29.115 | 126.0 | 18.18 |
| 126 | 82% | EDF | 624.771 | 95.775% | 97.14% | 27.559 | 126.0 | 18.18 |
| 126 | 82% | 滚动LP | 624.771 | 95.775% | 97.14% | 27.559 | 126.0 | 18.18 |
| 60 | 39% | 受限均分 | 550.410 | 84.376% | 82.86% | 101.920 | 60.0 | 61.04 |
| 60 | 39% | EDF | 567.589 | 87.010% | 85.71% | 84.741 | 60.0 | 61.04 |
| 60 | 39% | 滚动LP | **602.113** | **92.302%** | **80.00%** | **50.217** | 60.0 | 61.04 |

要点：

- **210/126 kW 两档三种策略几乎完全相同**（差 0.24 个百分点以内）：此时的瓶颈
  是"申报离站前物理上不可达"的 27.559 kWh，而不是容量。210 kW 档的峰值 154.0 就是
  同刻需求峰值，再给容量没有意义。
- **只有压到 60 kW（39%）才拉开差距**：LP 92.302% > EDF 87.010% > 均分 84.376%，
  缺电从 101.920 压到 50.217 kWh（相对均分 −50.7%，相对 EDF −40.7%）。
- **LP 采用第11章时间网格后的直接收益**：60 kW 档完成率从均匀网格下的 57.1% 提升到
  **80.00%**，总量 601.11 → 602.113 kWh。原因是短截止车辆不再被均匀网格
  "四舍五入"到最近的 5 分钟而少拿电。求解耗时基本不变（P50 约 13–15 ms）。
- **LP 在 210 kW 档峰值比 ASAP 参考高 0.012%（154.019 vs 154.0）**：这是决策区间
  边界舍入，不超容量（`limit_exceedance_hours=0`），并列展示时按 −0.01% 注明。

### 断云 30 分钟（09:05–09:35，人工三车场景）

| 策略 | 交付/目标 | 满足率 | 缺电 | 本地接管 | 云端受理 | 旧计划探针 |
| --- | --- | --- | --- | --- | --- | --- |
| EDF | 7.0/7.0 | 100% | 0.0 | 6 条 | 18 条 | REJECTED |
| 受限均分 | 7.0/7.0 | 100% | 0.0 | 8 条 | 18 条 | REJECTED |
| 滚动LP | 7.0/7.0 | 100% | 0.0 | 8 条 | 18 条 | REJECTED |

模式时间线：`09:05 CLOUD→FALLBACK(cloud_link_lost)` → `09:35 FALLBACK→RESYNC(cloud_link_restored)` → 第一条新快照计划受理后回 `CLOUD`。
旧计划探针返回 `REJECTED / RESYNC requires a newer snapshot version: 1 <= 1`，且不推进 `plan_version`。
八项不变量（含"电量连续：分段积分之和等于封存会话交付量"）全部通过。

### 测试与验收

- `pytest tests -q`：**274 passed, 3 skipped, 231 subtests passed**
- `check_model --check`：**passed，125 项**；真实回放 112 事件 / 38 会话 / 129.78 kWh / 重复一致 / 能量守恒
- `scripts/verify_runs.py`：**23 个 run 全部通过**（口径一致、可重算、记录包齐全、不变量通过）
- `scripts/b_mqtt_smoke.py`：**PASS** —— 真连 broker 验证网关侧：broker 起得来、`edge_node`
  能订阅并接收云端计划、回执 `status=ACCEPTED` 且 `accepted_power_kw` 与下发值一致、
  重复命令 `duplicate=true`、同 ID 异内容 `REJECTED`、边缘事件
  `cloud_plan_accepted/duplicate/rejected` 全部落盘。**这条不需要等 C**，
  用的是 A 的 `src.common.broker` 起的本地 Mosquitto。
> 本机准备 Mosquitto：`tools/` 已被 gitignore，把官方安装包解到 `tools/mosquitto/`
> （A 的 `python -m src.common.broker --start` 就认这个路径），不会污染仓库。


## 5. 结论（可直接讲）

1. **均分缺电是规则取舍，不是算错**：两车例子里它保证同一时刻绝对公平，代价是把能赶在
   截止前交付的 0.5 kWh 摊薄了 → 5.5 kWh / 91.67% / 完成率 50%。
2. **EDF 的价值来自"看截止时间"**：同样容量，先满足最早离站的车，两车都能完成。
3. **LP 不必然优于 EDF**：两车例子里两者相同；真实数据 210/126 kW 两档也几乎相同
   （瓶颈是"申报离站前物理不可达"的 27.559 kWh，不是容量）；只有容量压到 60 kW（39%）
   才拉开差距：LP 92.302% > EDF 87.010% > 均分 84.376%，缺电从 101.920 压到 50.217 kWh
   （相对均分 −50.7%，相对 EDF −40.7%）。
   正确表述是"**容量越紧，考虑整体时间窗的两阶段 LP 越有价值**"。
4. **LP 赢在总量，但完成率不如 EDF**（60 kW 档）：
   LP 602.113 kWh / 完成率 **80.00%**，EDF 567.589 kWh / 完成率 **85.71%**。
   LP 总缺电更小（50.217 vs 84.741），但完成的车更少——因为第一目标是最小化总缺电
   Σuᵢ，会把功率摊给更多车辆，很多车"接近但没到"；EDF 一辆辆喂满。
   手册第11章原文即"不直接最大化完成车辆数量，完成率作为另一个指标报告"。
   **两个指标必须并列，不能只挑好看的讲。**
   另外：第11章网格修好之前 LP 的完成率只有 57.1%，这次提升到 80.00%，
   就是"把申报截止时刻真正放进时间网格"的直接收益。
5. **断云期间结果取决于接管策略**：均分在无断云时缺 0.8333 kWh，断云区间改由本地 EDF
   接管后变成 7.0/7.0。⚠️ 不是"断云是好事"，而是"该区间正好覆盖 A 车截止时间，
   而接管策略（EDF）比主策略（均分）更适合"——这正是要求断云后统一由 EDF 接管、
   而不是沿用原策略的理由。

## 7. 多日数据：按窗口切片与冻结队列（第17/18章）

单日窗口之外，数据要按第17章"冻结测试队列 + 按日期切分"来跑。驱动已支持：

```powershell
# 按天切片：窗口只决定"哪些车算本窗口队列"，仿真会自动延长到队列全部拔枪
.\.venv\Scripts\python.exe -m src.edge.integration --data-mode real `
    --strategies equal_share edf rolling_lp --capacity 60 `
    --window-start 2019-05-02T07:11:00Z --window-end 2019-05-03T07:11:00Z

# 显式冻结队列（A 冻结好的测试队列清单）
.\.venv\Scripts\python.exe -m src.edge.integration --data-mode real `
    --strategies edf --capacity 60 --window-start ... --window-end ... `
    --cohort-file data/processed/cohort_test.json     # {"session_ids": [...]}
```

### 三条口径规则（都是踩过坑才定下来的）

1. **背景负载前移**：窗口开始时仍在充电的会话，仿真从它们各自的**接入时刻**起跑。
   否则这些车会在窗口起点凭空消失，功率曲线突然塌一截，缺电被算错。
2. **跑到队列全部拔枪**：`run_end = max(window_end, 队列最后一辆车的拔枪时刻)`。
   ⚠️ 如果只在 `window_end` 停下，窗口内到达但还没拔枪的车会被截断、不进 `sessions[]`，
   **主指标分母只剩"窗口内已完成的车"，满足率会虚高成 100%**（实测踩过）。
3. **主指标只统计冻结队列**：`calculate_run_metrics(..., cohort_session_ids=[...])`。
   队列外的背景负载和竞争车辆只进 `runs/` 记录，不进满足率分母，并在
   `metrics.json` 的 `cohort_filtered_out_count` 里报数。

### 实测：切片不改变物理执行，只改变统计口径

同一份 112 条事件、容量 60 kW、EDF：

| 跑法 | 队列 | 目标 kWh | 满足率 | 缺电 kWh |
| --- | --- | --- | --- | --- |
| 全程（E1 主表） | 38 会话 | 652.33 | 87.010% | **84.740639** |
| 窗口1（05-01 07:11 – 19:11） | 30 会话 | 605.87 | 86.013% | **84.740639** |

**缺电完全相同**——说明切片只是把统计范围收窄，没有改变设备执行与积分；
满足率不同仅仅因为分母不同（605.87 vs 652.33）。

⚠️ 因此**不能把各窗口的满足率做算术平均**当总体结论；要报总体指标，就用不切片的全程 run，
或者按第18章按会话加权汇总。

### 已修的两个坑（写进代码注释与测试）

- 同一天开多个窗口时 `run_id` 会撞车互相覆盖 → 现在后缀带"月日时分"（`_w0501T0711`）；
- 校验脚本 `scripts/verify_runs.py` 重算时没应用队列过滤，会把正确结果误报为不一致
  → 现在它会读 `cohort.json` 的 `eligible_session_ids` 按同一口径重算。

### 实测：28 天数据集上的 3 日窗口（2019-05，容量 60 kW）

数据：ACN-Data Caltech，2019-05-01 ~ 2019-05-28 共 **28 天 / 859 条会话 / 744 个有效候选 /
2609 个事件**（`data/raw/acn_caltech_raw.json`，SHA256 `4786c233…`）。
窗口按**洛杉矶当地日期**切（本地 00:00 = UTC 07:00）。

| 日期 | 队列 | 目标 kWh | 均分 | EDF | 两阶段 LP | 当日最优 |
| --- | --- | --- | --- | --- | --- | --- |
| 05-22 | 45 | 543.5 | 88.049% | 88.992% | **89.556%** | LP |
| 05-23 | 45 | 521.0 | 90.796% | **90.863%** | 90.787% | EDF |
| 05-28 | 34 | 386.4 | 97.159% | 93.238% | **97.832%** | LP |

完成率（缺电为 0 的会话占比）与满足率并不同向：

| 日期 | 均分 | EDF | LP |
| --- | --- | --- | --- |
| 05-22 | 85.3% | 88.2% | 88.2% |
| 05-23 | 84.8% | 84.8% | **81.8%** |
| 05-28 | 92.0% | 92.0% | **88.0%** |

三条如实结论（写进报告时不要回避）：

1. **LP 不是每天都最好**。05-23 上 EDF 以 0.076 个百分点领先，属于噪声级差异；
   滚动 LP 最小化的是"延迟加权电量 + 缺电量"，不是"满足率"本身，两者不必然同向。
2. **EDF 也不是每天第二**。05-28 上均分 97.159% 明显高于 EDF 93.238%（差 3.9 个百分点）。
   低负载日里"谁先到谁先充满"的均分反而更贴合目标，EDF 的截止时间排序优势发挥不出来。
3. **LP 的完成率稳定偏低**（81.8% / 88.0%），因为它优先减少总缺电量而不是让尽量多的车充满。

因此报告里不能写"LP 全面优于 EDF 与均分"；正确表述是：
**在两阶段目标（先最小化缺电、再最小化延迟加权电量）下 LP 的总电量最好，但满足率/完成率
因日而异，需按冻结队列逐日报告，不能跨日做算术平均。**

## 6. 尚未完成（下一批）

- **只有单日单窗口**：真实数据是 1 个 24 小时窗口（38 会话）。第17章要求的
  "按日期切分开发/验证/测试 + 冻结测试队列"未做，现在的表格只能算 E1 方法验证。
- **MQTT 三端联调**：`command_router` / `offline_buffer` 已单测覆盖，但没真正连过 broker；
  需要 C 的 cloud 起来后做一次第13章验收。
- C 的 `src/cloud/`、`ui/`、`src/experiments/run.py` 仍是占位桩；批量实验编排未接
  （目前靠 `--capacities` 手工扫描）。
- 210 kW 档 LP 峰值比 ASAP 参考高 0.012%（154.019 vs 154.0），是区间边界舍入，
  不违反容量，但并列展示时需注明。
- LP 的 `max_horizon_steps` 护栏（288 段）会在异常长申报时截断，本项目数据不触发；
  真触发时要在报告里注明。
