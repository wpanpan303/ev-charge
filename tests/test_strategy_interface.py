"""B：统一策略接口（第8章）的契约测试。"""
import pytest

from src.algorithms import (STRATEGY_NAMES, requires_site_cap, schedule)
from src.algorithms.adapter import to_algorithm_view
from src.common.schemas import PublicSnapshot, PublicVehicle


def snapshot():
    return PublicSnapshot(
        run_id="iface-test", snapshot_seq=1, sim_time_utc="2019-05-01T09:00:00Z",
        capacity_kw=6.0, control_period_seconds=300,
        vehicles=(
            PublicVehicle("manual_A", "P1", "2019-05-01T09:00:00Z", 2.0, 0.0,
                          "2019-05-01T09:30:00Z", 6.0, "QUEUED"),
            PublicVehicle("manual_B", "P2", "2019-05-01T09:00:00Z", 4.0, 0.0,
                          "2019-05-01T11:00:00Z", 6.0, "QUEUED"),
        ),
    )


def test_all_documented_strategies_are_registered():
    assert set(STRATEGY_NAMES) == {"equal_share", "edf", "rolling_lp", "asap", "auto"}


def test_schedule_accepts_public_snapshot_and_view_identically():
    public = snapshot()
    view = to_algorithm_view(public)

    for name in STRATEGY_NAMES:
        from_snapshot = schedule(name, public)
        from_view = schedule(name, view)
        assert from_snapshot == from_view, name
        assert set(from_snapshot) == {"manual_A", "manual_B"}


def test_unknown_strategy_is_rejected():
    with pytest.raises(ValueError):
        schedule("no_such_strategy", snapshot())


def test_options_only_reach_strategies_that_accept_them():
    with pytest.raises(TypeError):
        schedule("edf", snapshot(), on_fallback=None)

    # rolling_lp 接受升级回调
    reasons = []
    plan = schedule("rolling_lp", snapshot(), on_fallback=reasons.append)
    assert isinstance(plan, dict)


def test_asap_is_the_only_unrestricted_strategy():
    assert requires_site_cap("asap") is False
    for name in ("equal_share", "edf", "rolling_lp"):
        assert requires_site_cap(name) is True
    with pytest.raises(ValueError):
        requires_site_cap("no_such_strategy")


def test_asap_gives_each_vehicle_its_max_power():
    plan = schedule("asap", snapshot())
    assert plan == {"manual_A": 6.0, "manual_B": 6.0}
    assert sum(plan.values()) == 12.0
