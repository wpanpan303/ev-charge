"""前端展示层纯函数测试：数字格式、事件语义、曲线抽点与空态，不依赖浏览器。"""
import pytest

from ui import events_model, experiments_view, kit
from ui.data_view import size_text
from ui.feed import chart_series, mode_bands, unique_times
from ui.station_view import scene_data

ACK = {
    "reason": "ACCEPTED_CLIPPED: Execution limits were applied.",
    "sim_time_utc": "2019-05-01T15:00:00Z", "snapshot_seq": 7,
    "actual_power_kw": {"a": 4.0, "b": 6.0},
    "command_id": "cmd1", "accepted": True,
}
COMMAND = {"command_id": "cmd1", "power_kw": {"a": 7.0, "b": 6.0}}


def test_number_formats_follow_the_spec():
    assert kit.kw(12.34) == "12.3"
    assert kit.kwh(1.23456) == "1.235"
    assert kit.pct(95.26) == "95.3"
    assert kit.pp(1.9123) == "+1.91 pp"
    assert kit.pp(-0.3) == "-0.30 pp"
    assert kit.num(None, 1) == kit.MISSING
    assert kit.num(float("nan"), 1) == kit.MISSING
    assert kit.num(True, 1) == kit.MISSING


def test_thin_keeps_first_last_and_peak():
    values = [0, 1, 9, 1, 0, 2, 0]
    kept = kit.thin(values, 4)
    assert kept[0] == 0 and kept[-1] == len(values) - 1
    assert 2 in kept
    assert len(kept) <= 4
    assert kit.thin(values, 99) == list(range(len(values)))


def test_unique_times_keeps_last_report_per_sim_time():
    rows = [{"sim_time_utc": "t1", "site_power_kw": 1}, {"sim_time_utc": "t1", "site_power_kw": 2},
            {"sim_time_utc": "t2", "site_power_kw": 3}]
    assert unique_times(rows) == [rows[1], rows[2]]


def test_mode_bands_close_at_cloud_and_at_run_end():
    logs = {"events": [
        {"event_type": "mode", "mode": "CLOUD", "sim_time_utc": "2019-05-01T00:00:00Z", "event_seq": 1},
        {"event_type": "mode", "mode": "FALLBACK", "sim_time_utc": "2019-05-01T01:00:00Z", "event_seq": 2},
        {"event_type": "mode", "mode": "RESYNC", "sim_time_utc": "2019-05-01T02:00:00Z", "event_seq": 3},
        {"event_type": "mode", "mode": "CLOUD", "sim_time_utc": "2019-05-01T03:00:00Z", "event_seq": 4},
        {"event_type": "mode", "mode": "FALLBACK", "sim_time_utc": "2019-05-01T04:00:00Z", "event_seq": 5},
    ]}
    bands = mode_bands(logs, kit.epoch("2019-05-01T05:00:00Z"))
    assert [band["mode"] for band in bands] == ["FALLBACK", "RESYNC", "FALLBACK"]
    assert bands[0]["t1"] == kit.epoch("2019-05-01T02:00:00Z")
    assert bands[-1]["t1"] == kit.epoch("2019-05-01T05:00:00Z")


def test_chart_series_reports_exact_charging_count_and_falls_back():
    moment = "2019-05-01T00:00:00Z"
    row = {"sim_time_utc": moment, "site_power_kw": 7.25, "capacity_kw": 60, "vehicles": [{"session_id": "a"}]}
    points, label = chart_series([row], {"counts": {moment: 3}})
    assert label == "在充车辆数" and points["n"] == [3]
    points, label = chart_series([row])
    assert label == "在站车辆数" and points["n"] == [1]
    assert points["p"] == [pytest.approx(7.25)]


def test_clipped_ack_shows_planned_actual_and_biggest_change():
    items = events_model.classify({"acks": [ACK], "commands": [COMMAND]})
    assert len(items) == 1
    item = items[0]
    assert item["type"] == "clipped"
    assert "计划 13.0 kW" in item["text"] and "裁剪为 10.0 kW" in item["text"]
    assert "最大调整 3.0 kW" in item["text"]


def test_quiet_run_has_a_positive_empty_state():
    logs = {"events": [{"event_type": "started", "sim_time_utc": "2019-05-01T00:00:00Z", "event_seq": 1}],
            "acks": [{"reason": "ACCEPTED", "sim_time_utc": "2019-05-01T00:01:00Z", "snapshot_seq": 1}]}
    items = events_model.classify(logs)
    assert events_model.is_quiet(items)
    assert events_model.filter_items(items, ["fallback"]) == []


def test_conclusion_reports_equal_capacities_as_no_difference():
    groups = [(0.6, 88.2, {
        "equal_share": {"satisfaction_percent": 92.31},
        "edf": {"satisfaction_percent": 93.03},
        "rolling_lp": {"satisfaction_percent": 95.23},
    }), (1.0, 147.0, {
        "equal_share": {"satisfaction_percent": 95.29},
        "edf": {"satisfaction_percent": 95.29},
        "rolling_lp": {"satisfaction_percent": 95.29},
    })]
    text = experiments_view.conclusion(groups)
    assert "两阶段 LP最高" in text or "两阶段 LP 最高" in text
    assert "差异消失" in text
    assert experiments_view.conclusion([]) == ""


def test_capacity_groups_ignores_scenarios_and_formal_only():
    runs = [
        {"strategy": "rolling_lp", "capacity_ratio": 0.6, "capacity_kw": 88.2,
         "metrics": {"satisfaction_percent": 95.2}},
        {"strategy": "asap", "capacity_ratio": 0.6, "capacity_kw": 88.2,
         "metrics": {"satisfaction_percent": 100}},
        {"strategy": "edf", "capacity_ratio": 0.8, "scenario": "cloud_cut", "capacity_kw": 117.6,
         "metrics": {"satisfaction_percent": 90}},
    ]
    groups = experiments_view.capacity_groups(runs)
    assert len(groups) == 1 and groups[0][0] == 0.6
    assert 95.2 == groups[0][2]["rolling_lp"]["satisfaction_percent"]


def test_scene_labels_simulation_time_and_keeps_view_state():
    data = scene_data("run1", [], None, "设备执行报告", "05-01 12:00", "等待数据", charging_only=True)
    assert data["time"] == "05-01 12:00（仿真）"
    assert data["charging_only"] is True and data["bay_count"] == 20


def test_export_size_human_readable():
    assert size_text(410016) == "400.4 KB"
    assert size_text(2 * 1024 * 1024) == "2.00 MB"
    assert size_text(0) is None
