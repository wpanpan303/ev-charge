"""Independent three-car runs and adapters for approved real-data studies."""
import argparse
from datetime import UTC, datetime, timedelta
from importlib import import_module
import json
import math
from pathlib import Path
from uuid import uuid4

from src.cloud.scheduling import build_plan, scheduler
from src.common.config import config_summary, load_config
from src.common.schemas import utc_time
from src.edge.c_fixture import fixture_engine
from src.data.synthetic import add_arguments, scenario_from_args, write_scenario
from src.experiments.records import make_bundle, save_bundle

SCENARIOS = {
    "capacity_drop": {"at_seconds": 900, "capacity_kw": 2.0},
    "cloud_cut_edf": {"at_seconds": 900, "duration_seconds": 600, "fallback": "fixture_edf"},
    "cloud_cut_stop": {"at_seconds": 900, "duration_seconds": 600, "fallback": "stop"},
    "demand_update": {"at_seconds": 900, "session_id": "fixture_A", "target_kwh": 3.0},
}


def replay_fixture(config, run_id):
    strategy = config["strategy"]
    reference = strategy == "fixture_asap"
    scenario = config.get("scenario_parameters") or {}
    model, end = fixture_engine(config, run_id, capacity=config["capacity_kw"], enforce=not reference, scenario=scenario)
    start = utc_time(model.start().sim_time_utc)
    schedule = scheduler(strategy)
    fallback = scheduler("fixture_edf")
    snapshots, events, acks = [], [], []
    last_mode = "CLOUD"
    while utc_time(model.sim_time_utc) < end:
        snap = model.snapshot()
        now = utc_time(snap.sim_time_utc)
        elapsed = (now - start).total_seconds()
        at = scenario.get("at_seconds", 0)
        duration = scenario.get("duration_seconds", 0)
        offline = at <= elapsed < at + duration
        mode = "FALLBACK" if offline else "CLOUD"
        if mode != last_mode:
            events.append({"run_id": run_id, "sim_time_utc": snap.sim_time_utc,
                           "event_type": "mode", "mode": mode})
        last_mode = mode
        active = schedule
        if offline:
            active = fallback if scenario["fallback"] == "fixture_edf" else None
        snapshots.append(snap.to_dict())
        if active is not None:
            plan = build_plan(snap, active, command_id=f"{run_id}:{snap.snapshot_seq}")
            report = model.apply_validated_plan(plan)
            acks.append({"run_id": run_id, "command_id": plan.command_id, "snapshot_seq": snap.snapshot_seq,
                         "sim_time_utc": snap.sim_time_utc, "accepted": True, "reason": mode,
                         "actual_power_kw": {v["session_id"]: v["actual_power_kw"] for v in report["vehicles"]}})
        boundary = min(end, utc_time(model.next_decision_time()))
        if duration:
            for offset in (at, at + duration):
                change = start + timedelta(seconds=offset)
                if now < change < boundary:
                    boundary = change
        model.advance_to(boundary)
    snapshots.append(model.snapshot().to_dict())
    finished = model.completed_sessions()
    target = math.fsum(row["target_energy_kwh"] or 0 for row in finished)
    served = math.fsum(min(row["target_energy_kwh"] or 0, row["delivered_energy_kwh"]) for row in finished)
    reports = model.telemetry_log()
    metrics = {"fixture_only": True, "served_kwh": served, "target_kwh": target,
               "shortfall_kwh": max(0, target - served), "service_ratio": served / target if target else None,
               "peak_kw": max(row["site_power_kw"] for row in reports)}
    records = {"snapshot": snapshots, "execution": reports, "command": model.command_log(),
               "ack": acks, "event": events, "trace": model.trace()}
    cohort = {"kind": "fixture", "session_ids": sorted(row["session_id"] for row in finished)}
    return {"records": records, "metrics": metrics, "cohort": cohort}


def run_matrix(config, *, fixture, strategies=None, ratios=(1.0, 0.8, 0.6),
               with_scenarios=False, adapter=None, reference_peak=None, synthetic=None):
    if not ratios or any(not math.isfinite(ratio) or ratio < 0 for ratio in ratios):
        raise ValueError("Supply finite nonnegative capacity ratios")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    batch_id = f"batch_{stamp}_{uuid4().hex[:8]}"
    reference_result = reference_config = None
    source = None
    if synthetic is not None and (fixture or adapter is not None or reference_peak is not None or with_scenarios):
        raise ValueError("模拟场景使用自己的事件、正式策略和独立 ASAP 参考")
    if fixture:
        mode, reference = "fixture", "fixture_asap"
        policies = strategies or ("fixture_share", "fixture_edf")
        if not set(policies) <= {"fixture_share", "fixture_edf"}:
            raise ValueError("Fixture mode uses fixture_share and fixture_edf")
        probe = replay_fixture(dict(config, strategy=reference, capacity_kw=0), "fixture_reference_probe")
        peak = probe["metrics"]["peak_kw"]
        adapter = replay_fixture
    else:
        mode, reference = ("synthetic" if synthetic is not None else "real"), "asap"
        policies = strategies or ("equal_share", "edf", "rolling_lp")
        if not set(policies) <= {"equal_share", "edf", "rolling_lp"}:
            raise ValueError("Real batch uses equal_share, edf and rolling_lp; ASAP is the separate reference")
        if adapter is None:
            from src.experiments.real_adapter import RealReplayAdapter
            synthetic_input = None
            if synthetic is not None:
                synthetic_input = config["paths"]["runs_dir"] / "synthetic_inputs" / batch_id
                source = write_scenario(synthetic, synthetic_input)
                config = dict(config, seed=synthetic.seed, site_id="synthetic_park")
            adapter = RealReplayAdapter(config, synthetic_input=synthetic_input)
            reference_config = dict(config, strategy=reference, enforce_site_cap=False,
                                    capacity_ratio=None, scenario=None, scenario_parameters=None)
            reference_result = adapter(reference_config, f"{batch_id}_01")
            reference_peak = reference_result["metrics"]["peak_power_kw"]
        if not callable(adapter) or reference_peak is None or not math.isfinite(reference_peak) or reference_peak <= 0:
            raise ValueError("Real mode needs an approved replay adapter and development ASAP peak")
        if with_scenarios:
            raise ValueError("Fixture fault scenarios use artificial events; define real scenarios in the approved adapter")
        peak = reference_peak
    scenarios = SCENARIOS if with_scenarios else {}
    jobs = [(reference, None, None)]
    jobs.extend((name, ratio, None) for name in dict.fromkeys(policies) for ratio in dict.fromkeys(ratios))
    jobs.extend((name, ratios[0], scenario) for name in dict.fromkeys(policies) for scenario in scenarios)
    summary = []
    for index, (name, ratio, scenario) in enumerate(jobs, start=1):
        run_id = f"{batch_id}_{index:02}"
        capacity = peak if ratio is None else peak * ratio
        run_config = dict(config, strategy=name, capacity_kw=capacity, capacity_ratio=ratio,
                          enforce_site_cap=ratio is not None, scenario=scenario,
                          scenario_parameters=scenarios.get(scenario))
        if index == 1 and reference_result is not None:
            run_config, result = reference_config, reference_result
            capacity = run_config["capacity_kw"]
        else:
            result = adapter(run_config, run_id)
        if not fixture and (not result.get("cohort") or not result.get("provenance") or not result.get("metrics")):
            raise ValueError("Real adapter must supply frozen cohort, provenance and metrics")
        if fixture:
            model_parameters = json.loads(
                (config["project_root"] / "data/fixtures/three_cars_case.json").read_text(encoding="utf-8-sig")
            )["model"]
            run_config.update({key: value for key, value in model_parameters.items() if key != "capacity_kw"})
        bundle = make_bundle(run_config, run_id, mode, **result)
        save_bundle(config["paths"]["runs_dir"], run_id, bundle)
        summary.append({"run_id": run_id, "strategy": name, "capacity_ratio": ratio, "capacity_kw": capacity,
                        "scenario": scenario, "metrics": result["metrics"]})
    path = config["paths"]["runs_dir"] / f"{batch_id}_summary.json"
    temporary = path.with_suffix(".tmp")
    figure_name = f"{batch_id}_satisfaction.svg"
    if not fixture:
        from src.experiments.figures import bar_chart_svg
        groups = [f"{ratio:g} × ASAP峰值" for ratio in dict.fromkeys(ratios)]
        values = {name: [next((row["metrics"]["satisfaction_percent"] for row in summary
                              if row["strategy"] == name and row["capacity_ratio"] == ratio), None)
                         for ratio in dict.fromkeys(ratios)] for name in dict.fromkeys(policies)}
        label = source["profile_label"] + "（模拟数据）" if source else "真实历史样本"
        (path.parent / figure_name).write_text(bar_chart_svg(
            groups, values, title=f"{label}：有序充电策略电量满足率",
            subtitle="同一队列、同一A设备模型与B网关；ASAP仅作独立无约束参考"), encoding="utf-8")
    temporary.write_text(json.dumps({"data_mode": mode, "batch_id": batch_id,
                                     "reference_peak_kw": peak, "runs": summary, "source": source,
                                     "comparison_figure": figure_name if not fixture else None},
                                    ensure_ascii=False, indent=2, allow_nan=False),
                         encoding="utf-8")
    temporary.replace(path)
    return path


def main():
    parser = argparse.ArgumentParser(description="开发验收批量或正式适配器实验")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--check-config", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fixture", action="store_true")
    add_arguments(parser, modes)
    parser.add_argument("--strategies", nargs="+")
    parser.add_argument("--capacities", type=float, nargs="+", default=(1.0, 0.8, 0.6))
    parser.add_argument("--mode", choices=["batch"], default="batch")
    parser.add_argument("--with-scenarios", action="store_true")
    parser.add_argument("--adapter", help="正式重放适配器 module:function")
    parser.add_argument("--reference-peak-kw", type=float)
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if args.check_config:
            print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
            return
        synthetic = scenario_from_args(args, config["seed"])
        adapter = None
        if args.adapter:
            module, _, function = args.adapter.partition(":")
            adapter = getattr(import_module(module), function)
        path = run_matrix(config, fixture=args.fixture, strategies=args.strategies, ratios=args.capacities,
                          with_scenarios=args.with_scenarios, adapter=adapter, reference_peak=args.reference_peak_kw,
                          synthetic=synthetic)
        print(path)
    except (ImportError, AttributeError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
