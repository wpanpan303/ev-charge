"""B：策略输出 -> A 侧 PowerPlan 的构造测试。"""
import math

import pytest

from src.common.control import PowerPlan
from src.common.schemas import PublicSnapshot, PublicVehicle
from src.edge.plan_builder import (build_plan_message, build_power_plan,
                                   zero_power)


def snapshot(vehicles=None, *, sim_time="2019-05-01T09:00:00Z", period=300,
             capacity=6.0):
    if vehicles is None:
        vehicles = [
            PublicVehicle("fixture_A", "P1", "2019-05-01T09:00:00Z", 2.0, 0.0,
                          "2019-05-01T09:30:00Z", 6.0, "QUEUED"),
            PublicVehicle("fixture_B", "P2", "2019-05-01T09:00:00Z", 4.0, 0.0,
                          "2019-05-01T11:00:00Z", 6.0, "QUEUED"),
        ]
    return PublicSnapshot(
        run_id="fixture_device_check", snapshot_seq=1, sim_time_utc=sim_time,
        capacity_kw=capacity, control_period_seconds=period, vehicles=tuple(vehicles))


def test_builds_plan_with_all_current_sessions_covered():
    plan = build_power_plan(snapshot(), {"fixture_A": 4.0},
                            command_id="cmd-1", plan_version=1)

    assert isinstance(plan, PowerPlan)
    assert plan.run_id == "fixture_device_check"
    assert plan.snapshot_seq == 1
    assert plan.plan_version == 1
    assert plan.command_id == "cmd-1"
    # 未列出的当前车辆按0处理，不继承旧命令。
    assert dict(plan.power_kw) == {"fixture_A": 4.0, "fixture_B": 0.0}


def test_validity_window_is_one_control_period():
    plan = build_power_plan(snapshot(), {}, command_id="cmd-1", plan_version=1)
    assert plan.valid_from_sim == "2019-05-01T09:00:00Z"
    assert plan.expires_at_sim == "2019-05-01T09:05:00Z"


def test_empty_mapping_means_everyone_zero():
    plan = build_power_plan(snapshot(), {}, command_id="cmd-1", plan_version=1)
    assert dict(plan.power_kw) == {"fixture_A": 0.0, "fixture_B": 0.0}


def test_unknown_session_is_rejected():
    with pytest.raises(ValueError):
        build_power_plan(snapshot(), {"fixture_C": 1.0},
                         command_id="cmd-1", plan_version=1)


def test_negative_and_nonfinite_power_are_rejected():
    for bad in (-1.0, float("nan"), float("inf"), True):
        with pytest.raises(ValueError):
            build_power_plan(snapshot(), {"fixture_A": bad},
                             command_id="cmd-1", plan_version=1)


def test_requires_positive_plan_version_and_snapshot_seq():
    with pytest.raises(ValueError):
        build_power_plan(snapshot(), {}, command_id="cmd-1", plan_version=0)

    empty = snapshot(vehicles=[])
    with pytest.raises(ValueError):
        # snapshot_seq 由快照给出，这里构造一个非法值确认被拒绝。
        PublicSnapshot(run_id="r", snapshot_seq=0, sim_time_utc="2019-05-01T09:00:00Z",
                       capacity_kw=6.0, control_period_seconds=300, vehicles=())
    with pytest.raises(ValueError):
        build_power_plan(empty.to_dict() | {"snapshot_seq": 0}, {},
                         command_id="cmd-1", plan_version=1)


def test_message_whitelist_matches_power_plan():
    message = build_plan_message(snapshot(), {"fixture_A": 4.0},
                                 command_id="cmd-1", plan_version=1)
    assert set(message) == {
        "schema_version", "run_id", "command_id", "snapshot_seq", "plan_version",
        "valid_from_sim", "expires_at_sim", "power_kw",
    }
    assert PowerPlan.from_dict(message).to_dict() == message


def test_zero_power_helper():
    assert zero_power(snapshot()) == {"fixture_A": 0.0, "fixture_B": 0.0}
