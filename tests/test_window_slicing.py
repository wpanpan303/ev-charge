"""按窗口切片与冻结队列过滤（第17/18章）的测试。"""
import json

import pytest

from src.experiments.metrics import calculate_run_metrics
from src.edge.integration import arrivals_in_window, slice_events_for_window


def events():
    def plugin(session, at):
        return {"schema_version": 1, "event_id": f"{session}:PLUGIN", "event_type": "PLUGIN",
                "effective_at": at, "session_id": session, "station_id": session,
                "source_record_index": 0, "payload": {"timezone": "America/Los_Angeles"},
                "sequence": 1}

    def update(session, at, target, departure):
        return {"schema_version": 1, "event_id": f"{session}:UPDATE", "event_type": "USER_UPDATE",
                "effective_at": at, "session_id": session, "station_id": session,
                "source_record_index": 0,
                "payload": {"target_energy_kwh": target,
                            "requested_departure_utc": departure,
                            "original_modified_at": at, "source_input_index": 0,
                            "quality_flags": []},
                "sequence": 2}

    def unplug(session, at):
        return {"schema_version": 1, "event_id": f"{session}:UNPLUG", "event_type": "UNPLUG",
                "effective_at": at, "session_id": session, "station_id": session,
                "source_record_index": 0, "payload": {}, "sequence": 3}

    return [
        # 背景负载：窗口开始前就已在充电
        plugin("bg", "2019-05-01T08:00:00Z"),
        update("bg", "2019-05-01T08:00:00Z", 10.0, "2019-05-01T12:00:00Z"),
        # 窗口内到达的两辆车
        plugin("a", "2019-05-01T09:00:00Z"),
        update("a", "2019-05-01T09:00:00Z", 2.0, "2019-05-01T09:30:00Z"),
        plugin("b", "2019-05-01T09:10:00Z"),
        update("b", "2019-05-01T09:10:00Z", 1.0, "2019-05-01T10:00:00Z"),
        # 拔枪：b 正好在窗口终点拔枪，必须被计入（不能因为边界丢掉）
        unplug("a", "2019-05-01T09:30:00Z"),
        unplug("b", "2019-05-01T10:00:00Z"),
        unplug("bg", "2019-05-01T12:00:00Z"),
    ]


def test_slice_keeps_background_session_and_extends_start():
    selected, sim_start, info = slice_events_for_window(
        events(), "2019-05-01T09:00:00Z", "2019-05-01T10:00:00Z")

    # 背景车 bg 08:00 接入 → 仿真必须从 08:00 起跑，否则它会凭空消失
    assert sim_start == "2019-05-01T08:00:00Z"
    assert info["background_session_count"] == 1
    assert {event["session_id"] for event in selected} == {"bg", "a", "b"}
    # 12:00 的 bg 拔枪在窗口外，必须被丢弃
    assert all(event["effective_at"] <= "2019-05-01T10:00:00Z" for event in selected)


def test_slice_counts_truncated_sessions():
    _, _, info = slice_events_for_window(
        events(), "2019-05-01T09:00:00Z", "2019-05-01T09:40:00Z")

    # a 已拔枪；b 和 bg 在窗口结束时仍连接 → 截断
    assert info["truncated_session_count"] == 2
    assert info["window_end_utc"] == "2019-05-01T09:40:00Z"


def test_slice_rejects_bad_window():
    with pytest.raises(ValueError):
        slice_events_for_window(events(), "2019-05-01T10:00:00Z", "2019-05-01T09:00:00Z")
    with pytest.raises(ValueError):
        slice_events_for_window(events(), "2019-06-01T00:00:00Z", "2019-06-02T00:00:00Z")


def test_arrivals_in_window_is_the_default_cohort():
    selected, sim_start, _ = slice_events_for_window(
        events(), "2019-05-01T09:00:00Z", "2019-05-01T10:00:00Z")

    cohort = arrivals_in_window(
        selected, window_start="2019-05-01T09:00:00Z",
        window_end="2019-05-01T10:00:00Z", sim_start=sim_start)

    assert cohort == ["a", "b"]      # bg 是背景负载，不在本窗口队列里


def test_no_window_runs_the_whole_stream():
    selected, sim_start, info = slice_events_for_window(events())

    assert sim_start == "2019-05-01T08:00:00Z"
    assert len(selected) == len(events())
    assert info["dropped_event_count"] == 0


# --------------------------------------------------------------- 指标队列过滤

def sessions():
    return [
        {"session_id": "bg", "target_kwh": 10.0, "delivered_kwh": 5.0},
        {"session_id": "a", "target_kwh": 2.0, "delivered_kwh": 2.0},
        {"session_id": "b", "target_kwh": 1.0, "delivered_kwh": 1.0},
    ]


def test_metrics_without_cohort_counts_everything():
    metrics = calculate_run_metrics(sessions(), [], [])

    assert metrics["total_target_kwh"] == pytest.approx(13.0)
    assert metrics["total_delivered_kwh"] == pytest.approx(8.0)
    assert metrics["satisfaction_percent"] == pytest.approx(61.538462, abs=1e-5)
    assert metrics["cohort_filtered_out_count"] == 0


def test_metrics_with_cohort_excludes_background_load():
    metrics = calculate_run_metrics(
        sessions(), [], [], cohort_session_ids=["a", "b"])

    # 背景负载 bg 被排除：目标 3、交付 3、满足率 100
    assert metrics["total_target_kwh"] == pytest.approx(3.0)
    assert metrics["total_delivered_kwh"] == pytest.approx(3.0)
    assert metrics["satisfaction_percent"] == pytest.approx(100.0)
    assert metrics["total_unmet_kwh"] == 0.0
    assert metrics["cohort_filtered_out_count"] == 1


def test_metrics_empty_cohort_reports_zero_not_crash():
    metrics = calculate_run_metrics(sessions(), [], [], cohort_session_ids=[])

    assert metrics["eligible_session_count"] == 0
    assert metrics["cohort_filtered_out_count"] == 3


def test_plan_window_runs_until_cohort_unplugged():
    """第17章：测试结束后继续仿真直到队列全部拔枪，而不是停在窗口终点。"""
    from src.edge.integration import plan_window

    selected, sim_start, run_end, cohort, source, info = plan_window(
        events(), "2019-05-01T09:00:00Z", "2019-05-01T09:20:00Z")

    assert cohort == ["a", "b"]
    assert source == "window_arrivals"
    # b 在 10:00 才拔枪 → 必须跑到 10:00，不能停在 09:20
    assert run_end == "2019-05-01T10:00:00Z"
    assert sim_start == "2019-05-01T08:00:00Z"
    assert info["cohort_size"] == 2
    assert info["background_session_count"] == 1


def test_plan_window_explicit_cohort_is_frozen():
    from src.edge.integration import plan_window

    _, _, run_end, cohort, source, _ = plan_window(
        events(), "2019-05-01T09:00:00Z", "2019-05-01T09:20:00Z",
        cohort_session_ids=["b"])

    assert cohort == ["b"]
    assert source == "explicit"
    assert run_end == "2019-05-01T10:00:00Z"


def test_long_spanning_session_does_not_leave_orphan_events():
    """窗口起点前已结束的会话必须整段排除，否则 UNPLUG 会变成孤儿事件。

    场景：一个会话在窗口开始前 5 天就接入、窗口开始后才拔枪（背景负载）；
    另一个会话在窗口开始前就结束了。后者不能把 UNPLUG 留在事件流里。
    """
    from src.edge.integration import plan_window

    def plugin(session, at):
        return {"event_type": "PLUGIN", "effective_at": at, "session_id": session,
                "station_id": session, "payload": {}, "source_record_index": 0,
                "event_id": f"{session}:P", "schema_version": 1, "sequence": 1}

    def unplug(session, at):
        return {"event_type": "UNPLUG", "effective_at": at, "session_id": session,
                "station_id": session, "payload": {}, "source_record_index": 0,
                "event_id": f"{session}:U", "schema_version": 1, "sequence": 2}

    rows = [
        # 长停：05-03 接入，05-08 拔枪（窗口从 05-08 开始 → 它是背景负载）
        plugin("long", "2019-05-03T10:00:00Z"),
        unplug("long", "2019-05-08T15:00:00Z"),
        # 早结束：05-06 接入、05-06 拔枪（窗口开始前就结束了）
        plugin("early", "2019-05-06T08:00:00Z"),
        unplug("early", "2019-05-06T12:00:00Z"),
        # 窗口内到达
        plugin("inwin", "2019-05-08T09:00:00Z"),
        unplug("inwin", "2019-05-08T18:00:00Z"),
    ]

    selected, sim_start, run_end, cohort, source, info = plan_window(
        rows, "2019-05-08T07:00:00Z", "2019-05-09T07:00:00Z")

    # 仿真从长停车的接入时刻开始
    assert sim_start == "2019-05-03T10:00:00Z"
    # 每个 UNPLUG 都必须有对应的 PLUGIN，不能有孤儿事件
    plugged = {event["session_id"] for event in selected if event["event_type"] == "PLUGIN"}
    unplugged = {event["session_id"] for event in selected if event["event_type"] == "UNPLUG"}
    assert unplugged <= plugged, f"孤儿 UNPLUG: {unplugged - plugged}"
    # 早结束的会话整段被排除
    assert "early" not in {event["session_id"] for event in selected}
    assert cohort == ["inwin"]
    assert info["background_session_count"] == 1
    assert info["relevant_session_count"] == 2
