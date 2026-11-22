# C 云端与看板验收

## 从 IDE 启动三车

从仓库根目录启动本机 Mosquitto。如果团队目录已经放好
`tools/mosquitto/mosquitto.exe`，使用 `python -m src.common.broker --start`。
使用本机已有的安装时，在默认配置下可运行：

```powershell
& 'E:\Mosquitto\mosquitto.exe' -c config/mosquitto.conf -v
```

在 IDE 里直接运行根目录的 `start_demo.py`，脚本会自动调用项目的 `.venv`。
Windows 也可以双击根目录的 `start_demo.cmd`。它们启动 C 云端、使用 A 的
`SimulationEngine` 的验收发布器和 Streamlit。打开 `http://127.0.0.1:8000/health`，
等待 broker、edge、database、strategy_available、solver_available 为 true，
然后打开 `http://127.0.0.1:8501`。样例数据库默认是 `runs/c-fixture.sqlite3`。

点击开始，看到车辆和正的实际功率后暂停。将容量调到 2 kW，等边缘确认，
注入 600 仿真秒断云，再继续。检查事件出现 FALLBACK、RESYNC、CLOUD，
以及容量下方的实际功率、同一快照的多条执行报告。结束后导出 ZIP。
边缘先发新的快照恢复调度，再补传历史，`/state` 的 `journal_through_seq` 是云端已确认的连续日志序号。
模拟器按仿真时钟执行，600 仿真秒不会占用 600 秒墙钟。

## 命令行验收

```powershell
.\.venv\Scripts\python.exe -m src.common.config --check
.\.venv\Scripts\python.exe -m src.edge.main --fixture-demo
$env:EV_TEST_MQTT = '1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'
.\.venv\Scripts\python.exe -m src.experiments.run --fixture --with-scenarios
```

A 的手算验收使用指定的人工计划，应得到总交付 7 kWh、峰值 6 kW。
C 联网和批量样例使用验收策略，结果随策略和容量改变。联网测试会自行启动并停止自己的
Mosquitto 和 HTTP 进程。批量以同一三车事件和 A 的物理执行模型运行，每次重建状态，输出
一个 ASAP 参考、六个容量对照和八个场景对照，共 15 个 run。产物在 `runs/`。

## A、B 与 C 接口

MQTT 的 telemetry、command、ack、heartbeat 主题来自团队统一配置。C 支持在 telemetry 接收
A 原样的 `PublicSnapshot.to_dict()` 和 `execution_report()`，也支持文中的消息封装。
调度只读 `PublicSnapshot`，以 `run_id + snapshot_seq` 关联计划。执行报告以
`run_id + execution_seq` 去重，绘制报告中的实际功率。边缘采用或拒绝结果独立进入
ack，不用计划功率推算实际交付。历史记录补传不会重新触发调度。

| 主题 | 负载 |
| --- | --- |
| telemetry | A 的公开快照或执行报告，也可用 `{"kind":"snapshot / execution / event","payload":{...}}` 封装 |
| command | A 定义的 `PowerPlan`，原有字段和 UTC 有效期 |
| ack | `run_id`、`command_id`、`snapshot_seq`、`sim_time_utc`、`accepted`、`reason`、`actual_power_kw`，可带 v1 版本 |
| heartbeat | `role` 为 edge 或 cloud，`wall_time` 为 UTC 墙钟时间，边缘可报告当前 `run_id` 或空值 |
| command 主题后缀 `/control` | `run_id`、`request_id`、`action`，可带 `capacity_kw`、`duration_sim_seconds` 和 v1 版本 |
| ack 主题后缀 `/control` | `run_id`、`request_id`、`accepted`、`reason` |
| ack 主题后缀 `/sync` | `run_id`、`through_seq`，确认已持久化的连续日志序号 |

遥测和回执封装可带 `journal_seq`。补传时加 `history:true`。事件使用
`run_id`、`event_seq`、`sim_time_utc`、`event_type`、`mode`、`detail`。
`mode` 可为 CLOUD、FALLBACK、RESYNC。正式边缘将 CONTROL 操作以及实际采用功率统一走本地网关。C 等待控制 ACK 才向页面报告确认。

正式云端以 `python -m src.cloud.main` 启动，读取团队 `strategy` 配置，并调用
B 的 `src.algorithms.<strategy>.schedule(PublicSnapshot)`。
其返回会话 kW 映射或 `PowerPlan`；C 发送计划，B 网关校验后调用 A 引擎执行。
几个算法模块尚未实现时，`/health` 会报告不可用，C 仍可接收入库。验收发布器的本地 EDF 和 ACK
用于人工演示，三方联合验收应替换为 B 的正式网关。

`GET /state` 输出当前公开快照、最近实际执行、边缘在线和模式。
`GET /series?run_id=...` 返回执行报告，`GET /events?run_id=...` 返回事件、计划和回执。
`GET /metrics?run_id=...` 当前提供记录数量和实际峰值，正式指标由 B 提供。
`GET /runs/{run_id}/export` 导出配置、来源哈希、队列、日志和功率图。

正式批量通过 `--adapter module:function --reference-peak-kw <开发集ASAP峰值>` 接入。
适配器输入 `(config, run_id)`，输出 `records`、`metrics`、`cohort` 和 `provenance`。
`records` 按 snapshot、execution、command、ack、event、trace 分类。真实事件由 A 执行器持有，
适配器只回交已发生记录、各次运行指标和冻结队列的来源信息。
