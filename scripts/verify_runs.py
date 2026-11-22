"""校验一次或多次 run 的指标自洽性与第18章记录包完整性。

用法：

    .\\.venv\\Scripts\\python.exe scripts\\verify_runs.py
    .\\.venv\\Scripts\\python.exe scripts\\verify_runs.py --root runs\\b_real_e1

检查项（任一不符即以非零码退出，便于放进验收流水线）：

1. **满足率与缺电口径一致**：`缺电=0` 必须对应 `满足率=100`，反之亦然；
2. **容差策略可重算**：从 `sessions[]` 独立重算缺电与服务量，必须与
   `metrics.json` 里的值一致（含"短于 1e-5 kWh 的数值残差判为已完成"这条口径）；
3. **受限策略不超容量**：`peak_power_kw <= capacity_kw`（参考模式除外）；
4. **全部不变量通过**；
5. **第18章记录包齐全**：metrics/cohort/telemetry/software_versions/figures；
6. **降级可观测**：`solver_failure_count` 与 `fallback_count` 必须是整数。

只读，不修改任何产物。`runs/chapter9/` 下是 A 的验收摘要（另一套 schema），自动跳过。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]

REQUIRED_ARTIFACTS = (
    "run_config.json", "metrics.json", "cohort.json", "telemetry.csv",
    "software_versions.txt", "trace.jsonl", "commands.jsonl", "acks.jsonl",
    "sessions.jsonl", "execution_reports.jsonl", "decisions.jsonl",
    "edge_events.jsonl", "link_events.jsonl", "figures/site_power.svg",
    "summary.json",
)

# 与 src/experiments/metrics.py 的默认值保持一致
ENERGY_TOLERANCE_KWH = 1e-5
ROUND = 6


def load_summaries(root: Path) -> tuple[list[tuple[Path, dict]], list[Path]]:
    runs, skipped = [], []
    for path in sorted(root.rglob("summary.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        # A 的 chapter9 验收摘要没有 metrics/model 字段，属于另一套 schema
        if not isinstance(data, dict) or "metrics" not in data or "model" not in data:
            skipped.append(path)
            continue
        runs.append((path.parent, data))
    return runs, skipped


def recompute_from_sessions(sessions: list[dict], cohort_ids=None
                            ) -> tuple[float, float, float]:
    """独立重算 (总目标, 服务量, 缺电)，口径与 metrics.py 一致。

    ``cohort_ids`` 不为空时只统计冻结队列内的会话（第18章），
    窗口切片的 run 必须按这个口径重算，否则背景负载会把满足率拉低。
    """
    total_target = served = unmet = 0.0
    for session in sessions:
        if cohort_ids is not None and str(session.get("session_id")) not in cohort_ids:
            continue                      # 队列外的背景负载/竞争车辆不进主指标
        target = session.get("target_energy_kwh") or 0.0
        if target <= 0:
            continue                      # 目标为0的会话不进主指标分母
        delivered = session.get("delivered_energy_kwh") or 0.0
        shortfall = max(target - delivered, 0.0)
        if shortfall <= ENERGY_TOLERANCE_KWH:
            shortfall = 0.0               # 数值残差按已完成处理
            session_served = target
        else:
            session_served = min(target, delivered)
        total_target += target
        served += session_served
        unmet += shortfall
    return total_target, served, unmet


def check_run(run_dir: Path, summary: dict) -> list[str]:
    problems: list[str] = []
    metrics = summary["metrics"]
    model = summary["model"]
    scenario = summary.get("scenario") or {}
    restricted = scenario.get("site_cap_enforced", True)

    unmet = metrics["total_unmet_kwh"]
    satisfaction = metrics["satisfaction_percent"]
    target = metrics["total_target_kwh"]

    # 1) 口径一致
    if target > 0:
        if unmet == 0.0 and satisfaction < 100.0 - 1e-6:
            problems.append(f"口径不一致：缺电=0 但满足率={satisfaction}%")
        if unmet > 0.0 and satisfaction >= 100.0 - 1e-9:
            problems.append(f"口径不一致：缺电={unmet} 却报满足率100%")

    # 2) 从 sessions 独立重算，验证容差策略
    sessions = summary.get("sessions") or []
    cohort_ids = None
    cohort_path = run_dir / "cohort.json"
    if cohort_path.exists():
        payload = json.loads(cohort_path.read_text(encoding="utf-8"))
        ids = payload.get("eligible_session_ids")
        if (payload.get("cohort_source") not in (None, "all_sessions")
                and isinstance(ids, list)):
            cohort_ids = {str(value) for value in ids}
    if sessions:
        total_target, served, recomputed_unmet = recompute_from_sessions(
            sessions, cohort_ids)
        if abs(recomputed_unmet - unmet) > 2e-6:
            problems.append(
                f"缺电重算不一致：sessions 得 {recomputed_unmet:.6f}，"
                f"metrics 记 {unmet:.6f}")
        if total_target > 0:
            recomputed_satisfaction = round(served / total_target * 100.0, ROUND)
            if abs(recomputed_satisfaction - satisfaction) > 2e-6:
                problems.append(
                    f"满足率重算不一致：sessions 得 {recomputed_satisfaction}%，"
                    f"metrics 记 {satisfaction}%")

    # 3) 受限策略不超容量
    if restricted:
        capacity = model["capacity_kw"]
        if metrics["peak_power_kw"] > capacity + 1e-9:
            problems.append(f"峰值{metrics['peak_power_kw']}kW > 容量{capacity}kW")
        if metrics["limit_exceedance_hours"] != 0.0:
            problems.append(f"受限模式却有超限时长 {metrics['limit_exceedance_hours']}h")

    # 4) 不变量
    for item in summary.get("invariants") or []:
        if not item.get("passed"):
            problems.append(f"不变量未通过：{item['check']}（{item.get('detail')}）")

    # 5) 记录包
    for relative in REQUIRED_ARTIFACTS:
        if not (run_dir / relative).exists():
            problems.append(f"缺少第18章记录包文件：{relative}")

    # 6) 降级可观测
    for key in ("solver_failure_count", "fallback_count"):
        if not isinstance(metrics.get(key), int):
            problems.append(f"metrics 缺少整数字段 {key}")

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="校验run指标自洽性与记录包完整性")
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT / "runs")
    args = parser.parse_args()

    runs, skipped = load_summaries(args.root)
    if not runs:
        print(f"[致命] {args.root} 下没有任何 B 的 run summary.json")
        return 2

    header = (f"{'run_id':34s} {'策略':11s} {'容量':>5s} {'目标':>9s} {'交付':>10s} "
              f"{'满足率':>8s} {'完成率':>7s} {'缺电':>9s} {'峰值':>6s} {'削峰%':>7s}")
    print(header)
    print("-" * len(header))

    failures = 0
    for run_dir, summary in runs:
        metrics = summary["metrics"]
        reduction = metrics.get("peak_reduction_percent")
        print(f"{summary['run_id']:34s} {summary['strategy']:11s} "
              f"{summary['model']['capacity_kw']:5g} "
              f"{metrics['total_target_kwh']:9.2f} {metrics['total_delivered_kwh']:10.3f} "
              f"{metrics['satisfaction_percent']:8.3f} {metrics['completion_percent']:7.2f} "
              f"{metrics['total_unmet_kwh']:9.3f} {metrics['peak_power_kw']:6.1f} "
              f"{('%.2f' % reduction) if reduction is not None else '   —':>7s}")

        problems = check_run(run_dir, summary)
        for problem in problems:
            failures += 1
            print(f"    [不通过] {problem}")

    print("-" * len(header))
    if skipped:
        print(f"跳过 {len(skipped)} 个非B的摘要（A 的 chapter9 验收）："
              + ", ".join(str(path.relative_to(args.root)) for path in skipped))
    if failures:
        print(f"结果：{failures} 项不一致，需要修复")
        return 1
    print(f"结果：{len(runs)} 个 run 全部通过（口径一致、可重算、记录包齐全、不变量通过）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
