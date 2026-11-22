"""B：容量约束下的服务优先滚动 LP（第11章定义）。

两阶段：

1. **LP1** 最小化总缺电 ``Σ u_i``，得到 ``U*``；
2. **LP2** 追加 ``Σ u_i ≤ U* + ε``，再最小化 ``Σ_i Σ_k k·h_k·p_{i,k}``，
   把可交付电量尽量移到更早的时段。

## 时间网格（第11章原文要求）

> 在5分钟网格中加入所有当前有效申报截止时刻，规划直到最晚截止，保证每辆车的
> 需求约束覆盖完整可用时间。基础版未来容量按当前值维持。车辆截止之后的计划功率为0。

所以本实现的网格**不是**固定 12 个 5 分钟格子，而是：

- 从当前仿真时刻起，每 ``control_period_seconds``（默认 300 秒）一个边界；
- **并上每辆车的申报截止时刻**，使"末段可以不足 5 分钟"；
- 规划到最晚截止；
- 每辆车只允许在 ``边界_k < 本人截止`` 的段里取功率，截止之后恒为 0。

``max_horizon_steps`` 是工程护栏（默认 24 小时＝288 段），只防止异常离站时间
（例如申报到一周以后）把 LP 规模炸掉；本项目真实数据最大约 9.2 小时（111 段），
不会触发。触发时会截断到护栏处，并在返回值的 ``horizon_truncated`` 里体现。

## 时间单位

``h_k`` 单位小时，``p`` 单位 kW，``h_k * p`` 即 kWh。这样"末段不足 5 分钟"
自然按真实比例折算，不需要给最后一段做特殊处理。

求解失败（无解、非最优、非法输入、求解器异常）时降级为受限 EDF，并通过
``on_fallback(reason)`` 把原因交给调用方，避免"静默降级"。
"""
from __future__ import annotations

import math
from typing import Any, Callable, Mapping

import cvxpy as cp
import numpy as np

from src.algorithms.edf import schedule_edf
from src.data.normalize import parse_time


INELIGIBLE_STATUSES = frozenset({"WAITING", "TARGET_MET", "DISCONNECTED"})

OPTIMAL_STATUSES = {
    cp.OPTIMAL,
    cp.OPTIMAL_INACCURATE,
}

# 与 config/base.yaml 的 control_period_seconds 一致；快照里没给时用作默认值。
DEFAULT_PERIOD_SECONDS = 300
DEFAULT_HORIZON_STEPS = 12
DEFAULT_MAX_HORIZON_STEPS = 288          # 24 小时，仅作护栏
UNMET_TOLERANCE_KWH = 1e-6


def _nonnegative(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}必须是有限数值，不能是布尔值")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{name}必须是有限非负数")
    return number


def _active(vehicle: Mapping[str, Any]) -> bool:
    """有资格参加本轮 LP 的车辆：状态允许、还有剩余需求、上限为正。"""
    if str(vehicle.get("status", "CHARGING")).upper() in INELIGIBLE_STATUSES:
        return False
    try:
        remaining = _nonnegative(vehicle.get("remaining_kwh", 0.0), "remaining_kwh")
        max_power = _nonnegative(vehicle.get("max_power_kw", 0.0), "max_power_kw")
    except ValueError:
        return False
    return remaining > 0.0 and max_power > 0.0


def deadline_seconds(vehicle: Mapping[str, Any], *,
                     sim_time_utc: str | None,
                     period_seconds: int,
                     default_horizon_steps: int) -> float:
    """车辆距离本轮规划截止的秒数。

    优先用快照里的**当前申报离站**；申报已过但车还连着时，按第12章把本轮截止
    移到下一控制点；没有申报离站时用固定规划长度（``steps_left`` 或默认值）。
    """
    departure = vehicle.get("departure_time")
    if sim_time_utc and departure:
        try:
            delta = (parse_time(departure) - parse_time(sim_time_utc)).total_seconds()
            return max(delta, float(period_seconds))
        except ValueError:
            pass  # 时间不合法时退回 steps_left，不静默当成无限长

    steps = vehicle.get("steps_left")
    if isinstance(steps, int) and not isinstance(steps, bool) and steps > 0:
        return float(steps * period_seconds)
    return float(max(1, default_horizon_steps) * period_seconds)


def build_grid(deadlines: list[float], *, period_seconds: int,
               max_horizon_steps: int | None = DEFAULT_MAX_HORIZON_STEPS
               ) -> tuple[np.ndarray, np.ndarray, bool]:
    """构造第11章的时间网格，返回 (边界秒数, 每段小时数, 是否被护栏截断)。"""
    horizon = max(deadlines)
    truncated = False
    if max_horizon_steps:
        cap = max(1, int(max_horizon_steps)) * period_seconds
        if horizon > cap:
            horizon, truncated = cap, True

    marks = set()
    step = float(period_seconds)
    tick = step
    while tick < horizon - 1e-9:
        marks.add(round(tick, 6))
        tick += step
    marks.add(round(horizon, 6))

    for deadline in deadlines:
        # 申报截止时刻本身作为边界 → 覆盖完整可用时间，末段可不足一个控制周期
        marks.add(round(min(deadline, horizon), 6))

    boundaries = np.array([0.0] + sorted(marks), dtype=float)
    durations = np.diff(boundaries) / 3600.0
    return boundaries, durations, truncated


def schedule_rolling_lp(
    snapshot: Mapping[str, Any],
    horizon_steps: int = DEFAULT_HORIZON_STEPS,
    max_horizon_steps: int | None = DEFAULT_MAX_HORIZON_STEPS,
    on_fallback: Callable[[str], None] | None = None,
) -> dict[str, float]:
    """两阶段滚动LP。只返回**第一段**功率（第12章"仅返回第一段"）。"""
    vehicles = snapshot.get("vehicles") or []

    if not vehicles:
        return {}

    zero_plan = {vehicle["id"]: 0.0 for vehicle in vehicles}

    def _fallback(reason: str) -> dict[str, float]:
        if on_fallback is not None:
            on_fallback(reason)
        return schedule_edf(snapshot)

    try:
        capacity_kw = _nonnegative(snapshot.get("capacity_kw", 0.0), "capacity_kw")
        if capacity_kw == 0.0:
            # 容量为 0 时允许缺电变量吸收全部需求，输出全 0 而不是崩溃（第12章）。
            return zero_plan

        period_seconds = snapshot.get("control_period_seconds", DEFAULT_PERIOD_SECONDS)
        if type(period_seconds) is not int or period_seconds <= 0:
            period_seconds = DEFAULT_PERIOD_SECONDS
        sim_time_utc = snapshot.get("sim_time_utc")

        active = [vehicle for vehicle in vehicles if _active(vehicle)]
        if not active:
            return zero_plan

        deadlines = [
            deadline_seconds(vehicle, sim_time_utc=sim_time_utc,
                             period_seconds=period_seconds,
                             default_horizon_steps=horizon_steps)
            for vehicle in active
        ]
        boundaries, durations, _truncated = build_grid(
            deadlines, period_seconds=period_seconds,
            max_horizon_steps=max_horizon_steps)
        segments = len(durations)

        remaining = np.array(
            [_nonnegative(vehicle.get("remaining_kwh", 0.0), "remaining_kwh")
             for vehicle in active], dtype=float)
        max_powers = np.array(
            [_nonnegative(vehicle.get("max_power_kw", 0.0), "max_power_kw")
             for vehicle in active], dtype=float)

        # 每辆车在"边界严格早于本人截止"的段里才允许取功率。
        allowed = np.array(
            [[boundary < deadline - 1e-9 for boundary in boundaries[:-1]]
             for deadline in deadlines], dtype=bool)

        power = cp.Variable((len(active), segments), nonneg=True)
        unmet = cp.Variable(len(active), nonneg=True)
        delivered = power @ durations

        constraints = [
            power <= max_powers[:, None],
            cp.sum(power, axis=0) <= capacity_kw,   # 未来容量按当前值维持
            delivered <= remaining,
            unmet >= remaining - delivered,
        ]
        if not allowed.all():
            constraints.append(power[~allowed] == 0)

        first_problem = cp.Problem(cp.Minimize(cp.sum(unmet)), constraints)
        first_problem.solve(solver=cp.CLARABEL)
        if first_problem.status not in OPTIMAL_STATUSES:
            return _fallback("lp1_status")
        minimum_unmet = float(first_problem.value)
        if not math.isfinite(minimum_unmet):
            return _fallback("lp1_nonfinite")

        constraints.append(
            cp.sum(unmet) <= minimum_unmet + UNMET_TOLERANCE_KWH)

        # 第二阶段：最小化 Σ_i Σ_k k·h_k·p_i,k（手册原文的写法），把电量往早段推。
        laterness = np.arange(segments, dtype=float) * durations
        second_problem = cp.Problem(
            cp.Minimize(cp.sum(cp.multiply(power, laterness[None, :]))),
            constraints)
        second_problem.solve(solver=cp.CLARABEL)
        if second_problem.status not in OPTIMAL_STATUSES:
            return _fallback("lp2_status")
        if power.value is None:
            return _fallback("lp2_no_value")

        plan = dict(zero_plan)
        for index, vehicle in enumerate(active):
            allocated = max(0.0, float(power.value[index, 0]))  # 只执行第一段
            plan[vehicle["id"]] = round(allocated, 6)
        return plan

    except (cp.error.SolverError, ValueError, TypeError, OverflowError):
        return _fallback("exception")


def schedule(snapshot, **options):
    """C 云端调用约定：``src.algorithms.rolling_lp.schedule(PublicSnapshot)``。

    额外关键字（例如 ``on_fallback``）原样透传给 ``schedule_rolling_lp``。
    """
    from src.algorithms.adapter import as_strategy_view

    return schedule_rolling_lp(as_strategy_view(snapshot), **options)
