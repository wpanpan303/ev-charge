"""A：ACN 会话审计与标准化。仅使用 Python 标准库，不修改原始 JSON。

events.jsonl 是执行器私有的完整事件流，调度器只能接收当时释放的快照。
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sys
import tempfile
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

NORMALIZER_VERSION = "1.1.1"
SCHEMA_VERSION = 1
SOURCE_URL = "https://ev.caltech.edu/dataset.html"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRIORITY = {"UNPLUG": 0, "PLUGIN": 1, "USER_UPDATE": 2}


def parse_time(value: Any) -> datetime:
    """接受有时区的 RFC 1123 或 ISO 8601；拒绝猜测本机时区。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("时间缺失或不是字符串")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            result = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("时间无法解析") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("时间必须明确包含时区")
    return result.astimezone(timezone.utc)


def utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def finite_nonnegative(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def strict_loads(text: str) -> Any:
    def reject(value: str) -> None:
        raise ValueError(f"JSON 含非法常量 {value}，请核查原始文件")
    return json.loads(text, parse_constant=reject)


def normalize(raw: Any, *, early_input_tolerance_seconds: float = 5.0) -> dict[str, Any]:
    """纯函数，确定性生成事件、逐记录审计、候选清单与汇总。"""
    if not finite_nonnegative(early_input_tolerance_seconds):
        raise ValueError("申报时钟容差必须是有限非负秒数")
    try:
        ZoneInfo("America/Los_Angeles")
    except ZoneInfoNotFoundError as exc:
        raise ValueError("缺少 IANA 时区数据库；请在项目环境安装 tzdata 后重试") from exc
    if isinstance(raw, list):
        rows, metadata = raw, {}
    elif isinstance(raw, dict) and isinstance(raw.get("_items"), list):
        rows = raw["_items"]
        metadata = raw.get("_meta") or {}
        if not isinstance(metadata, dict):
            raise ValueError("_meta 必须是对象")
        links = raw.get("_links") or {}
        if isinstance(links, dict) and links.get("next"):
            raise ValueError("输入仍有下一页：请先取完分页，不能把单页当成完整导出")
        total = metadata.get("total")
        if isinstance(total, int) and not isinstance(total, bool) and total > len(rows):
            raise ValueError("_meta.total 大于当前记录数，请先取完分页")
    else:
        raise ValueError("需要 ACN 的 {_meta, _items} 导出对象或会话列表")
    if not rows:
        raise ValueError("输入没有会话记录，未生成看似成功的空数据集")

    audits: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for index, row in enumerate(rows):
        audit = {
            "source_record_index": index, "session_id": "", "station_id": "",
            "connection_time_utc": "", "disconnect_time_utc": "",
            "user_input_count": 0, "valid_update_count": 0,
            "first_effective_update_utc": "", "last_target_energy_kwh": "",
            "site_timezone": "", "connection_local_date": "",
            "first_positive_request_utc": "", "waiting_for_request_seconds": "",
            "last_target_cancelled": False,
            "accepted_for_events": False, "eligible_for_main_cohort": False,
            "exclusion_reason": "", "candidate_exclusion_reason": "",
            "kept_source_record_index": "", "quality_flags": [],
            "input_audit": [],
        }
        audits.append(audit)
        record = {"raw": row, "audit": audit, "index": index}
        records.append(record)
        if not isinstance(row, dict):
            audit["exclusion_reason"] = "RECORD_NOT_OBJECT"
            continue
        sid, station = row.get("sessionID"), row.get("stationID")
        if not isinstance(sid, str) or not sid.strip():
            audit["exclusion_reason"] = "MISSING_SESSION_ID"
            continue
        audit["session_id"] = sid
        if isinstance(station, str):
            audit["station_id"] = station
        record["canonical"] = json.dumps(row, sort_keys=True, ensure_ascii=False, allow_nan=False)
        groups[sid].append(record)

    # 先去重，再检查结构、时间和同桩重叠，避免废记录影响正常记录。
    for grouped in groups.values():
        if len(grouped) == 1:
            continue
        if len({entry["canonical"] for entry in grouped}) > 1:
            for entry in grouped:
                entry["audit"]["exclusion_reason"] = "CONFLICTING_SESSION_ID"
        else:
            grouped[0]["audit"]["quality_flags"].append("EXACT_DUPLICATE_REMOVED")
            for entry in grouped[1:]:
                entry["audit"]["exclusion_reason"] = "EXACT_DUPLICATE"
                entry["audit"]["kept_source_record_index"] = grouped[0]["index"]

    by_station: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        audit, row = record["audit"], record["raw"]
        if audit["exclusion_reason"]:
            continue
        if not audit["station_id"].strip():
            audit["exclusion_reason"] = "MISSING_STATION_ID"
            continue
        try:
            arrival = parse_time(row.get("connectionTime"))
            departure = parse_time(row.get("disconnectTime"))
        except ValueError:
            audit["exclusion_reason"] = "INVALID_SESSION_TIME"
            continue
        if departure <= arrival:
            audit["exclusion_reason"] = "NONPOSITIVE_SESSION_DURATION"
            continue
        zone_name = row.get("timezone")
        if not isinstance(zone_name, str) or not zone_name.strip():
            audit["exclusion_reason"] = "MISSING_SITE_TIMEZONE"
            continue
        try:
            zone = ZoneInfo(zone_name)
        except (ZoneInfoNotFoundError, ValueError):
            audit["exclusion_reason"] = "INVALID_SITE_TIMEZONE"
            continue
        audit["site_timezone"] = zone_name
        audit["connection_local_date"] = arrival.astimezone(zone).date().isoformat()
        record.update(arrival=arrival, departure=departure, zone=zone)
        audit["connection_time_utc"], audit["disconnect_time_utc"] = utc(arrival), utc(departure)
        by_station[audit["station_id"]].append(record)

    for station_records in by_station.values():
        ordered = sorted(station_records, key=lambda entry: (entry["arrival"], entry["index"]))
        for i, left in enumerate(ordered):
            for right in ordered[i + 1:]:
                if right["arrival"] >= left["departure"]:
                    break
                left["audit"]["exclusion_reason"] = "STATION_TIME_OVERLAP"
                right["audit"]["exclusion_reason"] = "STATION_TIME_OVERLAP"

    events: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []

    def emit(record: dict, kind: str, moment: datetime, payload: dict, suffix: str) -> None:
        audit = record["audit"]
        events.append({
            "schema_version": SCHEMA_VERSION,
            "event_id": f'{audit["session_id"]}:{kind}:{suffix}',
            "event_type": kind, "effective_at": utc(moment),
            "session_id": audit["session_id"], "station_id": audit["station_id"],
            "source_record_index": record["index"], "payload": payload,
        })

    for record in records:
        audit, row = record["audit"], record["raw"]
        if audit["exclusion_reason"]:
            audit["candidate_exclusion_reason"] = audit["exclusion_reason"]
            continue
        arrival, departure = record["arrival"], record["departure"]
        audit["accepted_for_events"] = True
        done = row.get("doneChargingTime")
        if done is not None:
            try:
                if parse_time(done) > departure:
                    audit["quality_flags"].append("HISTORICAL_DONE_AFTER_DISCONNECT")
            except ValueError:
                audit["quality_flags"].append("INVALID_HISTORICAL_DONE_TIME")
        historical_energy = row.get("kWhDelivered")
        if historical_energy is not None and not finite_nonnegative(historical_energy):
            audit["quality_flags"].append("INVALID_HISTORICAL_DELIVERED_ENERGY")
            historical_energy = None
        history.append({
            "schema_version": SCHEMA_VERSION, "visibility": "offline_history_only",
            "source_record_index": record["index"], "session_id": audit["session_id"],
            "station_id": audit["station_id"], "site_timezone": audit["site_timezone"],
            "connection_local_date": audit["connection_local_date"],
            "connection_time_utc": utc(arrival), "actual_disconnect_time_utc": utc(departure),
            "historical_delivered_energy_kwh": historical_energy,
            "historical_done_charging_time_raw": done,
            "historical_charging_current": row.get("chargingCurrent"),
            "historical_pilot_signal": row.get("pilotSignal"),
        })
        inputs = row.get("userInputs")
        if inputs is None or inputs == []:
            audit["quality_flags"].append("NO_USER_INPUTS")
            inputs = []
        elif not isinstance(inputs, list):
            audit["quality_flags"].append("MALFORMED_USER_INPUTS")
            inputs = []
        audit["user_input_count"] = len(inputs)
        emit(record, "PLUGIN", arrival, {"timezone": audit["site_timezone"]}, "connection")
        pending_updates = []
        valid_updates = []
        for input_index, entry in enumerate(inputs):
            item = {"source_input_index": input_index, "accepted": False, "flags": []}
            audit["input_audit"].append(item)
            if not isinstance(entry, dict):
                item["flags"].append("INPUT_NOT_OBJECT")
                continue
            target = entry.get("kWhRequested")
            if not finite_nonnegative(target):
                item["flags"].append("INVALID_REQUEST_ENERGY")
                continue
            try:
                submitted = parse_time(entry.get("modifiedAt"))
                declared = parse_time(entry.get("requestedDeparture"))
            except ValueError:
                item["flags"].append("INVALID_INPUT_TIME")
                continue
            item["original_modified_at"] = utc(submitted)
            if submitted >= departure:
                item["flags"].append("INPUT_AT_OR_AFTER_DISCONNECT")
                continue
            early_seconds = max(0.0, (arrival - submitted).total_seconds())
            if early_seconds > early_input_tolerance_seconds:
                item["flags"].append("INPUT_BEFORE_CONNECTION_EXCEEDS_TOLERANCE")
                continue
            effective = max(arrival, submitted)
            if early_seconds > 0:
                item["flags"].append("INPUT_TIME_CLAMPED_TO_CONNECTION")
            if declared <= effective:
                item["flags"].append("DECLARED_DEPARTURE_NOT_IN_FUTURE")
            pending_updates.append((effective, submitted, input_index, float(target), declared, item))
        # 先按真实提交时间排序，再判断首次正需求；夹至插枪时刻不能打乱原顺序。
        has_positive_request = False
        for effective, submitted, input_index, target, declared, item in sorted(
                pending_updates, key=lambda update: (update[1], update[2])):
            if target == 0 and not has_positive_request:
                item["flags"].append("INITIAL_ZERO_REQUEST_NOT_ACTIVATED")
                continue
            has_positive_request = has_positive_request or target > 0
            item.update(accepted=True, effective_at=utc(effective), target_energy_kwh=target)
            valid_updates.append((effective, submitted, input_index, target))
            emit(record, "USER_UPDATE", effective, {
                "target_energy_kwh": target,
                "requested_departure_utc": utc(declared),
                "original_modified_at": utc(submitted),
                "source_input_index": input_index, "quality_flags": item["flags"].copy(),
            }, str(input_index))
        for item in audit["input_audit"]:
            audit["quality_flags"].extend(item["flags"])
        audit["quality_flags"] = sorted(set(audit["quality_flags"]))
        valid_updates.sort()
        audit["valid_update_count"] = len(valid_updates)
        if valid_updates:
            audit["first_effective_update_utc"] = utc(valid_updates[0][0])
            audit["first_positive_request_utc"] = utc(valid_updates[0][0])
            audit["waiting_for_request_seconds"] = (valid_updates[0][0] - arrival).total_seconds()
            audit["last_target_energy_kwh"] = valid_updates[-1][3]
            audit["last_target_cancelled"] = valid_updates[-1][3] == 0
        else:
            audit["waiting_for_request_seconds"] = (departure - arrival).total_seconds()
        audit["eligible_for_main_cohort"] = bool(valid_updates)
        if not audit["eligible_for_main_cohort"]:
            audit["candidate_exclusion_reason"] = ("NO_VALID_REQUEST" if not valid_updates
                                                     else "NO_POSITIVE_REQUEST")
        emit(record, "UNPLUG", departure, {}, "disconnect")

    events.sort(key=lambda entry: (
        parse_time(entry["effective_at"]), PRIORITY[entry["event_type"]],
        entry["session_id"], parse_time(entry["payload"].get("original_modified_at", entry["effective_at"])),
        entry["payload"].get("source_input_index", -1),
    ))
    for sequence, event in enumerate(events, 1):
        event["sequence"] = sequence
    if len({entry["event_id"] for entry in events}) != len(events):
        raise ValueError("内部事件 ID 不唯一，未输出结果")
    accepted = [entry for entry in audits if entry["accepted_for_events"]]
    candidates = [entry for entry in audits if entry["eligible_for_main_cohort"]]
    query_window = {}
    for source_key, target_key in (("start", "start_utc"), ("end", "end_utc")):
        if metadata.get(source_key) is not None:
            query_window[target_key] = utc(parse_time(metadata[source_key]))
    summary = {
        "schema_version": SCHEMA_VERSION, "normalizer_version": NORMALIZER_VERSION,
        "source_record_count": len(rows), "accepted_session_count": len(accepted),
        "excluded_record_count": len(rows) - len(accepted),
        "main_candidate_session_count": len(candidates),
        "main_candidate_coverage": len(candidates) / len(rows),
        "sessions_without_user_inputs": sum("NO_USER_INPUTS" in entry["quality_flags"] for entry in audits),
        "input_entry_count": sum(entry["user_input_count"] for entry in audits),
        "valid_user_update_count": sum(entry["valid_update_count"] for entry in audits),
        "event_count": len(events), "event_type_counts": dict(sorted(Counter(entry["event_type"] for entry in events).items())),
        "quality_flag_session_counts": dict(sorted(Counter(flag for entry in audits for flag in entry["quality_flags"]).items())),
        "exclusion_reason_counts": dict(sorted(Counter(entry["exclusion_reason"] for entry in audits if entry["exclusion_reason"]).items())),
        "source_site": metadata.get("site"), "query_window_utc": query_window,
        "event_time_span_utc": ({"start_utc": events[0]["effective_at"], "end_utc": events[-1]["effective_at"]} if events else {}),
        "early_input_tolerance_seconds": early_input_tolerance_seconds,
        "remote_export_completeness": "not_independently_verified",
        "user_id_field_exported": False,
        "timezone_policy": "require_valid_record_IANA_timezone_no_machine_fallback",
        "main_cohort_policy": "ever_valid_positive_request_before_unplug_including_later_cancellations",
        "history_record_count": len(history),
        "sessions_with_final_cancelled_target": sum(entry["last_target_cancelled"] for entry in audits),
        "candidate_arrival_local_date_counts": dict(sorted(Counter(
            entry["connection_local_date"] for entry in candidates).items())),
    }
    selection = {
        "schema_version": SCHEMA_VERSION,
        "status": "development_candidates_not_train_test_split",
        "rule": "结构有效且在拔枪前曾收到有效正目标；后续取消仍保留，非正式训练测试划分",
        "candidate_session_ids": sorted(entry["session_id"] for entry in candidates),
        "non_candidate_records": [{"source_record_index": entry["source_record_index"],
                                   "session_id": entry["session_id"],
                                   "reason": entry["candidate_exclusion_reason"]}
                                  for entry in audits if not entry["eligible_for_main_cohort"]],
    }
    return {"events": events, "history": history, "audit": audits, "selection": selection,
            "summary": summary, "source_metadata": metadata}


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def audit_csv(audits: list[dict[str, Any]]) -> str:
    columns = ["source_record_index", "session_id", "station_id", "connection_time_utc",
               "disconnect_time_utc", "user_input_count", "valid_update_count",
               "first_effective_update_utc", "last_target_energy_kwh", "accepted_for_events",
               "site_timezone", "connection_local_date", "first_positive_request_utc",
               "waiting_for_request_seconds", "last_target_cancelled",
               "eligible_for_main_cohort", "exclusion_reason", "candidate_exclusion_reason",
               "kept_source_record_index", "quality_flags", "input_audit"]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for source in audits:
        row = source.copy()
        row["accepted_for_events"] = int(row["accepted_for_events"])
        row["eligible_for_main_cohort"] = int(row["eligible_for_main_cohort"])
        row["last_target_cancelled"] = int(row["last_target_cancelled"])
        row["quality_flags"] = "|".join(row["quality_flags"])
        row["input_audit"] = json.dumps(row["input_audit"], ensure_ascii=False, sort_keys=True, allow_nan=False)
        writer.writerow(row)
    return "\ufeff" + output.getvalue()


def render_report(result: dict[str, Any]) -> str:
    summary = result["summary"]
    flags = summary["quality_flag_session_counts"]
    descriptions = {
        "NO_USER_INPUTS": "无用户申报：保留接入/拔枪占桩事件，不补造需求，不进入正需求候选队列。",
        "INPUT_TIME_CLAMPED_TO_CONNECTION": "申报略早于插枪：保留原提交时间，生效时刻夹至插枪，不改原始文件。",
        "HISTORICAL_DONE_AFTER_DISCONNECT": "历史完成时间晚于拔枪：只标记；不使用该历史完成字段驱动仿真。",
        "DECLARED_DEPARTURE_NOT_IN_FUTURE": "用户申报截止已过：保留原申报，后续由调度器按逾期规则处理。",
        "INITIAL_ZERO_REQUEST_NOT_ACTIVATED": "首次正目标前的0只作审计，车辆继续等待需求；正目标后的0才取消需求。",
    }
    lines = ["# ACN 数据审计与标准化结果", "",
             f'- 原始记录：{summary["source_record_count"]}；可生成事件的会话：{summary["accepted_session_count"]}；结构排除：{summary["excluded_record_count"]}。',
             f'- 正需求主实验候选：{summary["main_candidate_session_count"]}，占原始记录 {summary["main_candidate_coverage"]:.2%}。',
             f'- 有效申报更新：{summary["valid_user_update_count"]}；事件总数：{summary["event_count"]}。',
             f'- 事件类型：{json.dumps(summary["event_type_counts"], ensure_ascii=False)}。',
             f'- 查询窗口 UTC：{json.dumps(summary["query_window_utc"], ensure_ascii=False)}。',
             f'- 完整事件跨度 UTC：{json.dumps(summary["event_time_span_utc"], ensure_ascii=False)}。',
             "", "## 质量标记", ""]
    for flag, count in flags.items():
        lines.append(f'- `{flag}`：{count}个会话。{descriptions.get(flag, "详见 audit.csv 的逐项审计和 input_audit。")}')
    if not flags:
        lines.append("- 未发现已定义的质量标记。")
    lines += ["", "## 使用约定", "",
              "- events.jsonl 是执行器私有队列，不能整体提供给调度器。PLUGIN 不携带实际未来拔枪或完整用户申报。",
              "- 按 effective_at、类型优先级 UNPLUG/PLUGIN/USER_UPDATE、session_id、更新序号稳定排序；保留秒级时间。",
              "- 每次用户更新是累计目标，0为有效撤销；同参数重复提交仍保留事件。",
              "- 首次参与必须是正目标；后续取消的车辆仍保留主队列资格，不能事后删样本。",
              "- 日期按每条记录的有效IANA站点时区划分；缺失或非法时区明确排除，不猜电脑时区。",
              "- history.jsonl只作离线历史核对；公开快照的已交付量必须来自本次模型。",
              "- 不按查询终点截断拔枪；不把历史最终交付量当在线需求。",
              "- selection.json 只是本次开发候选，不是已经冻结的训练/测试划分。",
              "- CSV以UTF-8 BOM编码便于Excel查看；布尔值1表示是、0表示否。",
              "- 原始文件保持不变；导出格式和文件内一致性已检查，远端完整性未独立核验。",
              "- 本步骤不生成任何调度效果、SOC或已交付电量的仿真结论。", ""]
    return "\n".join(lines)


def source_note(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {"status": "not_provided"}
    content = path.read_bytes()
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = content.decode("utf-16" if content.startswith((b'\xff\xfe', b'\xfe\xff')) else "gb18030")
    fields = {}
    allowed = {"来源", "站点", "查询开始日期", "查询结束日期", "最低电量", "下载时间", "网页显示记录数"}
    for line in text.splitlines():
        key, sep, value = line.partition("：")
        if not sep:
            key, sep, value = line.partition(":")
        if sep and key.strip() in allowed:
            fields[key.strip()] = value.strip()
    return {"status": "user_provided_not_independently_verified", "filename": path.name,
            "sha256": hashlib.sha256(content).hexdigest(), "reported_fields": fields,
            "reported_download_timezone": "not_specified"}


def aligned_config(path: Path, metadata: dict[str, Any]) -> str:
    text = path.read_text(encoding="utf-8-sig")
    if metadata.get("site") and metadata["site"] != "caltech":
        raise ValueError("该项目默认站点为caltech，发现其他站点，未自动改写配置")
    for key in ("start", "end"):
        if not metadata.get(key):
            raise ValueError("元数据缺少查询窗口，不能自动同步配置")
    match = re.search(r"(?m)^acn:\s*$", text)
    if match is None:
        raise ValueError("配置中未找到acn区段")
    end = re.search(r"(?m)^[A-Za-z_][\w-]*:", text[match.end():])
    stop = match.end() + end.start() if end else len(text)
    block = text[match.end():stop]
    for key, value in (("start_time_utc", utc(parse_time(metadata["start"]))),
                       ("end_time_utc", utc(parse_time(metadata["end"])))):
        block, count = re.subn(rf"(?m)^  {key}:.*$", f"  {key}: {json.dumps(value)}", block)
        if count != 1:
            raise ValueError(f"配置中的 {key} 不唯一或缺失")
    result = text[:match.end()] + block + text[stop:]
    result = result.replace("# 第一份样本的候选查询条件；尚未下载，返回记录数需要实际核实。",
                            "# 当前原始样本的查询条件；已按文件内 _meta 核对。")
    result = result.replace("# UTC 结束时刻采用排他的上界，避免相邻日期重复取数。",
                            "# 此窗口仅记录取数条件；不据此截断窗口后拔枪的会话。")
    return result


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def atomic_write(path: Path, content: bytes) -> None:
    """同目录临时文件加替换；中断时不留下半个 JSON。"""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description="ACN审计与标准化，默认使用统一配置，保留原始文件")
    parser.add_argument("--input", type=Path, help="覆盖统一配置的原始数据路径")
    parser.add_argument("--out", type=Path, help="显式覆盖全部清洗产物的输出目录")
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument("--source-note", type=Path, default=None)
    parser.add_argument("--early-input-tolerance-seconds", type=float)
    parser.add_argument("--audit", action="store_true", help="兼容方案命令；默认始终生成审计")
    parser.add_argument("--sync-config", action="store_true", help="仅对齐acn查询起止时间")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--check-config", action="store_true", help="只检查配置，不生成文件")
    args = parser.parse_args()
    try:
        if __package__ in {None, ""}:
            sys.path.insert(0, str(PROJECT_ROOT))
        from src.common.config import load_config, config_summary
        config = load_config(args.config)
        if args.check_config:
            print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
            return
        path_keys = {"events.jsonl": "processed_events", "history.jsonl": "historical_sessions",
                     "audit.csv": "audit_csv", "selection.json": "selection",
                     "audit_summary.json": "audit_summary", "audit_report.md": "audit_report"}
        input_path = resolve_path(args.input) if args.input else config["paths"]["raw_data"]
        output_dir = resolve_path(args.out) if args.out else config["paths"]["processed_events"].parent
        output_paths = {name: output_dir / name if args.out else config["paths"][key] for name, key in path_keys.items()}
        original = input_path.read_bytes()
        raw = strict_loads(original.decode("utf-8-sig"))
        tolerance = args.early_input_tolerance_seconds if args.early_input_tolerance_seconds is not None else config["cleaning"]["early_input_tolerance_seconds"]
        result = normalize(raw, early_input_tolerance_seconds=tolerance)
        note_path = resolve_path(args.source_note) if args.source_note else next(
            (candidate for candidate in (input_path.parent / "source.txt", input_path.parent / "source.txt.txt") if candidate.is_file()), None)
        note = source_note(note_path)
        base_config_path = config["config_file"]
        config_path = config["data_config_file"]
        new_config = aligned_config(config_path, result["source_metadata"]) if args.sync_config else None
        manifest_path = resolve_path(args.manifest) if args.manifest else config["paths"]["manifest"]
        named_contents = {
            "events.jsonl": "".join(json.dumps(entry, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n" for entry in result["events"]),
            "history.jsonl": "".join(json.dumps(entry, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n" for entry in result["history"]),
            "audit.csv": audit_csv(result["audit"]), "selection.json": json_text(result["selection"]),
            "audit_summary.json": json_text(result["summary"]), "audit_report.md": render_report(result),
        }
        contents = {output_paths[name]: text for name, text in named_contents.items()}
        targets = [*contents, manifest_path]
        protected = {input_path, base_config_path, config_path}
        if note_path is not None:
            protected.add(note_path)
        if len(set(targets)) != len(named_contents) + 1 or any(path in protected for path in targets):
            raise ValueError("输出目标必须各不相同，且不能覆盖原始文件、来源说明或配置")
        if args.sync_config and config_path in {input_path, note_path}:
            raise ValueError("配置路径不能与输入文件重合")
        reported_count = note.get("reported_fields", {}).get("网页显示记录数")
        manifest = {
            "schema_version": SCHEMA_VERSION, "normalizer_version": NORMALIZER_VERSION,
            "normalizer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "status": "complete", "source_url": config["acn"]["source_url"],
            "source_file": input_path.name, "source_bytes": len(original),
            "source_sha256": hashlib.sha256(original).hexdigest(),
            "source_metadata": result["source_metadata"], "source_note": note,
            "reported_count_matches_file": (int(reported_count) == result["summary"]["source_record_count"] if reported_count and reported_count.isdigit() else None),
            "remote_export_completeness": "not_independently_verified",
            "summary": result["summary"],
            "outputs": {name: {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                "bytes": len(text.encode("utf-8")),
                                "path": (output_paths[name].relative_to(PROJECT_ROOT).as_posix()
                                         if output_paths[name].is_relative_to(PROJECT_ROOT) else str(output_paths[name]))}
                        for name, text in named_contents.items()},
            "config_query_window_sync_requested": args.sync_config,
            "original_file_modified": False,
        }
        # 各目标用同目录临时文件提交，支持统一配置将输出放在不同目录或磁盘。
        for path in targets:
            path.parent.mkdir(parents=True, exist_ok=True)
        if input_path.read_bytes() != original:
            raise ValueError("生成期间原始文件发生变化，未提交新的结果集")
        atomic_write(manifest_path, json_text({**manifest, "status": "in_progress"}).encode("utf-8"))
        for path, text in contents.items():
            atomic_write(path, text.encode("utf-8"))
        if new_config is not None:
            atomic_write(config_path, new_config.encode("utf-8"))
        atomic_write(manifest_path, json_text(manifest).encode("utf-8"))
        if input_path.read_bytes() != original:
            manifest["status"] = "source_changed_during_processing"
            atomic_write(manifest_path, json_text(manifest).encode("utf-8"))
            raise ValueError("处理期间原始文件发生变化，请重新审计")
        summary = result["summary"]
        print(json.dumps({"source_records": summary["source_record_count"],
                          "accepted_sessions": summary["accepted_session_count"],
                          "main_candidates": summary["main_candidate_session_count"],
                          "event_count": summary["event_count"],
                          "event_types": summary["event_type_counts"],
                          "manifest": str(manifest_path), "output_dir": str(output_dir),
                          "raw_unchanged": True}, ensure_ascii=True, indent=2))
    except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"标准化失败：{exc}\n")


if __name__ == "__main__":
    main()
