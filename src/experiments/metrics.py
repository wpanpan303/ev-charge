import math
import time

import numpy as np

from src.algorithms.edf import schedule_edf
from src.algorithms.equal_share import (
    schedule_equal_share,
)
from src.algorithms.rolling_lp import (
    schedule_rolling_lp,
)
from src.algorithms.unconstrained import (
    schedule_unconstrained,
)


OPTIMAL_SOLVER_STATUSES = {
    "optimal",
    "optimal_inaccurate",
}


def _nonnegative_float(value, field_name):
    """
    将输入转换为有限的非负浮点数。
    """
    number = float(value)

    if not math.isfinite(number):
        raise ValueError(
            f"{field_name} must be finite"
        )

    if number < 0.0:
        raise ValueError(
            f"{field_name} must be nonnegative"
        )

    return number


def _rounded(value):
    return round(float(value), 6)


def calculate_run_metrics(
    sessions,
    telemetry,
    solver_records,
    reference_peak_kw=None,
    energy_tolerance_kwh=1e-5,
    cohort_session_ids=None,
):
    """
    根据一次run的实际执行记录计算正式指标。

    sessions中的每条记录至少包含：
    - session_id
    - target_kwh
    - delivered_kwh

    telemetry中的每条记录至少包含：
    - duration_hours
    - total_power_kw
    - capacity_kw

    solver_records中的每条记录可包含：
    - solve_time_ms
    - status
    - fallback
    """
    sessions = sessions or []
    telemetry = telemetry or []
    solver_records = solver_records or []

    # 第18章：主指标只统计冻结队列，一车一次。cohort_session_ids 为 None 表示
    # 不过滤（人工三车或单日窗口时队列就是全部会话）；给出清单时，队列外的
    # 会话（跨日背景负载、竞争对手车辆）只进 runs 记录，不进满足率分母。
    cohort = (None if cohort_session_ids is None
              else {str(value) for value in cohort_session_ids})
    cohort_excluded = 0

    eligible_sessions = []

    for session in sessions:
        if cohort is not None and str(session.get("session_id")) not in cohort:
            cohort_excluded += 1
            continue
        target_kwh = _nonnegative_float(
            session.get("target_kwh", 0.0),
            "target_kwh",
        )
        delivered_kwh = _nonnegative_float(
            session.get("delivered_kwh", 0.0),
            "delivered_kwh",
        )

        # 目标为0的会话不进入主指标分母。
        if target_kwh <= 0.0:
            continue

        eligible_sessions.append(
            {
                "target_kwh": target_kwh,
                "delivered_kwh": delivered_kwh,
            }
        )

    total_target_kwh = 0.0
    total_delivered_kwh = 0.0
    served_kwh = 0.0
    total_unmet_kwh = 0.0
    overdelivered_kwh = 0.0
    completed_count = 0
    unmet_values = []

    for session in eligible_sessions:
        target_kwh = session["target_kwh"]
        delivered_kwh = session["delivered_kwh"]

        session_served = min(
            target_kwh,
            delivered_kwh,
        )
        session_unmet = max(
            target_kwh - delivered_kwh,
            0.0,
        )

        # 纯数值容差：两阶段LP的第二阶段允许 Σu 在 U*+ε 内浮动，会在个别车辆上
        # 留下微kWh级残差（实测约 2.5e-7 kWh，折合不到 1 焦耳）。这不是真实缺电，
        # 不能因此把"实际已经跑完"的会话算成未完成。
        # 默认 1e-5 kWh＝10 微kWh，比任何业务缺电小 4 个数量级；
        # 若要按第18章的 energy_tolerance_kwh(0.1) 判定，由调用方显式传入。
        if session_unmet <= energy_tolerance_kwh:
            # 判为完成就按"已满足目标"计服务量，否则会出现
            # "缺电0.0kWh 但满足率99.999988%"这种自相矛盾的口径。
            session_unmet = 0.0
            session_served = target_kwh
        session_overdelivery = max(
            delivered_kwh - target_kwh,
            0.0,
        )

        total_target_kwh += target_kwh
        total_delivered_kwh += delivered_kwh
        served_kwh += session_served
        total_unmet_kwh += session_unmet
        overdelivered_kwh += session_overdelivery
        unmet_values.append(session_unmet)

        if session_unmet == 0.0:
            completed_count += 1

    eligible_count = len(eligible_sessions)

    if total_target_kwh > 0.0:
        satisfaction_percent = (
            served_kwh
            / total_target_kwh
            * 100.0
        )
    else:
        satisfaction_percent = 0.0

    if eligible_count > 0:
        completion_percent = (
            completed_count
            / eligible_count
            * 100.0
        )
        p90_unmet_kwh = float(
            np.percentile(
                unmet_values,
                90,
            )
        )
    else:
        completion_percent = 0.0
        p90_unmet_kwh = 0.0

    peak_power_kw = 0.0
    limit_exceedance_hours = 0.0
    excess_energy_kwh = 0.0

    for interval in telemetry:
        duration_hours = _nonnegative_float(
            interval.get(
                "duration_hours",
                0.0,
            ),
            "duration_hours",
        )
        total_power_kw = _nonnegative_float(
            interval.get(
                "total_power_kw",
                0.0,
            ),
            "total_power_kw",
        )
        capacity_kw = _nonnegative_float(
            interval.get(
                "capacity_kw",
                0.0,
            ),
            "capacity_kw",
        )

        peak_power_kw = max(
            peak_power_kw,
            total_power_kw,
        )

        excess_power_kw = max(
            total_power_kw - capacity_kw,
            0.0,
        )

        if excess_power_kw > 1e-9:
            limit_exceedance_hours += (
                duration_hours
            )
            excess_energy_kwh += (
                excess_power_kw
                * duration_hours
            )

    solver_times_ms = []
    solver_failure_count = 0
    fallback_count = 0

    for record in solver_records:
        solve_time = record.get(
            "solve_time_ms"
        )

        if solve_time is not None:
            solver_times_ms.append(
                _nonnegative_float(
                    solve_time,
                    "solve_time_ms",
                )
            )

        status = str(
            record.get("status", "")
        ).lower()

        if (
            status
            and status
            not in OPTIMAL_SOLVER_STATUSES
        ):
            solver_failure_count += 1

        if bool(record.get("fallback", False)):
            fallback_count += 1

    if solver_times_ms:
        solver_time_p50_ms = float(
            np.percentile(
                solver_times_ms,
                50,
            )
        )
        solver_time_p95_ms = float(
            np.percentile(
                solver_times_ms,
                95,
            )
        )
    else:
        solver_time_p50_ms = 0.0
        solver_time_p95_ms = 0.0

    # 第18章"削峰比例"：相对同队列的ASAP参考峰值计算，且必须与服务结果
    # 并列报告——不能只说"削了多少峰"，却不说"少充了多少电"。
    # 没有参考峰值时该字段为None，绝不把缺失值伪装成0%。
    if reference_peak_kw is not None:
        reference_peak_kw = _rounded(
            _nonnegative_float(reference_peak_kw, "reference_peak_kw"))
        if reference_peak_kw > 0.0:
            peak_reduction_percent = _rounded(
                (reference_peak_kw - peak_power_kw) / reference_peak_kw * 100.0)
        else:
            peak_reduction_percent = None
    else:
        peak_reduction_percent = None

    return {
        "eligible_session_count": eligible_count,
        "excluded_session_count": (
            len(sessions) - eligible_count
        ),
        "total_target_kwh": _rounded(
            total_target_kwh
        ),
        "total_delivered_kwh": _rounded(
            total_delivered_kwh
        ),
        "served_kwh": _rounded(served_kwh),
        "total_unmet_kwh": _rounded(
            total_unmet_kwh
        ),
        "p90_unmet_kwh": _rounded(
            p90_unmet_kwh
        ),
        "satisfaction_percent": _rounded(
            satisfaction_percent
        ),
        "completion_percent": _rounded(
            completion_percent
        ),
        "overdelivered_kwh": _rounded(
            overdelivered_kwh
        ),
        "peak_power_kw": _rounded(
            peak_power_kw
        ),
        "limit_exceedance_hours": _rounded(
            limit_exceedance_hours
        ),
        "excess_energy_kwh": _rounded(
            excess_energy_kwh
        ),
        "solver_time_p50_ms": _rounded(
            solver_time_p50_ms
        ),
        "solver_time_p95_ms": _rounded(
            solver_time_p95_ms
        ),
        "solver_failure_count": (
            solver_failure_count
        ),
        "fallback_count": fallback_count,
        "reference_peak_kw": reference_peak_kw,
        "peak_reduction_percent": peak_reduction_percent,
        "cohort_filtered_out_count": cohort_excluded,
    }


def evaluate_algorithms(
    snapshot,
    horizon_hours=1.0,
):
    """
    人工快照的快速算法冒烟比较。

    正式实验指标应使用calculate_run_metrics，
    读取实际执行后的run记录。
    """
    results = {}

    strategies = {
        "即插即充(无约束)": (
            schedule_unconstrained
        ),
        "均分策略": schedule_equal_share,
        "EDF策略": schedule_edf,
        "两阶段LP策略": schedule_rolling_lp,
    }

    for strategy_name, strategy in strategies.items():
        start_time = time.perf_counter()
        plan = strategy(snapshot)
        elapsed_ms = (
            time.perf_counter() - start_time
        ) * 1000.0

        results[strategy_name] = {
            "plan": plan,
            "time_ms": round(
                elapsed_ms,
                2,
            ),
        }

    total_demand = sum(
        vehicle["remaining_kwh"]
        for vehicle in snapshot["vehicles"]
    )

    for data in results.values():
        plan = data["plan"]

        if not plan:
            continue

        allocated_kwh = 0.0

        for vehicle in snapshot["vehicles"]:
            vehicle_id = vehicle["id"]
            demand = vehicle["remaining_kwh"]

            theoretical_charge = (
                plan.get(vehicle_id, 0.0)
                * horizon_hours
            )
            actual_charge = min(
                theoretical_charge,
                demand,
            )
            allocated_kwh += actual_charge

        unmet_kwh = max(
            total_demand - allocated_kwh,
            0.0,
        )

        satisfaction = (
            allocated_kwh
            / total_demand
            * 100.0
            if total_demand > 0.0
            else 0.0
        )

        data["allocated_kwh"] = round(
            allocated_kwh,
            2,
        )
        data["unmet_kwh"] = round(
            unmet_kwh,
            2,
        )
        data["satisfaction_%"] = round(
            satisfaction,
            2,
        )

    return results


if __name__ == "__main__":
    example_snapshot = {
        "capacity_kw": 10.0,
        "vehicles": [
            {
                "id": "A",
                "remaining_kwh": 4.0,
                "max_power_kw": 6.0,
                "departure_time": "09:30",
                "steps_left": 6,
            },
            {
                "id": "B",
                "remaining_kwh": 8.0,
                "max_power_kw": 6.0,
                "departure_time": "10:00",
                "steps_left": 12,
            },
            {
                "id": "C",
                "remaining_kwh": 6.0,
                "max_power_kw": 6.0,
                "departure_time": "10:00",
                "steps_left": 12,
            },
        ],
    }

    print("开始评估算法指标...\n")

    example_results = evaluate_algorithms(
        example_snapshot
    )

    for algorithm_name, data in (
        example_results.items()
    ):
        print(f"--- {algorithm_name} ---")
        print(f"分配功率 : {data['plan']}")
        print(
            "实际充入 : "
            f"{data['allocated_kwh']} kWh"
        )
        print(
            "缺电量   : "
            f"{data['unmet_kwh']} kWh"
        )
        print(
            "满足率   : "
            f"{data['satisfaction_%']}%"
        )
        print(
            "计算耗时 : "
            f"{data['time_ms']} ms\n"
        )