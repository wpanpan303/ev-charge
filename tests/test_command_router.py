"""B：边缘命令路由的单元测试（不需要 broker）。"""
import json

import pytest

from src.common.schemas import PublicSnapshot, PublicVehicle
from src.edge.command_router import CommandRouter
from src.edge.event_log import EdgeEventRecorder
from src.edge.gateway import EdgeGateway


def build(tmp_path, *, capacity=6.0):
    recorder = EdgeEventRecorder(path=tmp_path / "edge.jsonl", run_id="router-test")
    gateway = EdgeGateway(capacity_kw=capacity, event_recorder=recorder, run_id="router-test")
    return CommandRouter(gateway, recorder=recorder), gateway, recorder


def plan_message(power_kw, *, seq=1, version=1, command_id="cmd-0001"):
    return {
        "schema_version": 1,
        "run_id": "router-test",
        "command_id": command_id,
        "snapshot_seq": seq,
        "plan_version": version,
        "valid_from_sim": "2019-05-01T09:00:00Z",
        "expires_at_sim": "2019-05-01T09:05:00Z",
        "power_kw": power_kw,
    }


def public_snapshot_payload():
    snapshot = PublicSnapshot(
        run_id="router-test", snapshot_seq=1, sim_time_utc="2019-05-01T09:00:00Z",
        capacity_kw=6.0, control_period_seconds=300,
        vehicles=(
            PublicVehicle("fixture_A", "P1", "2019-05-01T09:00:00Z", 2.0, 0.0,
                          "2019-05-01T09:30:00Z", 6.0, "QUEUED"),
        ),
    )
    return json.dumps(snapshot.to_dict())


def test_power_plan_message_is_accepted(tmp_path):
    router, gateway, _ = build(tmp_path)
    ack = router.handle_command(json.dumps(plan_message({"fixture_A": 4.0})))
    assert ack["status"] == "ACCEPTED"
    assert ack["source"] == "cloud"
    assert ack["accepted_power_kw"] == {"fixture_A": 4.0}
    assert ack["command_id"] == "cmd-0001"


def test_legacy_plans_format_still_works(tmp_path):
    router, gateway, _ = build(tmp_path)

    ack = router.handle_command(json.dumps(
        {"plans": {"A": 3.0}, "snapshot_seq": 1, "command_id": "legacy-1"}))

    assert ack["status"] == "ACCEPTED"
    assert ack["source"] == "legacy_cloud"
    assert ack["accepted_power_kw"] == {"A": 3.0}


def test_garbage_payload_is_rejected_not_crashing(tmp_path):
    router, _, _ = build(tmp_path)

    for payload in ("not json", "[1,2,3]", json.dumps({"foo": 1})):
        ack = router.handle_command(payload)
        assert ack["status"] == "REJECTED"
        assert ack["reason"]


def test_duplicate_command_hits_cache(tmp_path):
    router, gateway, _ = build(tmp_path)

    first = router.handle_command(json.dumps(plan_message({"fixture_A": 4.0})))
    again = router.handle_command(json.dumps(plan_message({"fixture_A": 4.0})))

    assert first["duplicate"] is False
    assert again["duplicate"] is True
    assert again["accepted_power_kw"] == first["accepted_power_kw"]


def test_telemetry_builds_local_state_from_public_snapshot(tmp_path):
    router, gateway, recorder = build(tmp_path)

    router.handle_telemetry(public_snapshot_payload())

    assert gateway.local_vehicles is not None
    assert set(gateway.local_vehicles) == {"fixture_A"}
    assert gateway.local_vehicles["fixture_A"]["max_power_kw"] == 6.0
    assert any(event["event_type"] == "telemetry_applied" for event in recorder.read_all())


def test_local_schedule_refuses_to_invent_vehicles(tmp_path):
    router, gateway, recorder = build(tmp_path)
    gateway.disconnect_cloud()

    # 从未收到遥测：不能凭空造车，只能跳过并留痕。
    assert router.local_schedule() is None
    assert any(event["event_type"] == "local_schedule_skipped"
               for event in recorder.read_all())

    router.handle_telemetry(public_snapshot_payload())
    assert router.local_schedule() == {"fixture_A": 6.0}


def test_telemetry_without_vehicles_is_rejected(tmp_path):
    router, _, _ = build(tmp_path)

    with pytest.raises(ValueError):
        router.handle_telemetry(json.dumps({"capacity_kw": 6.0}))
