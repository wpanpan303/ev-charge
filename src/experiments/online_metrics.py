"""Compute B metrics from already observed executions and final departure settlements."""
from src.common.schemas import utc_time
from src.experiments.metrics import calculate_run_metrics


def formal_runtime_metrics(records, *, energy_tolerance_kwh=0.1):
    reports = sorted(records.get("execution", []), key=lambda row: row["execution_seq"])
    if not reports:
        return {"status": "waiting_for_execution"}
    by_time = {}
    for report in reports:
        by_time[utc_time(report["sim_time_utc"])] = report
    points = sorted(by_time.items())
    intervals = [{"duration_hours": (right[0] - left[0]).total_seconds() / 3600,
                  "total_power_kw": left[1]["site_power_kw"], "capacity_kw": left[1]["capacity_kw"]}
                 for left, right in zip(points, points[1:])]
    last = reports[-1]
    intervals.append({"duration_hours": 0, "total_power_kw": last["site_power_kw"],
                      "capacity_kw": last["capacity_kw"]})
    closed = [packet["session"] for packet in records.get("session", [])
              if utc_time(packet["session"]["actual_disconnect_observed_utc"]) <= utc_time(last["sim_time_utc"])]
    sessions = [{"session_id": row["session_id"], "target_kwh": row["target_energy_kwh"] or 0,
                 "delivered_kwh": row["delivered_energy_kwh"]} for row in closed]
    solver_records = [{"solve_time_ms": row.get("wall_time_ms"),
                       "status": "solver_failed" if row.get("used_fallback") else "",
                       "fallback": row.get("used_fallback", False)}
                      for row in records.get("solver", [])]
    local_acks = [row for row in records.get("ack", [])
                  if row.get("accepted") is True and row.get("reason", "").startswith("LOCAL_ACCEPTED")]
    lp_fallback_count = sum(bool(row.get("fallback")) for row in solver_records)
    solver_records.extend({"solve_time_ms": None, "status": "", "fallback": True} for _ in local_acks)
    metrics = calculate_run_metrics(sessions, intervals, solver_records,
                                    energy_tolerance_kwh=energy_tolerance_kwh)
    return dict(metrics, status="available", measurement_scope="departed_sessions_only",
                lp_solver_fallback_count=lp_fallback_count, local_takeover_plan_count=len(local_acks),
                timing_basis="measured_strategy_call_wall_time_not_pure_solver_time",
                source="B.calculate_run_metrics_on_A_execution_and_departure_settlement")
