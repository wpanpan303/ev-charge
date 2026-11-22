"""第11章时间网格的测试：申报截止时刻必须进网格，末段可不足一个控制周期。"""
import numpy as np
import pytest

from src.algorithms.rolling_lp import build_grid, deadline_seconds, schedule_rolling_lp


def test_grid_contains_each_vehicle_deadline_as_a_boundary():
    boundaries, durations, truncated = build_grid(
        [1800.0, 3720.0], period_seconds=300, max_horizon_steps=None)

    assert not truncated
    assert boundaries[0] == 0.0
    assert boundaries[-1] == pytest.approx(3720.0)
    # 3720 不是 300 的整数倍（3700 之后是 3720），必须作为独立边界出现
    assert 1800.0 in set(np.round(boundaries, 6))
    assert 3720.0 in set(np.round(boundaries, 6))
    assert durations.sum() == pytest.approx(3720.0 / 3600.0)


def test_last_segment_can_be_shorter_than_a_control_period():
    boundaries, durations, _ = build_grid(
        [3300.0], period_seconds=300, max_horizon_steps=None)

    assert durations.sum() == pytest.approx(3300.0 / 3600.0)
    # 3300 = 11*300，正好整除；再试 60 秒的极端申报截止
    boundaries, durations, _ = build_grid(
        [60.0], period_seconds=300, max_horizon_steps=None)
    assert len(durations) == 1
    assert durations[0] == pytest.approx(60.0 / 3600.0)   # 1 分钟，不是 5 分钟


def test_horizon_guard_truncates_and_reports():
    boundaries, durations, truncated = build_grid(
        [10 * 3600.0], period_seconds=300, max_horizon_steps=12)

    assert truncated is True
    assert boundaries[-1] == pytest.approx(12 * 300.0)
    assert durations.sum() == pytest.approx(3600.0 / 3600.0)


def test_deadline_uses_requested_departure_from_snapshot():
    vehicle = {"departure_time": "2019-05-01T09:30:00Z", "steps_left": 99}

    seconds = deadline_seconds(
        vehicle, sim_time_utc="2019-05-01T09:00:00Z", period_seconds=300,
        default_horizon_steps=12)

    assert seconds == pytest.approx(1800.0)


def test_overdue_departure_moves_to_next_control_point():
    vehicle = {"departure_time": "2019-05-01T08:00:00Z"}

    seconds = deadline_seconds(
        vehicle, sim_time_utc="2019-05-01T09:00:00Z", period_seconds=300,
        default_horizon_steps=12)

    assert seconds == pytest.approx(300.0)     # 第12章：逾期→下一控制点


def test_missing_departure_falls_back_to_steps_left():
    vehicle = {"steps_left": 7}

    seconds = deadline_seconds(
        vehicle, sim_time_utc="2019-05-01T09:00:00Z", period_seconds=300,
        default_horizon_steps=12)

    assert seconds == pytest.approx(7 * 300.0)


def test_vehicle_with_very_short_deadline_gets_power_only_in_that_window():
    """A 只剩 60 秒就离站：第一段(0-60s)拿满，之后的段必须为 0。

    注意：两辆车同时在段0里都能受电时，"谁拿多少"对目标函数是无差异的
    （站点总功率一样），所以这里只用单辆车来钉住"截止即断供"这一条。
    """
    snapshot = {
        "capacity_kw": 6.0,
        "control_period_seconds": 300,
        "sim_time_utc": "2019-05-01T09:00:00Z",
        "vehicles": [
            {"id": "A", "remaining_kwh": 6.0, "max_power_kw": 6.0,
             "departure_time": "2019-05-01T09:01:00Z"},
        ],
    }

    plan = schedule_rolling_lp(snapshot)

    # 只有 60 秒可用 → 第一段给满 6kW，但最多只能交付 0.1kWh，其余计入缺电。
    # CLARABEL 的原始精度在 1e-5 量级，所以用 1e-4 断言而不是精确相等。
    assert plan["A"] == pytest.approx(6.0, abs=1e-4)


def test_two_vehicles_share_first_segment_within_capacity():
    snapshot = {
        "capacity_kw": 6.0,
        "control_period_seconds": 300,
        "sim_time_utc": "2019-05-01T09:00:00Z",
        "vehicles": [
            {"id": "A", "remaining_kwh": 6.0, "max_power_kw": 6.0,
             "departure_time": "2019-05-01T09:01:00Z"},
            {"id": "B", "remaining_kwh": 6.0, "max_power_kw": 6.0,
             "departure_time": "2019-05-01T10:00:00Z"},
        ],
    }

    plan = schedule_rolling_lp(snapshot)

    assert sum(plan.values()) <= 6.0 + 1e-9
    assert all(power >= 0.0 for power in plan.values())


def test_fallback_reason_is_reported_not_swallowed():
    snapshot = {
        "capacity_kw": -1.0,          # 非法输入 → 走降级
        "vehicles": [{"id": "A", "remaining_kwh": 1.0, "max_power_kw": 6.0}],
    }
    reasons = []

    plan = schedule_rolling_lp(snapshot, on_fallback=reasons.append)

    assert reasons == ["exception"]
    assert plan == {"A": 6.0} or plan == {"A": 0.0}
