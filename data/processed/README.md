# 清洗与审计结果

负责人 A。使用 `python -m src.data.normalize --audit --sync-config` 重新生成。
清洗默认路径来自统一配置；数据查询/容差在`config/data.yaml`，模型/运行/路径在`config/base.yaml`。
`--sync-config`只更新data.yaml查询窗口。若临时使用`--out`，请同时指定独立`--manifest`；正式验收应保持产物路径与配置一致。

- `events.jsonl`：执行器私有完整事件流，按 effective_at 和类型优先级排序。
- `history.jsonl`：仅离线历史统计；实际拔枪、历史交付量、完成时刻和历史电流/pilot，不传给算法或在线遥测。
- `audit.csv`：每个原始记录一行，含资格、标记、排除理由和 input_audit。
- `selection.json`：开发候选及原因，尚未冻结为训练/测试集。
- `audit_summary.json`：机器可读汇总。
- `audit_report.md`：质量问题解释和使用方法。

事件都有 schema_version、event_id、sequence、event_type、effective_at、session_id、station_id、source_record_index 和 payload。
PLUGIN 只公开连接时可见的信息；USER_UPDATE 只带该次累计目标、预计离站、原始提交时间和标记；UNPLUG 到真实拔枪时才释放。
同刻顺序：UNPLUG、PLUGIN、USER_UPDATE。早于插枪的轻微时钟误差会显式标记，不改原始记录。

调度器只能读取引擎按时间释放的当前快照，不得直接读取完整事件队列或私有审计表。
使用 `src.data.visibility.PrivateEventStream` 释放事件，使用 `src.common.schemas.PublicSnapshot` 作为唯一调度输入。
主队列按曾有效正目标筛选；后续0取消的会话仍保留。无申报或首次0只等待，不补默认需求。
更新按原modifiedAt和原数组索引排序；小偏差夹至插枪时刻后仍保持原提交顺序。
audit.csv新增站点时区、当地接入日期、首次正需求时刻、等待秒数及最后是否取消；非法时区明确排除。
不把历史实际交付量填成在线需求，不按查询终点截断真实拔枪。
CSV 使用 UTF-8 BOM 便于 Excel 查看；1/0 表示是/否，quality_flags 用竖线分隔。
manifest.json 必须为 complete 且各产物哈希匹配；in_progress 表示上次提交未完成，不能作为正式输入。
本章验收：`python -m src.data.check_chapter5 --check`，结果见 `runs/chapter5/`。
