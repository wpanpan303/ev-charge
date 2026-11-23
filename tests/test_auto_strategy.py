"""自适应策略选择（auto）的测试：阈值、信息边界与合法性。"""
import pytest

from src.algorithms import STRATEGIES, STRATEGY_NAMES, RESTRICTED_STRATEGIES, schedule
from src.algorithms.auto import (DEFAULT_SLACK, DEFAULT_TIGHT, demand_ceiling_kw,
                                 select_strategy, tension_ratio)


def view(capacity_kw, vehicles):
    return {"capacity_kw": capacity_kw, "vehicles": vehicles}


def car(index, max_power=7.0, remaining=10.0, status="QUEUED"):
    return {"id": f"v{index}", "status": status, "max_power_kw": max_power,
            "remaining_kwh": remaining, "steps_left": 12}


def test_registered_as_restricted_strategy():
    assert "auto" in STRATEGY_NAMES
    assert "auto" in RESTRICTED_STRATEGIES
    assert callable(STRATEGIES["auto"])


def test_loose_capacity_uses_edf():
    # 60 kW / (2 辆 × 7) = 4.29 → 极宽松
    assert select_strategy(view(60.0, [car(1), car(2)])) == "edf"


def test_tight_capacity_uses_lp():
    # 6 kW / (4 辆 × 7) = 0.21 → 紧张
    assert select_strategy(view(6.0, [car(i) for i in range(4)])) == "rolling_lp"


def test_middle_band_uses_edf():
    # 60 kW / (10 辆 × 7) = 0.857 → 中间区间（LP 只多 0.4pp，不值得）
    assert select_strategy(view(60.0, [car(i) for i in range(10)])) == "edf"


def test_no_eligible_vehicle_is_infinitely_loose():
    vehicles = [car(1, status="WAITING"), car(2, status="TARGET_MET"),
                car(3, remaining=0.0)]
    assert demand_ceiling_kw(view(60.0, vehicles)) == 0.0
    assert tension_ratio(view(60.0, vehicles)) == float("inf")
    assert select_strategy(view(60.0, vehicles)) == "edf"


def test_reference_peak_overrides_instantaneous_demand():
    # 用参考峰值 154 kW：60/154 = 0.39 → 紧张 → LP
    assert select_strategy(view(60.0, [car(1)]), reference_peak_kw=154.0) == "rolling_lp"
    # 147 kW 档：147/154 = 0.95 → 宽松 → EDF
    assert select_strategy(view(147.0, [car(1)]), reference_peak_kw=154.0) == "edf"


def test_custom_thresholds():
    snapshot = view(60.0, [car(i) for i in range(10)])      # ρ≈0.857
    assert select_strategy(snapshot, tight=0.9, slack=0.95) == "rolling_lp"
    assert select_strategy(snapshot, tight=0.2) == "edf"


def test_invalid_thresholds_rejected():
    snapshot = view(60.0, [car(1)])
    with pytest.raises(ValueError):
        select_strategy(snapshot, tight=0.0)
    with pytest.raises(ValueError):
        select_strategy(snapshot, tight=0.95, slack=0.9)


def test_schedule_returns_legal_plan_and_respects_capacity():
    snapshot = view(60.0, [car(i, remaining=20.0, status="CHARGING") for i in range(10)])
    plan = schedule("auto", snapshot)

    assert isinstance(plan, dict)
    assert set(plan) == {f"v{i}" for i in range(10)}
    assert all(value >= 0.0 for value in plan.values())
    assert sum(plan.values()) <= 60.0 + 1e-9


def test_auto_switches_to_lp_when_tight_and_plan_still_legal():
    snapshot = view(6.0, [car(i, remaining=20.0, status="CHARGING") for i in range(4)])
    plan = schedule("auto", snapshot)

    assert sum(plan.values()) <= 6.0 + 1e-9
    assert sum(plan.values()) > 0.0


def test_demand_ceiling_skips_ineligible():
    vehicles = [car(1, max_power=7.0), car(2, max_power=7.0, status="WAITING"),
                car(3, max_power=4.0, remaining=0.0), car(4, max_power=3.0)]
    assert demand_ceiling_kw(view(60.0, vehicles)) == pytest.approx(10.0)


def test_defaults_are_the_documented_values():
    assert DEFAULT_TIGHT == 0.6
    assert DEFAULT_SLACK == 0.9
