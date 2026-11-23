"""B：零依赖 SVG 图表的测试（第20章"比较组件"）。"""
import re

from src.experiments.figures import bar_chart_svg, step_line_svg
from src.experiments.records import exported_power_svg


def test_bar_chart_is_wellformed_and_contains_labels():
    svg = bar_chart_svg(
        ["210 kW", "60 kW"],
        {"edf": [95.78, 87.01], "rolling_lp": [95.78, 92.15]},
        title="策略比较：电量满足率")

    assert svg.startswith("<svg")
    assert svg.rstrip().endswith("</svg>")
    assert "策略比较" in svg
    assert "210 kW" in svg and "60 kW" in svg
    assert "edf" in svg and "rolling_lp" in svg
    assert "95.8" in svg
    # 每组两个策略 → 至少 4 个柱子
    assert len(re.findall(r"<rect", svg)) >= 4


def test_bar_chart_marks_missing_values_instead_of_zero():
    svg = bar_chart_svg(["6 kW"], {"edf": [None]}, title="缺失值")
    assert "—" in svg


def test_bar_chart_handles_empty_input():
    svg = bar_chart_svg([], {}, title="空")
    assert "无数据" in svg
    assert svg.rstrip().endswith("</svg>")


def test_step_line_draws_capacity_reference_line():
    svg = step_line_svg(
        [(0.0, 2.0), (0.5, 6.0), (1.0, 3.0)],
        title="站点总功率", capacity_kw=6.0)

    assert svg.startswith("<svg")
    assert "容量 6 kW" in svg
    assert "stroke-dasharray" in svg  # 容量参考线是虚线
    assert "<path" in svg


def test_step_line_handles_empty_points():
    svg = step_line_svg([], title="空", capacity_kw=6.0)
    assert "无数据" in svg


def test_step_line_can_show_changes_to_station_capacity():
    svg = step_line_svg([(0.0, 4.0), (0.5, 2.0)], title="调容",
                        capacity_points=[(0.0, 6.0), (0.5, 2.0)])

    assert "站点容量（虚线）" in svg
    assert len(re.findall(r"<path", svg)) == 2
    assert "stroke-dasharray" in svg


def test_exported_power_uses_latest_execution_at_each_simulated_instant(monkeypatch):
    rendered = {}
    monkeypatch.setattr("src.experiments.records.step_line_svg",
                        lambda points, **options: rendered.update(points=points, **options))
    reports = [
        {"sim_time_utc": "2019-05-01T09:00:00+00:00", "execution_seq": 2, "site_power_kw": 4.0, "capacity_kw": 6.0},
        {"sim_time_utc": "2019-05-01T10:00:00Z", "execution_seq": 3, "site_power_kw": 2.0, "capacity_kw": 3.0},
        {"sim_time_utc": "2019-05-01T09:00:00Z", "execution_seq": 1, "site_power_kw": 0.0, "capacity_kw": 6.0},
    ]
    exported_power_svg([], reports, strategy="rolling_lp", mode="real")
    assert rendered["points"] == [(0.0, 4.0), (1.0, 2.0)]
    assert rendered["capacity_points"] == [(0.0, 6.0), (1.0, 3.0)]


def test_labels_are_html_escaped():
    svg = step_line_svg([(0.0, 1.0)], title="<script>alert(1)</script>")
    assert "<script>" not in svg
    assert "&lt;script&gt;" in svg
