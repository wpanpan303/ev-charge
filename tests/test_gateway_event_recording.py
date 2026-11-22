from src.edge.event_log import EdgeEventRecorder
from src.edge.gateway import EdgeGateway


def create_gateway(tmp_path):
    recorder = EdgeEventRecorder(
        path=tmp_path / "edge_events.jsonl",
        run_id="integration-test",
    )
    gateway = EdgeGateway(
        capacity_kw=10.0,
        event_recorder=recorder,
    )
    return gateway, recorder


def find_event(recorder, event_type):
    matches = [
        event
        for event in recorder.read_all()
        if event["event_type"] == event_type
    ]
    assert matches, f"Missing event: {event_type}"
    return matches[-1]


def test_accepted_cloud_plan_is_recorded(tmp_path):
    gateway, recorder = create_gateway(tmp_path)

    gateway.update_local_state(
        {
            "capacity_kw": 10.0,
            "vehicles": [
                {
                    "id": "A",
                    "status": "CHARGING",
                    "remaining_kwh": 4.0,
                    "max_power_kw": 6.0,
                },
            ],
        }
    )

    result = gateway.receive_cloud_plan(
        {"A": 9.0},
        snapshot_version=1,
        command_id="cmd-1",
    )

    assert result["status"] == "ACCEPTED_CLIPPED"

    event = find_event(
        recorder,
        "cloud_plan_accepted",
    )

    assert event["data"]["snapshot_version"] == 1
    assert event["data"]["command_id"] == "cmd-1"
    assert event["data"]["requested_plan"] == {"A": 9.0}
    assert event["data"]["applied_plan"] == {"A": 6.0}
    assert event["data"]["status"] == "ACCEPTED_CLIPPED"


def test_rejected_cloud_plan_is_recorded(tmp_path):
    gateway, recorder = create_gateway(tmp_path)

    result = gateway.receive_cloud_plan(
        {"A": -1.0},
        snapshot_version=1,
        command_id="cmd-invalid",
    )

    assert result["status"] == "REJECTED"

    event = find_event(
        recorder,
        "cloud_plan_rejected",
    )

    assert event["data"]["snapshot_version"] == 1
    assert event["data"]["command_id"] == "cmd-invalid"
    assert event["data"]["reason"] == result["reason"]


def test_cloud_timeout_and_mode_change_are_recorded(
    tmp_path,
):
    gateway, recorder = create_gateway(tmp_path)

    gateway.begin_cloud_wait(
        snapshot_version=3,
        wall_time=100.0,
    )

    timed_out = gateway.check_cloud_timeout(
        wall_time=102.0,
    )

    assert timed_out is True
    assert gateway.mode == "FALLBACK"

    timeout_event = find_event(
        recorder,
        "cloud_plan_timeout",
    )
    assert timeout_event["data"]["snapshot_version"] == 3

    mode_event = find_event(
        recorder,
        "mode_changed",
    )
    assert mode_event["data"]["previous_mode"] == "CLOUD"
    assert mode_event["data"]["new_mode"] == "FALLBACK"
    assert mode_event["data"]["reason"] == "cloud_timeout"


def test_capacity_clipping_is_recorded(tmp_path):
    gateway, recorder = create_gateway(tmp_path)

    gateway.receive_cloud_plan(
        {"A": 8.0},
        snapshot_version=1,
        command_id="cmd-before-drop",
    )

    result = gateway.update_local_state(
        {
            "capacity_kw": 4.0,
            "vehicles": [
                {
                    "id": "A",
                    "status": "CHARGING",
                    "remaining_kwh": 4.0,
                    "max_power_kw": 8.0,
                },
            ],
        }
    )

    assert result == {
        "status": "STATE_UPDATED_CLIPPED",
        "plan": {"A": 4.0},
    }

    event = find_event(
        recorder,
        "local_state_updated",
    )

    assert event["data"]["previous_capacity_kw"] == 10.0
    assert event["data"]["capacity_kw"] == 4.0
    assert event["data"]["applied_plan"] == {"A": 4.0}
    assert event["data"]["status"] == (
        "STATE_UPDATED_CLIPPED"
    )