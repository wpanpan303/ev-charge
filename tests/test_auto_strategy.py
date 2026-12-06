"""自适应策略选择（auto）的测试：两种口径、阈值、信息边界与计划合法性。"""
import pytest

from src.algorithms import STRATEGIES, STRATEGY_NAMES, RESTRICTED_STRATEGIES, schedule
from src.algorithms.auto import (DEFAULT_SLACK, DEFAULT_TENSION_MODE, DEFAULT_TIGHT,
                                 demand_ceiling_kw, demand_pressure_kw, select_strategy,
                                 tension_ratio)


def view(capacity_kw, vehicles):
    return {"capacity_kw": capacity_kw, "control_period_seconds": 300, "vehicles": vehicles}


def car(index, max_power=7.0, remaining=10.0, status="QUEUED", steps_left=12):
    return {"id": f"v{index}", "status": status, "max_power_kw": max_power,
            "remaining_kwh": remaining, "steps_left": steps_left}


# ------------------------------------------------------------------ 注册与默认

def test_registered_as_restricted_strategy():
    assert "auto" in STRATEGY_NAMES
    assert "auto" in RESTRICTED_STRATEGIES
    assert callable(STRATEGIES["auto"])


def test_defaults_are_ceiling_with_06_and_09():
    assert DEFAULT_TENSION_MODE == "ceiling"
    assert DEFAULT_TIGHT == 0.6
    assert DEFAULT_SLACK == 0.9


# ------------------------------------------------------- 默认口径（功率上界）

def test_ceiling_loose_capacity_uses_edf():
    # 60 kW / (2 × 7) = 4.29 → 宽松
    assert select_strategy(view(60.0, [car(1), car(2)])) == "edf"


def test_ceiling_tight_capacity_uses_lp():
    # 6 kW / (4 × 7) = 0.21 → 紧张
    assert select_strategy(view(6.0, [car(i) for i in range(4)])) == "rolling_lp"


def test_ceiling_middle_band_uses_edf():
    # 60 / (10 × 7) = 0.857 → 中间区间，LP 只多 0.4pp，不值得
    assert select_strategy(view(60.0, [car(i) for i in range(10)])) == "edf"


def test_ceiling_skips_ineligible_vehicles():
    vehicles = [car(1, max_power=7.0), car(2, max_power=7.0, status="WAITING"),
                car(3, max_power=4.0, remaining=0.0), car(4, max_power=3.0)]
    assert demand_ceiling_kw(view(60.0, vehicles)) == pytest.approx(10.0)


def test_no_eligible_vehicle_is_infinitely_loose():
    vehicles = [car(1, status="WAITING"), car(2, status="TARGET_MET"),
                car(3, remaining=0.0)]
    assert tension_ratio(view(60.0, vehicles)) == float("inf")
    assert select_strategy(view(60.0, vehicles)) == "edf"


def test_reference_peak_overrides_instantaneous_demand():
    assert select_strategy(view(60.0, [car(1)]), reference_peak_kw=154.0) == "rolling_lp"
    assert select_strategy(view(200.0, [car(1)]), reference_peak_kw=154.0) == "edf"


# ------------------------------------------------------------ 可选口径（压力）

def test_pressure_uses_remaining_over_time_capped_by_max_power():
    # 2 kWh / 1 小时 = 2 kW；20 kWh / 1 小时 = 20 kW 但上限 7 → 封顶
    cars = [car(1, remaining=2.0, steps_left=12), car(2, remaining=20.0, steps_left=12)]
    assert demand_pressure_kw(view(60.0, cars)) == pytest.approx(9.0)


def test_pressure_mode_can_trigger_lp_with_calibrated_threshold():
    cars = [car(1, remaining=2.0, steps_left=12), car(2, remaining=20.0, steps_left=12)]
    # 压力 9 kW，容量 6 → ρ=0.67；pressure 口径建议阈值 2.2 → 触发 LP
    assert select_strategy(view(6.0, cars), mode="pressure", tight=2.2, slack=3.5) == "rolling_lp"
    # 同一快照用默认 ceiling 口径：容量 6 / (2×7)=0.43 → 也触发 LP
    assert select_strategy(view(6.0, cars)) == "rolling_lp"


def test_pressure_falls_back_to_ceiling_without_steps_left():
    cars = [car(1, remaining=10.0, steps_left=None)]
    assert demand_pressure_kw(view(60.0, cars)) == pytest.approx(0.0)
    # 没有离站时间 → 退回功率上界口径；单车 7 kW，60/7=8.57 → 宽松
    assert select_strategy(view(60.0, cars), mode="pressure") == "edf"


def test_tension_ratio_direction_is_inverse_in_capacity():
    cars = [car(i) for i in range(10)]
    low = tension_ratio(view(30.0, cars))
    high = tension_ratio(view(120.0, cars))
    assert low < high


# ----------------------------------------------------------------- 参数校验

def test_invalid_thresholds_rejected():
    snapshot = view(60.0, [car(1)])
    with pytest.raises(ValueError):
        select_strategy(snapshot, tight=0.0)
    with pytest.raises(ValueError):
        select_strategy(snapshot, tight=0.95, slack=0.9)


def test_custom_thresholds_change_outcome():
    snapshot = view(60.0, [car(i) for i in range(10)])      # ρ≈0.857
    assert select_strategy(snapshot, tight=0.95, slack=1.2) == "rolling_lp"
    assert select_strategy(snapshot, tight=0.5, slack=0.9) == "edf"


# --------------------------------------------------------------- 计划合法性

def test_schedule_returns_legal_plan_within_capacity():
    snapshot = view(60.0, [car(i, remaining=20.0, status="CHARGING") for i in range(10)])
    plan = schedule("auto", snapshot)

    assert set(plan) == {f"v{i}" for i in range(10)}
    assert all(value >= 0.0 for value in plan.values())
    assert sum(plan.values()) <= 60.0 + 1e-9


def test_schedule_switches_to_lp_when_tight():
    snapshot = view(6.0, [car(i, remaining=20.0, status="CHARGING") for i in range(4)])
    plan = schedule("auto", snapshot)

    assert sum(plan.values()) <= 6.0 + 1e-9
    assert sum(plan.values()) > 0.0
