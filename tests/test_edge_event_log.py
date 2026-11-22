import importlib
import json

import pytest


def recorder_class():
    module = importlib.import_module(
        "src.edge.event_log"
    )
    return module.EdgeEventRecorder


def test_appends_structured_jsonl_events(tmp_path):
    EdgeEventRecorder = recorder_class()

    log_path = tmp_path / "edge_events.jsonl"

    recorder = EdgeEventRecorder(
        path=log_path,
        run_id="run-001",
    )

    first = recorder.append(
        event_type="mode_changed",
        sim_time="2019-05-01T09:00:00Z",
        data={
            "from": "CLOUD",
            "to": "FALLBACK",
        },
        wall_time_utc=(
            "2026-11-20T08:00:00Z"
        ),
    )

    second = recorder.append(
        event_type="plan_applied",
        sim_time="2019-05-01T09:05:00Z",
        data={
            "plan": {
                "A": 4.0,
                "B": 2.0,
            }
        },
        wall_time_utc=(
            "2026-11-20T08:00:01Z"
        ),
    )

    assert first["edge_seq"] == 1
    assert second["edge_seq"] == 2

    lines = log_path.read_text(
        encoding="utf-8"
    ).splitlines()

    assert len(lines) == 2

    records = [
        json.loads(line)
        for line in lines
    ]

    assert records[0] == {
        "schema_version": 1,
        "run_id": "run-001",
        "edge_seq": 1,
        "wall_time_utc": (
            "2026-11-20T08:00:00Z"
        ),
        "sim_time": (
            "2019-05-01T09:00:00Z"
        ),
        "event_type": "mode_changed",
        "data": {
            "from": "CLOUD",
            "to": "FALLBACK",
        },
    }

    assert records[1]["event_type"] == (
        "plan_applied"
    )
    assert records[1]["data"]["plan"] == {
        "A": 4.0,
        "B": 2.0,
    }


def test_reopening_log_continues_sequence(tmp_path):
    EdgeEventRecorder = recorder_class()

    log_path = tmp_path / "edge_events.jsonl"

    first_recorder = EdgeEventRecorder(
        path=log_path,
        run_id="run-001",
    )

    first_recorder.append(
        event_type="first",
        data={},
    )
    first_recorder.append(
        event_type="second",
        data={},
    )

    reopened_recorder = EdgeEventRecorder(
        path=log_path,
        run_id="run-001",
    )

    third = reopened_recorder.append(
        event_type="third",
        data={},
    )

    assert third["edge_seq"] == 3

    records = [
        json.loads(line)
        for line in log_path.read_text(
            encoding="utf-8"
        ).splitlines()
    ]

    assert [
        record["edge_seq"]
        for record in records
    ] == [1, 2, 3]


def test_rejects_different_run_in_existing_file(
    tmp_path,
):
    EdgeEventRecorder = recorder_class()

    log_path = tmp_path / "edge_events.jsonl"

    recorder = EdgeEventRecorder(
        path=log_path,
        run_id="run-001",
    )

    recorder.append(
        event_type="created",
        data={},
    )

    with pytest.raises(
        ValueError,
        match="run_id",
    ):
        EdgeEventRecorder(
            path=log_path,
            run_id="run-002",
        )