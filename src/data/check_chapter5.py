"""第5章一键验收。校验真实产物、回放可见性、变更未来信息并运行边界测试。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from contextlib import redirect_stderr
from datetime import timedelta
import hashlib
import io
import json
from pathlib import Path
import unittest

from src.common.config import load_config
from src.common.schemas import PublicSnapshot
from src.data.normalize import PROJECT_ROOT, atomic_write, json_text, normalize, parse_time, strict_loads, utc
from src.data.visibility import PrivateEventStream


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _jsonl(path: Path) -> list[dict]:
    return [strict_loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def check(config: dict) -> tuple[dict, dict[str, dict]]:
    paths = config["paths"]
    raw_file, manifest_file = paths["raw_data"], paths["manifest"]
    processed = paths["processed_events"].parent
    manifest = strict_loads(manifest_file.read_text(encoding="utf-8-sig"))
    _require(manifest.get("status") == "complete", "manifest未完成，请先重新标准化")
    original_sha = _sha(raw_file)
    _require(original_sha == manifest["source_sha256"], "原始文件与manifest哈希不一致")
    _require(_sha(PROJECT_ROOT / "src/data/normalize.py") == manifest["normalizer_sha256"],
             "清洗代码已改变，请先重新标准化")
    _require("history.jsonl" in manifest["outputs"], "缺少本章离线历史产物，请先重新标准化")
    artifact_keys = {"events.jsonl": "processed_events", "history.jsonl": "historical_sessions",
                     "audit.csv": "audit_csv", "selection.json": "selection",
                     "audit_summary.json": "audit_summary", "audit_report.md": "audit_report"}
    artifact_files = {}
    for name, spec in manifest["outputs"].items():
        _require(Path(name).name == name, "manifest产物名称不安全")
        _require(name in artifact_keys, "manifest含不支持的产物")
        declared_path = Path(spec["path"]) if "path" in spec else processed / name
        file = (declared_path if declared_path.is_absolute() else PROJECT_ROOT / declared_path).resolve()
        _require(file == paths[artifact_keys[name]], f"产物路径与有效配置不一致：{name}")
        artifact_files[name] = file
        _require(file.is_file() and _sha(file) == spec["sha256"] and file.stat().st_size == spec["bytes"],
                 f"产物缺失或哈希不一致：{name}")
    raw = strict_loads(raw_file.read_text(encoding="utf-8-sig"))
    result = normalize(raw, early_input_tolerance_seconds=manifest["summary"]["early_input_tolerance_seconds"])
    events = _jsonl(artifact_files["events.jsonl"])
    _require(events == result["events"], "落盘事件与当前清洗规则不一致")
    _require(_jsonl(artifact_files["history.jsonl"]) == result["history"], "离线历史产物不一致")
    _require(result["summary"] == manifest["summary"], "审计汇总不一致")
    _require(bool(events), "没有可用于本章联调的事件")

    def make_stream(items, run_id="chapter5_audit"):
        return PrivateEventStream(items, run_id=run_id, capacity_kw=config["capacity_kw"],
                                  max_vehicle_power_kw=config["max_vehicle_power_kw"],
                                  control_period_seconds=config["control_period_seconds"])

    stream = make_stream(events)
    snapshots = 0
    for time in sorted({e["effective_at"] for e in events}, key=parse_time):
        stream.advance_to(time)
        snap = stream.snapshot()
        _require(PublicSnapshot.from_dict(snap.to_dict()) == snap, "公开schema往返不一致")
        # 本章只释放事件，没有执行充电，所以绝不能出现历史交付电量。
        _require(all(v.delivered_energy_kwh == 0 for v in snap.vehicles), "历史电量泄漏到本次运行")
        snapshots += 1
    _require(not stream.snapshot().vehicles, "所有拔枪后仍有连接车辆")

    # 用同一真实样本，仅延后尚未知的真实拔枪、改未来申报及历史统计。
    cutoff = parse_time(events[0]["effective_at"])
    changed = deepcopy(raw)
    changed_rows = changed if isinstance(changed, list) else changed["_items"]
    unplug_changes = input_changes = 0
    for row in changed_rows:
        if not isinstance(row, dict):
            continue
        try:
            if parse_time(row.get("disconnectTime")) > cutoff:
                row["disconnectTime"] = utc(parse_time(row["disconnectTime"]) + timedelta(seconds=1))
                unplug_changes += 1
        except ValueError:
            pass
        row["kWhDelivered"] = 12345.0
        for entry in row.get("userInputs") or []:
            if isinstance(entry, dict):
                try:
                    if parse_time(entry.get("modifiedAt")) > cutoff and isinstance(entry.get("kWhRequested"), (int, float)):
                        entry["kWhRequested"] = float(entry["kWhRequested"]) + 1.0
                        input_changes += 1
                except ValueError:
                    pass
    altered = normalize(changed, early_input_tolerance_seconds=result["summary"]["early_input_tolerance_seconds"])
    _require(altered["summary"]["accepted_session_count"] == result["summary"]["accepted_session_count"],
             "未来变更导致结构资格变化，不能作为有效隔离对照")
    left, right = make_stream(events), make_stream(altered["events"])
    same_count = 0
    for time in (cutoff - timedelta(seconds=1), cutoff):
        left.advance_to(time)
        right.advance_to(time)
        _require(left.snapshot().to_dict() == right.snapshot().to_dict(), "尚未知的未来变化提前影响公开快照")
        same_count += 1

    connections = {e["session_id"]: parse_time(e["effective_at"]) for e in events if e["event_type"] == "PLUGIN"}
    first_updates = {}
    for event in events:
        if event["event_type"] == "USER_UPDATE":
            first_updates.setdefault(event["session_id"], event)
    first_positive = next((e for e in first_updates.values()
                           if parse_time(e["effective_at"]) > connections[e["session_id"]]),
                          next(iter(first_updates.values()), None))
    examples = {}
    if first_positive:
        at = parse_time(first_positive["effective_at"])
        demo = make_stream(events, "chapter5_visibility_demo")
        demo.advance_to(at - timedelta(seconds=1))
        examples["public_snapshot_before_request.json"] = demo.snapshot().to_dict()
        demo.advance_to(at)
        examples["public_snapshot_after_request.json"] = demo.snapshot().to_dict()
    output = io.StringIO()
    suite = unittest.defaultTestLoader.discover(str(PROJECT_ROOT / "tests"), pattern="test_*.py")
    with redirect_stderr(output):
        tests = unittest.TextTestRunner(stream=output, verbosity=1).run(suite)
    _require(tests.wasSuccessful(), "边界测试失败：\n" + output.getvalue())
    _require(_sha(raw_file) == original_sha, "验收过程中原始文件发生变化")
    return {
        "schema_version": 1, "status": "passed", "chapter": "5 字段清洗和信息隔离",
        "source_sha256_before": original_sha, "source_sha256_after": _sha(raw_file),
        "raw_unchanged": True, "source_record_count": result["summary"]["source_record_count"],
        "accepted_session_count": result["summary"]["accepted_session_count"],
        "main_candidate_session_count": result["summary"]["main_candidate_session_count"],
        "event_count": len(events), "event_type_counts": result["summary"]["event_type_counts"],
        "history_record_count": len(result["history"]), "visible_time_points_checked": snapshots,
        "future_truth_check": {"status": "passed", "cutoff_utc": utc(cutoff),
                               "unknown_unplug_times_changed": unplug_changes,
                               "future_user_inputs_changed": input_changes,
                               "equal_public_snapshot_count": same_count},
        "unit_tests": {"run": tests.testsRun, "failures": len(tests.failures), "errors": len(tests.errors)},
        "example_mode": "event_visibility_only_no_charging_or_algorithm_performance_claim",
        "example_session_id": first_positive["session_id"] if first_positive else None,
        "scope": "接口级隔离；完整事件积分、调度策略、MQTT和API闭环不在本次验收范围",
    }, examples


def main() -> None:
    parser = argparse.ArgumentParser(description="第5章字段清洗和信息隔离验收")
    parser.add_argument("--check", action="store_true", help="执行全部验收，默认即执行")
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    output_dir = None
    try:
        config = load_config(args.config)
        output_dir = config["paths"]["runs_dir"] / "chapter5"
        output_dir.mkdir(parents=True, exist_ok=True)
        atomic_write(output_dir / "chapter5_check.json", json_text({"status": "in_progress"}).encode("utf-8"))
        report, examples = check(config)
        for name, example in examples.items():
            atomic_write(output_dir / name, json_text(example).encode("utf-8"))
        text = ("# 第5章字段清洗和信息隔离验收\n\n"
                f"- 状态：{report['status']}。\n"
                f"- 真实会话：{report['source_record_count']}；主队列候选：{report['main_candidate_session_count']}。\n"
                f"- 私有事件：{report['event_count']}；离线历史：{report['history_record_count']}条。\n"
                f"- 已检查{report['visible_time_points_checked']}个事件时刻的公开快照。\n"
                f"- 测试：{report['unit_tests']['run']}项全部通过。\n"
                "- 未来真实拔枪、未来申报和历史交付量的变化没有提前改变公开输入。\n"
                f"- 原始JSON SHA256：`{report['source_sha256_before']}`，验收前后相同。\n\n"
                "公开示例是需求事件释放前后的快照，本次没有执行充电，已交付量均为0。\n"
                "完整电量积分与完成截断仍由第9章设备引擎实现；无调度效果结论。\n\n"
                "详细规则与三人用法见 docs/chapter5_handoff.md。\n")
        atomic_write(output_dir / "chapter5_check.md", text.encode("utf-8"))
        atomic_write(output_dir / "chapter5_check.json", json_text(report).encode("utf-8"))
        print(json.dumps({"status": "passed", "tests": report["unit_tests"]["run"],
                          "events": report["event_count"], "report": str(output_dir / "chapter5_check.md")}, ensure_ascii=True))
    except (ValueError, OSError, TypeError, KeyError, RuntimeError) as exc:
        if output_dir is not None:
            atomic_write(output_dir / "chapter5_check.json", json_text({"status": "failed", "error": str(exc)}).encode("utf-8"))
        parser.exit(1, f"第5章验收失败：{exc}\n")


if __name__ == "__main__":
    main()
