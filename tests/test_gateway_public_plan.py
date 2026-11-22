"""B：第13章计划消息入口（``receive_public_plan``）的校验、幂等与限额测试。"""
import pytest

from src.edge.gateway import EdgeGateway


def message(power_kw, *, command_id="cmd-0001", snapshot_seq=1, plan_version=1,
            run_id="run_test", valid_from="2019-05-01T09:00:00Z",
            expires_at="2019-05-01T09:05:00Z"):
    return {
        "schema_version": 1,
        "run_id": run_id,
        "command_id": command_id,
        "snapshot_seq": snapshot_seq,
        "plan_version": plan_version,
        "valid_from_sim": valid_from,
        "expires_at_sim": expires_at,
        "power_kw": power_kw,
    }


def local_state(gateway, *, capacity=6.0, vehicles=None):
    if vehicles is None:
        vehicles = [
            {"id": "A", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
            {"id": "B", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
        ]
    return gateway.update_local_state({"capacity_kw": capacity, "vehicles": vehicles})


def test_accepts_plan_and_returns_ack_with_command_id():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    ack = gateway.receive_public_plan(message({"A": 4.0, "B": 2.0}))

    assert ack["status"] == "ACCEPTED"
    assert ack["command_id"] == "cmd-0001"
    assert ack["snapshot_seq"] == 1
    assert ack["plan_version"] == 1
    assert ack["accepted_power_kw"] == {"A": 4.0, "B": 2.0}
    assert ack["reason"] is None
    assert ack["duplicate"] is False
    assert ack["gateway_mode"] == "CLOUD"


def test_clips_to_site_capacity_and_keeps_ratio():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway, capacity=6.0)

    ack = gateway.receive_public_plan(
        message({"A": 6.0, "B": 3.0}, command_id="cmd-clip"))

    assert ack["status"] == "ACCEPTED_CLIPPED"
    assert ack["requested_power_kw"] == {"A": 6.0, "B": 3.0}
    assert sum(ack["accepted_power_kw"].values()) == pytest.approx(6.0)
    assert ack["accepted_power_kw"]["A"] == pytest.approx(4.0)
    assert ack["accepted_power_kw"]["B"] == pytest.approx(2.0)


def test_ineligible_and_unknown_sessions_are_zeroed():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway, vehicles=[
        {"id": "A", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
        {"id": "B", "status": "WAITING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
        {"id": "C", "status": "TARGET_MET", "remaining_kwh": 0.0, "max_power_kw": 6.0},
    ])

    ack = gateway.receive_public_plan(
        message({"A": 4.0, "B": 2.0, "C": 2.0, "gone": 1.0}, command_id="cmd-mixed"))

    assert ack["accepted_power_kw"] == {"A": 4.0, "B": 0.0, "C": 0.0, "gone": 0.0}


def test_duplicate_same_content_returns_cached_ack():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    first = gateway.receive_public_plan(message({"A": 4.0, "B": 2.0}))
    again = gateway.receive_public_plan(message({"A": 4.0, "B": 2.0}))

    assert first["status"] == "ACCEPTED"
    assert again["duplicate"] is True
    assert again["accepted_power_kw"] == first["accepted_power_kw"]
    # 重复命令不能推进版本，也不能再调用一次设备。
    assert gateway.latest_version == 1
    assert gateway.latest_plan_version == 1


def test_same_command_id_with_different_content_is_rejected():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    gateway.receive_public_plan(message({"A": 4.0, "B": 2.0}))
    reused = gateway.receive_public_plan(
        message({"A": 1.0, "B": 1.0}, snapshot_seq=2, plan_version=2))

    assert reused["status"] == "REJECTED"
    assert "同ID不同内容" in reused["reason"]
    assert gateway.latest_version == 1


def test_old_snapshot_version_is_rejected():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    gateway.receive_public_plan(message({"A": 4.0}, snapshot_seq=2, plan_version=1))
    stale = gateway.receive_public_plan(
        message({"A": 4.0}, command_id="cmd-stale", snapshot_seq=1, plan_version=2))

    assert stale["status"] == "REJECTED"
    assert "Old version" in stale["reason"]


def test_non_increasing_plan_version_is_rejected():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    gateway.receive_public_plan(message({"A": 4.0}, snapshot_seq=1, plan_version=2))
    reused_version = gateway.receive_public_plan(
        message({"A": 1.0}, command_id="cmd-v2", snapshot_seq=2, plan_version=2))

    assert reused_version["status"] == "REJECTED"
    assert "plan_version" in reused_version["reason"]


def test_wrong_run_id_and_bad_fields_are_rejected():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    wrong_run = gateway.receive_public_plan(
        message({"A": 1.0}, run_id="other_run"))
    assert wrong_run["status"] == "REJECTED"
    assert "run_id" in wrong_run["reason"]

    extra = message({"A": 1.0}, command_id="cmd-extra")
    extra["note"] = "额外字段"
    assert gateway.receive_public_plan(extra)["status"] == "REJECTED"

    missing = message({"A": 1.0}, command_id="cmd-missing")
    del missing["expires_at_sim"]
    assert gateway.receive_public_plan(missing)["status"] == "REJECTED"


def test_negative_or_nonfinite_power_is_rejected():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)

    assert gateway.receive_public_plan(
        message({"A": -1.0}, command_id="cmd-neg"))["status"] == "REJECTED"
    assert gateway.receive_public_plan(
        message({"A": float("nan")}, command_id="cmd-nan"))["status"] == "REJECTED"


def test_fallback_mode_rejects_cloud_plan():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)
    gateway.disconnect_cloud()

    ack = gateway.receive_public_plan(message({"A": 1.0}))

    assert ack["status"] == "REJECTED"
    assert ack["gateway_mode"] == "FALLBACK"


def test_capacity_drop_clips_before_next_period():
    gateway = EdgeGateway(capacity_kw=6.0, run_id="run_test")
    local_state(gateway)
    gateway.receive_public_plan(message({"A": 4.0, "B": 2.0}))

    result = gateway.update_local_state({
        "capacity_kw": 2.0,
        "vehicles": [
            {"id": "A", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
            {"id": "B", "status": "CHARGING", "remaining_kwh": 4.0, "max_power_kw": 6.0},
        ],
    })

    assert result["status"] == "STATE_UPDATED_CLIPPED"
    assert sum(result["plan"].values()) <= 2.0 + 1e-9
    assert result["plan"]["A"] == pytest.approx(1.333333, abs=1e-5)
