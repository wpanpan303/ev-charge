"""B 的页面组件测试（第14章：满足率卡片 + 策略比较图）。

纯逻辑部分不依赖 streamlit；渲染层用假的 st 对象验证调用，避免测试强依赖 Streamlit 运行时。
"""
import json

import pytest

from ui import components_b


METRICS = {
    "satisfaction_percent": 92.301931,
    "completion_percent": 80.0,
    "total_unmet_kwh": 50.216814,
    "peak_reduction_percent": 61.038961,
    "peak_power_kw": 60.0,
    "total_delivered_kwh": 602.113185,
    "total_target_kwh": 652.33,
    "cohort_filtered_out_count": 0,
}


def test_cards_cover_the_four_required_numbers():
    cards = components_b.satisfaction_cards(METRICS)
    labels = [card["label"] for card in cards]

    assert "需求满足率" in labels
    assert "完成率" in labels
    assert "总缺电量" in labels
    assert "削峰比例" in labels


def test_card_units_and_rounding():
    cards = {card["source_key"]: card for card in components_b.satisfaction_cards(METRICS)}

    assert cards["satisfaction_percent"]["unit"] == "%"
    assert cards["satisfaction_percent"]["value"] == pytest.approx(92.3)
    assert cards["total_unmet_kwh"]["unit"] == "kWh"
    assert cards["total_unmet_kwh"]["value"] == pytest.approx(50.217)


def test_missing_metrics_produce_no_fake_zero_card():
    cards = components_b.satisfaction_cards({"satisfaction_percent": 100.0})

    assert [card["source_key"] for card in cards] == ["satisfaction_percent"]


def test_caption_carries_units_strategy_capacity_and_scope():
    text = components_b.caption(METRICS, {
        "strategy": "rolling_lp",
        "capacity_kw": 60,
        "data_mode": "real",
        "window": {"window_start_utc": "2019-05-01T07:11:00Z",
                   "run_end_utc": "2019-05-02T02:49:07Z"},
        "cohort": {"source": "window_arrivals", "size": 30},
    })

    assert "kWh" in text
    assert "rolling_lp" in text
    assert "60 kW" in text
    assert "2019-05-01T07:11:00Z" in text
    assert "冻结队列 30" in text


def test_fixture_runs_are_labelled_not_extrapolatable():
    text = components_b.caption(METRICS, {"data_mode": "fixture"})
    assert "不可外推" in text


def comparison_rows():
    return [
        {"run_id": "a", "strategy": "edf", "capacity_kw": 60.0,
         "satisfaction_percent": 87.009544, "completion_percent": 85.71,
         "total_unmet_kwh": 84.74, "peak_reduction_percent": 61.04},
        {"run_id": "b", "strategy": "rolling_lp", "capacity_kw": 60.0,
         "satisfaction_percent": 92.301931, "completion_percent": 80.0,
         "total_unmet_kwh": 50.22, "peak_reduction_percent": 61.04},
        {"run_id": "c", "strategy": "edf", "capacity_kw": 126.0,
         "satisfaction_percent": 95.775272, "completion_percent": 97.14,
         "total_unmet_kwh": 27.56, "peak_reduction_percent": 18.18},
    ]


def test_comparison_svg_groups_by_capacity_and_strategy():
    svg = components_b.comparison_svg(comparison_rows())

    assert svg.startswith("<svg")
    assert svg.rstrip().endswith("</svg>")
    assert "60 kW" in svg and "126 kW" in svg
    assert "edf" in svg and "rolling_lp" in svg
    assert "92.3" in svg and "87.0" in svg


def test_comparison_svg_handles_empty_rows():
    svg = components_b.comparison_svg([])
    assert "没有可比较的 run" in svg


class FakeStreamlit:
    """最小假 st：记录调用，验证渲染层不崩。"""

    def __init__(self):
        self.metrics_calls = []
        self.captions = []
        self.markdowns = []
        self.infos = []

    def columns(self, count):
        return [self for _ in range(count)]

    def metric(self, label, value, help=None):
        self.metrics_calls.append((label, value, help))

    def caption(self, text):
        self.captions.append(text)

    def markdown(self, text, unsafe_allow_html=False):
        self.markdowns.append((text, unsafe_allow_html))

    def info(self, text):
        self.infos.append(text)


def test_render_satisfaction_cards_uses_metric_widgets():
    fake = FakeStreamlit()
    cards = components_b.render_satisfaction_cards(METRICS, {"strategy": "edf"}, st=fake)

    assert len(fake.metrics_calls) == len(cards) >= 4
    label, value, _help = fake.metrics_calls[0]
    assert label == "需求满足率"
    assert value.endswith("%")
    assert fake.captions and "edf" in fake.captions[0]


def test_render_comparison_chart_inlines_svg():
    fake = FakeStreamlit()
    svg = components_b.render_comparison_chart(comparison_rows(), st=fake)

    assert svg.startswith("<svg")
    assert fake.markdowns and fake.markdowns[0][1] is True
    assert "<svg" in fake.markdowns[0][0]


def test_load_metrics_reads_record_package(tmp_path):
    run_dir = tmp_path / "run-1"
    run_dir.mkdir()
    (run_dir / "metrics.json").write_text(json.dumps(METRICS), encoding="utf-8")

    assert components_b.load_metrics(run_dir)["satisfaction_percent"] == pytest.approx(92.301931)


def test_load_metrics_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        components_b.load_metrics(tmp_path / "nope")
