"""B：A 的 PublicSnapshot v1 -> B 策略视图的适配测试。"""
import pytest

from src.algorithms.adapter import (eligible_vehicles, steps_left,
                                    to_algorithm_view)
from src.common.schemas import PublicSnapshot, PublicVehicle


def vehicle(session_id, *, target=2.0, delivered=0.0, departure="2019-05-01T09:30:00Z",
            state="QUEUED", max_power=6.0, station="P1", connection="2019-05-01T09:00:00Z"):
    return PublicVehicle(
        session_id=session_id, station_id=station,
        connection_time_utc=connection, target_energy_kwh=target,
        delivered_energy_kwh=delivered, requested_departure_utc=departure,
        max_power_kw=max_power, state=state)


def snapshot(vehicles, *, capacity=6.0, sim_time="2019-05-01T09:00:00Z", period=300):
    return PublicSnapshot(
        run_id="adapter_test", snapshot_seq=1, sim_time_utc=sim_time,
        capacity_kw=capacity, control_period_seconds=period,
        vehicles=tuple(vehicles))


def test_maps_public_fields_to_strategy_fields():
    view = to_algorithm_view(snapshot([vehicle("fixture_A")]))

    assert view["capacity_kw"] == 6.0
    assert view["control_period_seconds"] == 300
    assert view["run_id"] == "adapter_test"
    assert view["snapshot_seq"] == 1

    row = view["vehicles"][0]
    assert row["id"] == "fixture_A"
    assert row["session_id"] == "fixture_A"
    assert row["status"] == "QUEUED"
    assert row["remaining_kwh"] == 2.0
    assert row["departure_time"] == "2019-05-01T09:30:00Z"
    assert row["connection_time"] == "2019-05-01T09:00:00Z"
    assert row["max_power_kw"] == 6.0


def test_remaining_demand_uses_target_minus_delivered():
    view = to_algorithm_view(snapshot([vehicle("A", target=4.0, delivered=1.5)]))
    assert view["vehicles"][0]["remaining_kwh"] == pytest.approx(2.5)


def test_delivered_above_target_clamps_to_zero():
    view = to_algorithm_view(snapshot([vehicle("A", target=2.0, delivered=3.0, state="TARGET_MET")]))
    assert view["vehicles"][0]["remaining_kwh"] == 0.0


def test_waiting_vehicle_has_zero_remaining_demand():
    waiting = PublicVehicle(
        session_id="A", station_id="P1", connection_time_utc="2019-05-01T09:00:00Z",
        target_energy_kwh=None, delivered_energy_kwh=0.0,
        requested_departure_utc=None, max_power_kw=6.0, state="WAITING")
    view = to_algorithm_view(snapshot([waiting]))
    assert view["vehicles"][0]["remaining_kwh"] == 0.0
    assert view["vehicles"][0]["steps_left"] == 12  # 无申报离站用固定规划长度
    assert eligible_vehicles(view) == []


def test_steps_left_counts_remaining_control_periods():
    # 09:00 -> 09:30，300秒一个周期，正好6段。
    assert steps_left("2019-05-01T09:30:00Z", "2019-05-01T09:00:00Z", 300) == 6
    # 不足一段也要算一段，避免吞掉末尾可用的部分周期。
    assert steps_left("2019-05-01T09:31:00Z", "2019-05-01T09:00:00Z", 300) == 7
    # 没有申报离站用固定规划长度。
    assert steps_left(None, "2019-05-01T09:00:00Z", 300) == 12


def test_overdue_departure_still_keeps_one_period():
    # 第12章：申报截止已过仍连接时，本轮规划截止移到下一控制点。
    assert steps_left("2019-05-01T08:00:00Z", "2019-05-01T09:00:00Z", 300) == 1


def test_eligible_filters_states_and_empty_demand():
    vehicles = [
        vehicle("CHARGING", station="P1", state="CHARGING"),
        vehicle("QUEUED", station="P2", state="QUEUED"),
        vehicle("WAITING", station="P3", state="WAITING", target=None, departure=None),
        vehicle("MET", station="P4", state="TARGET_MET", delivered=2.0),
        vehicle("EMPTY", station="P5", target=1.0, delivered=1.0, state="TARGET_MET"),
    ]
    view = to_algorithm_view(snapshot(vehicles))

    assert [row["id"] for row in eligible_vehicles(view)] == ["CHARGING", "QUEUED"]


def test_accepts_plain_snapshot_dict():
    view = to_algorithm_view(snapshot([vehicle("A")]).to_dict())
    assert view["vehicles"][0]["id"] == "A"


def test_rejects_invalid_period():
    with pytest.raises(ValueError):
        to_algorithm_view({
            "capacity_kw": 6.0, "control_period_seconds": 0,
            "sim_time_utc": "2019-05-01T09:00:00Z", "vehicles": [],
        })
