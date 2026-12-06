"""把正式策略回放接到批量记录包，各策略共用同一事件流。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from src.data.synthetic import read_events, read_manifest
from src.edge.check_model import _real_events


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


class RealReplayAdapter:
    """每个batch冻结输入一次，B算法仍然只能接收A释放的公开快照。"""

    def __init__(self, config, *, synthetic_input=None):
        if config["data_mode"] != "real":
            raise ValueError("正式批量须使用基准模型配置 data_mode=real")
        if synthetic_input is None:
            self.mode = "real"
            self.events, manifest = _real_events(config)
            self.raw_sha256 = manifest["source_sha256"]
            self.events_sha256 = _sha(config["paths"]["processed_events"])
            self.manifest_sha256 = _sha(config["paths"]["manifest"])
            self.source_hashes = {"raw_data": self.raw_sha256, "events.jsonl": self.events_sha256,
                                  "manifest.json": self.manifest_sha256}
            self.provenance = {"source_sha256": self.raw_sha256, "events_sha256": self.events_sha256,
                               "source_manifest_sha256": self.manifest_sha256,
                               "data_source": "ACN-Data official historical charging sessions"}
            scope = "current_historical_sample_not_independent_test_set"
        else:
            self.mode = "synthetic"
            self.provenance = read_manifest(synthetic_input)
            self.events = read_events(synthetic_input, self.provenance)
            self.events_sha256 = self.provenance["events_sha256"]
            self.source_hashes = {"events.jsonl": self.events_sha256,
                                  "manifest.json": _sha(synthetic_input / "manifest.json")}
            scope = "seeded_synthetic_scenario"
        self.reference_peak_kw = None
        all_ids = {row["session_id"] for row in self.events}
        eligible = {row["session_id"] for row in self.events
                    if row["event_type"] == "USER_UPDATE" and (row["payload"].get("target_energy_kwh") or 0) > 0}
        kind = "frozen_real_development_cohort" if self.mode == "real" else "frozen_synthetic_cohort"
        self.cohort = {"kind": kind, "session_ids": sorted(all_ids),
                       "eligible_session_ids": sorted(eligible), "excluded_session_ids": sorted(all_ids - eligible),
                       "events_sha256": self.events_sha256,
                       "rule": "同一来源清洗后的全部有效会话；曾有正目标者作为候选；正式指标由B按最终目标计算",
                       "evaluation_scope": scope}

    def __call__(self, config, run_id):
        from src.edge.integration import run_real_once

        if config["strategy"] not in {"asap", "equal_share", "edf", "rolling_lp"}:
            raise ValueError("正式批量只支持ASAP参考及B的三个正式策略")
        if self.mode == "real":
            if _sha(config["paths"]["processed_events"]) != self.events_sha256:
                raise ValueError("批量期间事件文件变化，拒绝混用不同队列")
            if _sha(config["paths"]["raw_data"]) != self.raw_sha256:
                raise ValueError("批量期间原始样本变化，拒绝混用不同来源")
        output_root = Path(config["paths"]["runs_dir"]) / ("b_execution" if self.mode == "real" else "synthetic_execution")
        run_folder = output_root / run_id
        if run_folder.exists():
            raise ValueError("run_id已存在，拒绝覆盖正式回放结果")
        model = {key: config[key] for key in (
            "capacity_kw", "max_vehicle_power_kw", "control_period_seconds", "efficiency", "enforce_site_cap")}
        summary = run_real_once(
            config["strategy"], events=self.events, model=model, run_id=run_id,
            output_root=output_root,
            source_sha256=self.source_hashes,
            reply_timeout_wall_seconds=config["reply_timeout_wall_seconds"],
            reference_peak_kw=self.reference_peak_kw,
            energy_tolerance_kwh=config["energy_tolerance_kwh"], data_mode=self.mode)
        failed = [item["check"] for item in summary["invariants"] if not item["passed"]]
        if failed:
            raise ValueError("B回放约束检查未通过：" + ",".join(failed))
        reports = _rows(run_folder / "execution_reports.jsonl")
        snapshots = {row["public_snapshot"]["snapshot_seq"]: row["public_snapshot"] for row in reports}
        completed = summary["sessions"]
        packets = [{"schema_version": 1, "run_id": run_id, "session_seq": seq,
                    "sim_time_utc": row["actual_disconnect_observed_utc"],
                    "session": {key: row[key] for key in (
                        "session_id", "station_id", "target_energy_kwh", "delivered_energy_kwh",
                        "actual_disconnect_observed_utc", "state")}}
                   for seq, row in enumerate(completed, 1)]
        records = {"snapshot": [snapshots[key] for key in sorted(snapshots)], "execution": reports,
                   "command": _rows(run_folder / "commands.jsonl"), "ack": _rows(run_folder / "acks.jsonl"),
                   "event": _rows(run_folder / "link_events.jsonl"), "session": packets,
                   "trace": _rows(run_folder / "trace.jsonl"),
                   "solver": _rows(run_folder / "solver_records.jsonl")}
        if config["strategy"] == "asap":
            self.reference_peak_kw = summary["metrics"]["peak_power_kw"]
        return {"records": records, "metrics": summary["metrics"], "cohort": self.cohort,
                "provenance": {**self.provenance,
                               "replay_engine": "A SimulationEngine + B EdgeGateway and formal algorithms",
                               "b_execution_directory": str(run_folder.relative_to(config["paths"]["runs_dir"])),
                               "all_invariants_passed": True,
                               "solver_summary_source": "B calculate_run_metrics on actual strategy calls",
                               "evaluation_scope": self.cohort["evaluation_scope"]}}
