"""A展示组件与报告证据边界：已发生电量、匿名化、数据版本和模式隔离。"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest

from scripts.render_A_report import build_report, validate_sources
from ui.a_components import session_rows, trace_series, vehicle_rows


def _trace():
    return [{"start_sim": "2019-05-01T09:00:00Z", "end_sim": "2019-05-01T09:10:00Z",
             "elapsed_seconds": 600, "capacity_kw": 6, "power_kw": {"private-session-78492": 6},
             "delivered_delta_kwh": {"private-session-78492": 1}}]


def _session():
    return {"session_id": "private-session-78492", "station_id": "private-station-28471", "userID": "private-user-94812",
            "state": "DISCONNECTED", "delivered_energy_kwh": 1, "target_energy_kwh": 1,
            "actual_disconnect_observed_utc": "2019-05-01T09:10:00Z"}


def _write(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _evidence_tree(root: Path) -> dict:
    """人工最小测试目录，不读取项目的真实数据、令牌或旧验收报告。"""
    paths = {"raw_data": root / "data/raw/source.json", "manifest": root / "data/raw/manifest.json",
             "audit_summary": root / "data/processed/audit_summary.json", "audit_csv": root / "data/processed/audit.csv",
             "processed_events": root / "data/processed/events.jsonl", "historical_sessions": root / "data/processed/history.jsonl",
             "selection": root / "data/processed/selection.json", "audit_report": root / "data/processed/audit_report.md",
             "runs_dir": root / "runs"}
    config = {"paths": paths, "config_file": root / "config/base.yaml", "data_config_file": root / "config/data.yaml"}
    for path in (paths["raw_data"], config["config_file"], config["data_config_file"],
                 root / "requirements-lock.txt", root / "src/data/normalize.py", root / "data/fixtures/three_cars.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[]", encoding="utf-8")
    audit = {"source_record_count": 1, "accepted_session_count": 1, "main_candidate_session_count": 1,
             "event_count": 3, "excluded_record_count": 0, "sessions_without_user_inputs": 0}
    for key in ("audit_csv", "processed_events", "historical_sessions", "selection", "audit_report"):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
        paths[key].write_text("[]", encoding="utf-8")
    _write(paths["audit_summary"], audit)
    mapping = {"audit_summary.json": "audit_summary", "audit.csv": "audit_csv", "events.jsonl": "processed_events",
               "history.jsonl": "historical_sessions", "selection.json": "selection", "audit_report.md": "audit_report"}
    manifest = {"status": "complete", "summary": audit, "source_sha256": _digest(paths["raw_data"]),
                "normalizer_sha256": _digest(root / "src/data/normalize.py"),
                "outputs": {name: {"sha256": _digest(paths[key])} for name, key in mapping.items()}}
    _write(paths["manifest"], manifest)
    cases = {}
    for mode in ("fixture", "real"):
        folder = paths["runs_dir"] / "chapter9" / mode
        folder.mkdir(parents=True)
        contents = {"trace.jsonl": _trace(), "sessions.jsonl": [_session()],
                    "execution_reports.jsonl": [{"vehicles": [], "sim_time_utc": "2019-05-01T09:10:00Z"}],
                    "commands.jsonl": [], "decisions.jsonl": []}
        for name, rows in contents.items():
            (folder / name).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        summary = {"data_mode": mode, "status": "passed", "session_count": 1, "telemetry_count": 1,
                   "total_delivered_energy_kwh": 1, "peak_power_kw": 6, "assumptions": {"capacity_kw": 6},
                   "energy_conservation_passed": True, "source_sha256": manifest["source_sha256"],
                   "artifacts_sha256": {name: _digest(folder / name) for name in contents}}
        if mode == "real":
            summary.update(event_count=3, repeatability_passed=True,
                           signal="fixed_power_probe_physics_only_not_B_strategy_or_benchmark")
        else:
            summary.update(source_sha256=_digest(root / "data/fixtures/three_cars.json"),
                           signal="manual_device_acceptance_plan_not_algorithm")
        _write(folder / "summary.json", summary)
        cases[mode] = summary
    protected = (paths["raw_data"], config["config_file"], config["data_config_file"], root / "requirements-lock.txt")
    model = {"status": "passed", "checked_at_utc": datetime.now(timezone.utc).isoformat(),
             "unit_tests": {"run": 1, "errors": 0, "failures": 0}, "protected_sha256": {str(p): _digest(p) for p in protected},
             **cases}
    _write(paths["runs_dir"] / "chapter9/model_check.json", model)
    return config


class AComponentTests(unittest.TestCase):
    def test_vehicle_table_has_only_anonymous_display_values_and_does_not_mutate_source(self):
        source = _session()
        original = copy.deepcopy(source)
        rows = session_rows([source])
        result = json.dumps(rows)
        for field in ("session_id", "station_id", "userID", "actual_disconnect_observed_utc"):
            self.assertNotIn(field, result)
            self.assertNotIn(source[field], result)
        self.assertEqual(rows[0]["vehicle"], "vehicle001")
        self.assertEqual(rows[0]["target_completion_percent"], 100)
        self.assertEqual(source, original)

    def test_current_report_has_stable_explicit_aliases_and_missing_target_is_not_soc(self):
        vehicle = {**_session(), "state": "WAITING", "target_energy_kwh": None,
                   "delivered_energy_kwh": 0, "actual_power_kw": 0}
        rows = vehicle_rows({"sim_time_utc": "2019-05-01T09:00:00Z", "vehicles": [vehicle]},
                            aliases={vehicle["session_id"]: "vehicle036"})
        self.assertEqual(rows[0]["vehicle"], "vehicle036")
        self.assertIsNone(rows[0]["target_completion_percent"])
        with self.assertRaises(ValueError):
            vehicle_rows({"sim_time_utc": "2019-05-01T09:00:00Z", "vehicles": [vehicle]},
                         aliases={vehicle["session_id"]: vehicle["session_id"]})

    def test_cumulative_energy_uses_recorded_executed_delta_instead_of_reintegrating_power(self):
        trace = _trace()
        # 设备已记录实际供电480秒；展示应使用其0.8kWh结果，不按整段600秒重算为1。
        trace[0]["active_seconds"] = {"private-session-78492": 480}
        trace[0]["delivered_delta_kwh"]["private-session-78492"] = .8
        result = trace_series(trace)
        self.assertEqual(result["delivered_energy_kwh"], [0, .8])
        self.assertEqual(result["power_kw"][-1], 0)
        self.assertNotIn("private-session-78492", json.dumps(result))

    def test_rejects_invalid_trajectory_time_energy_and_capacity(self):
        for field, value in (("start_sim", "2019-05-01T09:00:00"), ("end_sim", "2019-05-01T08:00:00Z"),
                             ("elapsed_seconds", 599), ("capacity_kw", True), ("capacity_kw", 5)):
            with self.subTest(field=field, value=value):
                trace = _trace()
                trace[0][field] = value
                with self.assertRaises(ValueError):
                    trace_series(trace)
        for value in (-1, float("nan"), True):
            trace = _trace()
            trace[0]["delivered_delta_kwh"]["private-session-78492"] = value
            with self.assertRaises(ValueError):
                trace_series(trace)

    def test_rejects_duplicate_sessions_and_live_records_as_completed_results(self):
        with self.assertRaises(ValueError):
            session_rows([_session(), _session()])
        with self.assertRaises(ValueError):
            session_rows([{**_session(), "state": "CHARGING"}])

    def test_rejects_discontinuous_or_overlapping_trace(self):
        for start in ("2019-05-01T09:09:00Z", "2019-05-01T09:11:00Z"):
            later = {**_trace()[0], "start_sim": start, "end_sim": "2019-05-01T09:20:00Z"}
            with self.assertRaises(ValueError):
                trace_series(_trace() + [later])


class AReportEvidenceTests(unittest.TestCase):
    def test_report_is_standalone_anonymous_and_labels_fixture_and_real_physics_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _evidence_tree(root)
            report = build_report(config, project_root=root)
            html = Path(report["output"]).read_text(encoding="utf-8")
            self.assertIn("人工三车手算验收", html)
            self.assertIn("固定测试功率发生器", html)
            self.assertIn("不是电池SOC", html)
            self.assertIn("设备MQTT传输", html)
            self.assertNotIn("<script src=", html)
            for value in ("private-session-78492", "private-station-28471", "private-user-94812"):
                self.assertNotIn(value, html)

    def test_rejects_changed_trace_even_if_prior_model_status_is_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _evidence_tree(root)
            trace = config["paths"]["runs_dir"] / "chapter9/real/trace.jsonl"
            trace.write_text("[]\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "轨迹或结果已变化"):
                validate_sources(config, project_root=root)

    def test_rejects_report_when_source_code_is_newer_than_model_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _evidence_tree(root)
            changed = root / "src/changed.py"
            changed.write_text("# changed", encoding="utf-8")
            later = datetime.now(timezone.utc).timestamp() + 3
            os.utime(changed, (later, later))
            with self.assertRaisesRegex(ValueError, "源码或测试"):
                validate_sources(config, project_root=root)

    def test_rejects_modes_and_unfinished_test_results(self):
        for change in ("mode", "tests"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                config = _evidence_tree(root)
                path = config["paths"]["runs_dir"] / "chapter9/model_check.json"
                model = json.loads(path.read_text(encoding="utf-8"))
                if change == "mode":
                    folder = config["paths"]["runs_dir"] / "chapter9/real/summary.json"
                    summary = json.loads(folder.read_text(encoding="utf-8"))
                    summary["data_mode"] = "fixture"
                    model["real"] = summary
                    _write(folder, summary)
                else:
                    model["unit_tests"]["failures"] = 1
                _write(path, model)
                with self.assertRaises(ValueError):
                    validate_sources(config, project_root=root)

    def test_rejects_changed_raw_data_instead_of_displaying_previous_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = _evidence_tree(root)
            config["paths"]["raw_data"].write_text("[1]", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "原始JSON"):
                validate_sources(config, project_root=root)


if __name__ == "__main__":
    unittest.main()
