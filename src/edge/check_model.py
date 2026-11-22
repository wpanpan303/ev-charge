"""A设备模型的一键验收：人工手算 + 真实事件功率探针；无B/C业务依赖。"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr
from datetime import datetime, timezone
import hashlib
import io
import json
import math
from pathlib import Path
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from src.common.config import PROJECT_ROOT, load_config
from src.common.schemas import PublicSnapshot
from src.data.normalize import atomic_write, json_text, normalize, parse_time, strict_loads
from src.edge.engine import SimulationEngine


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, text.encode("utf-8"))


def _jsonl(rows) -> str:
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n" for row in rows)


def _fixed_power_probe(snapshot: PublicSnapshot) -> dict[str, float]:
    """只为检验物理执行产生一个恒功率信号，非B的正式基线/优化策略。"""
    powers = {vehicle.session_id: 0.0 for vehicle in snapshot.vehicles}
    for vehicle in snapshot.vehicles:
        if vehicle.target_energy_kwh is not None and vehicle.target_energy_kwh > vehicle.delivered_energy_kwh:
            powers[vehicle.session_id] = min(snapshot.capacity_kw, vehicle.max_power_kw)
            break
    return powers


def _summarize(model: SimulationEngine, expected_session_count: int, efficiency: float) -> dict:
    sessions, trace = model.completed_sessions(), model.trace()
    _require(not model.snapshot().vehicles, "最后拔枪后仍有连接会话")
    _require(len(sessions) == expected_session_count, "会话封存数量与输入不一致")
    delivered = math.fsum(row["delivered_energy_kwh"] for row in sessions)
    integrated = math.fsum(math.fsum(row["delivered_delta_kwh"].values()) for row in trace)
    grid = math.fsum(math.fsum(row["grid_energy_kwh"].values()) for row in trace)
    _require(math.isclose(delivered, integrated, rel_tol=1e-10, abs_tol=1e-9), "最终电量与逐段增量不守恒")
    _require(math.isclose(delivered, grid * efficiency, rel_tol=1e-10, abs_tol=1e-9), "功率/时长/效率与交付电量不守恒")
    for row in trace:
        _require(math.fsum(row["power_kw"].values()) <= row["capacity_kw"] + 1e-9, "测试功率信号超过容量")
        _require(all(value >= 0 for value in row["delivered_delta_kwh"].values()), "电量增量为负")
        _require(all(value <= row["elapsed_seconds"] + 1e-6 for value in row["active_seconds"].values()), "供电时长大于区间时长")
    reports = model.telemetry_log()
    _require(len({r["execution_seq"] for r in reports}) == len(reports), "执行记录序号重复")
    return {"status": "passed", "session_count": len(sessions), "interval_count": len(trace),
            "command_count": len(model.command_log()), "decision_count": len(model.decision_log()),
            "telemetry_count": len(reports), "total_delivered_energy_kwh": delivered,
            "grid_energy_kwh": grid, "energy_conservation_passed": True,
            "peak_power_kw": max((math.fsum(row["power_kw"].values()) for row in trace), default=0.0),
            "last_unplug_utc": model.sim_time_utc}


def _save_case(model: SimulationEngine, summary: dict, output: Path) -> dict:
    rows = {"trace.jsonl": model.trace(), "commands.jsonl": model.command_log(),
            "decisions.jsonl": model.decision_log(), "execution_reports.jsonl": model.telemetry_log(),
            "sessions.jsonl": model.completed_sessions()}
    hashes = {}
    for name, content in rows.items():
        _write(output / name, _jsonl(content))
        hashes[name] = _sha(output / name)
    summary["artifacts_sha256"] = hashes
    _write(output / "summary.json", json_text(summary))
    if model.command_log():
        _write(output / "example_plan.json", json_text(model.command_log()[0]))
    reports = model.telemetry_log()
    if reports:
        _write(output / "example_snapshot.json", json_text(reports[0]["public_snapshot"]))
        adopted = next((row for row in reports if row["command_id"] is not None), reports[0])
        _write(output / "example_execution_report.json", json_text(adopted))
    return summary


def _package_handoff(output: Path) -> Path:
    """增量对接包只按白名单收集A文件、人工示例与验收摘要。"""
    sources = ("src/common/control.py", "src/data/visibility.py", "src/edge/device.py", "src/edge/engine.py",
               "src/edge/main.py", "src/edge/check_model.py", "tests/test_control.py", "tests/test_device.py",
               "tests/test_engine.py", "tests/test_model_runner.py", "data/fixtures/three_cars.json",
               "data/fixtures/three_cars_case.json", "docs/chapter9_A_guide.md",
               "docs/chapter9_manual_expected.md", "docs/chapter9_interface_handoff.md")
    files = {name: PROJECT_ROOT / name for name in sources}
    for name in ("example_snapshot.json", "example_plan.json", "example_execution_report.json"):
        files["examples/" + name] = output / "fixture" / name
    files["acceptance/model_check.md"] = output / "model_check.md"
    manifest = {"schema_version": 1, "package_kind": "A_incremental_handoff_after_chapter7",
                "interface_status": "pending_B_C_review", "files_sha256": {name: _sha(path) for name, path in files.items()}}
    readme = ("# A设备模型增量对接包\n\n"
              "前提：三人已同步第5、7章公共代码、统一配置和依赖。\n"
              "本包只含A相关增量、人工样例和接口提案。请在各自分支逐项合并，保留B/C已有实现。\n"
              "不包含.env、令牌、.venv、真实私有事件、数据库或第三方可执行文件。\n"
              "先阅读docs/chapter9_A_guide.md及chapter9_interface_handoff.md。\n"
              "B确认计划/网关接口，C确认execution_seq、实际状态与落库，三人评审后冻结。\n"
              "当前G1等待B/C接入，真实回放只验证模型，不是正式策略实验。\n\n"
              "合并后在项目根运行：python -m src.edge.check_model --check\n")
    archive = output / "A_device_handoff.zip"
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as zipped:
        for name, path in files.items():
            zipped.writestr(name, path.read_bytes())
        zipped.writestr("HANDOFF_README.md", readme.encode("utf-8"))
        zipped.writestr("handoff_manifest.json", json_text(manifest).encode("utf-8"))
    return archive


def run_fixture(config: dict) -> dict:
    folder = PROJECT_ROOT / "data/fixtures"
    case = strict_loads((folder / "three_cars_case.json").read_text(encoding="utf-8-sig"))
    _require(case["data_mode"] == "fixture", "人工用例缺少fixture标记")
    source = folder / case["sessions_file"]
    result = normalize(strict_loads(source.read_text(encoding="utf-8-sig")))
    schedule = sorted(case["manual_schedule"], key=lambda row: parse_time(row["from_sim"]))
    def manual_signal(snapshot):
        known = [row for row in schedule if parse_time(row["from_sim"]) <= parse_time(snapshot.sim_time_utc)]
        configured = known[-1]["power_kw"] if known else {}
        return {v.session_id: configured.get(v.session_id, 0.0)
                if v.target_energy_kwh is not None and v.delivered_energy_kwh < v.target_energy_kwh else 0.0
                for v in snapshot.vehicles}
    model = SimulationEngine(result["events"], run_id="fixture_device_check", **case["model"])
    model.start()
    model.run_until(case["expected"]["last_unplug_utc"], manual_signal)
    summary = _summarize(model, 3, case["model"]["efficiency"])
    actual = {row["session_id"]: row["delivered_energy_kwh"] for row in model.completed_sessions()}
    for sid, expected in case["expected"]["delivered_energy_kwh"].items():
        _require(math.isclose(actual[sid], expected, abs_tol=1e-9), f"三车手算电量不符：{sid}")
        completed_at = next((row["end_sim"] for row in model.trace()
                             if math.fsum(t["delivered_delta_kwh"].get(sid, 0.0) for t in model.trace()
                                          if parse_time(t["end_sim"]) <= parse_time(row["end_sim"])) >= expected - 1e-10), None)
        _require(completed_at is not None and abs((parse_time(completed_at) - parse_time(case["expected"]["completion_time_utc"][sid])).total_seconds()) <= 1e-6,
                 f"三车手算完成时刻不符：{sid}")
    _require(math.isclose(summary["total_delivered_energy_kwh"], case["expected"]["total_delivered_energy_kwh"], abs_tol=1e-9), "人工样例总电量与期望不符")
    _require(math.isclose(summary["peak_power_kw"], case["expected"]["peak_power_kw"], abs_tol=1e-9), "人工样例峰值与期望不符")
    summary.update(data_mode="fixture", signal="manual_device_acceptance_plan_not_algorithm",
                   source_sha256=_sha(source), assumptions=case["model"], expected=case["expected"])
    return _save_case(model, summary, config["paths"]["runs_dir"] / "chapter9/fixture")


def _real_events(config: dict) -> tuple[list[dict], dict]:
    _require(config["data_mode"] == "real", "真实回放需要data_mode=real，不自动替换成人工数据")
    paths = config["paths"]
    manifest = strict_loads(paths["manifest"].read_text(encoding="utf-8-sig"))
    _require(manifest["status"] == "complete", "数据manifest未完成")
    _require(_sha(paths["raw_data"]) == manifest["source_sha256"], "原始数据哈希与manifest不符")
    _require(_sha(PROJECT_ROOT / "src/data/normalize.py") == manifest["normalizer_sha256"], "清洗代码与数据版本不符，请先重新标准化")
    spec = manifest["outputs"]["events.jsonl"]
    _require(_sha(paths["processed_events"]) == spec["sha256"], "私有事件哈希与manifest不符")
    events = [strict_loads(line) for line in paths["processed_events"].read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    _require(len(events) == manifest["summary"]["event_count"] and bool(events), "私有事件数量不符或为空")
    return events, manifest


def run_real(config: dict) -> dict:
    events, manifest = _real_events(config)
    assumptions = {key: config[key] for key in ("capacity_kw", "max_vehicle_power_kw", "control_period_seconds", "efficiency", "enforce_site_cap")}
    end = max((e["effective_at"] for e in events), key=parse_time)
    def replay():
        model = SimulationEngine(events, run_id="real_device_probe", **assumptions)
        model.start()
        model.run_until(end, _fixed_power_probe)
        return model
    model, repeated = replay(), replay()
    _require(model.trace() == repeated.trace() and model.command_log() == repeated.command_log()
             and model.completed_sessions() == repeated.completed_sessions(), "真实事件重复回放不一致")
    summary = _summarize(model, manifest["summary"]["accepted_session_count"], assumptions["efficiency"])
    summary.update(data_mode="real", signal="fixed_power_probe_physics_only_not_B_strategy_or_benchmark",
                   source_sha256=manifest["source_sha256"], event_count=len(events),
                   main_candidate_session_count=manifest["summary"]["main_candidate_session_count"],
                   repeatability_passed=True, assumptions=assumptions,
                   conclusion="仅验证真实事件驱动、功率执行与电量守恒，不产生正式调度策略性能结论")
    return _save_case(model, summary, config["paths"]["runs_dir"] / "chapter9/real")


def check(config: dict) -> dict:
    protected = [config["paths"]["raw_data"], config["config_file"], config["data_config_file"], PROJECT_ROOT / "requirements-lock.txt"]
    before = {str(path): _sha(path) for path in protected}
    fixture, real = run_fixture(config), run_real(config)
    output = io.StringIO()
    with redirect_stderr(output):
        suite = unittest.defaultTestLoader.discover(str(PROJECT_ROOT / "tests"), pattern="test_*.py")
        tests = unittest.TextTestRunner(stream=output, verbosity=1).run(suite)
    _require(tests.wasSuccessful(), "回归测试失败：\n" + output.getvalue())
    _require(all(_sha(path) == before[str(path)] for path in protected), "原始数据、统一配置或依赖锁发生改变")
    return {"status": "passed", "chapter": "A 第9章设备模型与真实事件回放",
            "checked_at_utc": datetime.now(timezone.utc).isoformat(), "fixture": fixture, "real": real,
            "unit_tests": {"run": tests.testsRun, "errors": len(tests.errors), "failures": len(tests.failures)},
            "raw_config_and_lock_unchanged": True, "protected_sha256": before,
            "g1_status": "pending_B_C_integration", "interface_status": "A_proposal_pending_team_review",
            "B_C_modules_implemented_in_this_step": False}


def main() -> None:
    parser = argparse.ArgumentParser(description="A模型验收：人工手算与真实事件功率探针")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    output = None
    try:
        config = load_config(args.config)
        output = config["paths"]["runs_dir"] / "chapter9"
        _write(output / "model_check.json", json_text({"status": "in_progress"}))
        report = check(config)
        _write(output / "model_check.json", json_text(report))
        text = ("# A设备模型和真实事件回放验收\n\n"
                f"- 状态：passed；测试{report['unit_tests']['run']}项全部通过。\n"
                "- 人工三车：2、4、1kWh，总计7kWh，峰值6kW，手算完成时刻一致。\n"
                f"- 真实事件：{report['real']['event_count']}条；封存{report['real']['session_count']}个会话。\n"
                "- 真实回放使用测试功率发生器，只核验物理执行、事件时序与能量守恒。\n"
                "- 两次独立回放的命令、积分轨迹与会话结果一致。\n"
                "- 原始JSON、base/data配置与依赖锁均未改变。\n"
                "- G1仍等待B/C接入；本次没有实现正式算法、网关或云端服务。\n\n"
                "运行与交接见docs/chapter9_A_guide.md及chapter9_interface_handoff.md。\n")
        _write(output / "model_check.md", text)
        package = _package_handoff(output)
        report["handoff_package"] = {"filename": package.name, "sha256": _sha(package)}
        _write(output / "model_check.json", json_text(report))
        print(json.dumps({"status": "passed", "tests": report["unit_tests"]["run"],
                          "fixture_total_kwh": report["fixture"]["total_delivered_energy_kwh"],
                          "real_sessions": report["real"]["session_count"], "g1_status": report["g1_status"],
                          "report": str(output / "model_check.md")}, ensure_ascii=True))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError) as exc:
        if output is not None:
            _write(output / "model_check.json", json_text({"status": "failed", "error": str(exc)}))
            _write(output / "model_check.md", "# A模型验收失败\n\n" + str(exc) + "\n")
        parser.exit(1, f"A模型验收失败：{exc}\n")


if __name__ == "__main__":
    main()
