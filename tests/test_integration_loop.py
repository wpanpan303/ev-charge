"""端到端闭环测试：A 设备引擎 + B 策略与网关，跑完人工三车场景。

这里断言的是"闭环正确性"，不是算法优劣：
- manual 必须复现 A 的人工验收数值（2/4/1 kWh、总7 kWh、峰值6 kW）；
- 三种受限策略都不得超容量、不得给无需求车辆供电、plan_version 必须递增；
- 均分在这个截止时间偏紧的场景会缺电（正是要写进报告的现象）。
"""
import json

import pytest

from src.edge.integration import load_case, run_once


@pytest.fixture(scope="module")
def case_and_raw():
    return load_case()


def test_manual_reference_reproduces_a_acceptance(tmp_path, case_and_raw):
    case, raw = case_and_raw

    summary = run_once("manual", case=case, raw=raw, run_id="t_manual",
                       output_root=tmp_path)

    delivered = {row["session_id"]: row["delivered_energy_kwh"]
                 for row in summary["sessions"]}
    assert delivered["fixture_A"] == pytest.approx(2.0, abs=1e-9)
    assert delivered["fixture_B"] == pytest.approx(4.0, abs=1e-9)
    assert delivered["fixture_C"] == pytest.approx(1.0, abs=1e-9)

    metrics = summary["metrics"]
    assert metrics["total_delivered_kwh"] == pytest.approx(7.0, abs=1e-9)
    assert metrics["peak_power_kw"] == pytest.approx(6.0, abs=1e-9)
    assert metrics["total_unmet_kwh"] == 0.0
    assert all(item["passed"] for item in summary["invariants"])

    # 产物齐全，且回执条数与决策点数一致（每轮一次网关往返）。
    run_dir = tmp_path / "t_manual"
    for name in ("run_config.json", "trace.jsonl", "commands.jsonl", "decisions.jsonl",
                 "execution_reports.jsonl", "acks.jsonl", "sessions.jsonl",
                 "edge_events.jsonl", "summary.json"):
        assert (run_dir / name).exists(), name

    acks = [json.loads(line) for line in
            (run_dir / "acks.jsonl").read_text(encoding="utf-8").splitlines() if line]
    assert len(acks) == summary["cycles"]["count"]
    assert all(ack["status"].startswith("ACCEPTED") for ack in acks)
    assert summary["cycles"]["rejected"] == 0


def test_edf_serves_every_target_within_capacity(tmp_path, case_and_raw):
    case, raw = case_and_raw

    summary = run_once("edf", case=case, raw=raw, run_id="t_edf", output_root=tmp_path)

    metrics = summary["metrics"]
    assert metrics["total_target_kwh"] == pytest.approx(7.0)
    assert metrics["total_delivered_kwh"] == pytest.approx(7.0, abs=1e-9)
    assert metrics["total_unmet_kwh"] == 0.0
    assert metrics["completion_percent"] == 100.0
    assert metrics["peak_power_kw"] <= 6.0 + 1e-9
    assert metrics["limit_exceedance_hours"] == 0.0
    assert all(item["passed"] for item in summary["invariants"])


def test_rolling_lp_serves_every_target_within_capacity(tmp_path, case_and_raw):
    case, raw = case_and_raw

    summary = run_once("rolling_lp", case=case, raw=raw, run_id="t_lp",
                       output_root=tmp_path)

    metrics = summary["metrics"]
    # LP第二阶段允许 Σu 落在 U*+ε(1e-6kWh) 内，总量可能少一个微瓦时；
    # 这是手册规定的容差，不是实现错误，所以断言放到 1e-5。
    assert metrics["total_delivered_kwh"] == pytest.approx(7.0, abs=1e-5)
    assert metrics["total_unmet_kwh"] == 0.0
    assert metrics["peak_power_kw"] <= 6.0 + 1e-9
    assert all(item["passed"] for item in summary["invariants"])


def test_equal_share_misses_deadline_and_reports_unmet(tmp_path, case_and_raw):
    case, raw = case_and_raw

    summary = run_once("equal_share", case=case, raw=raw, run_id="t_equal",
                       output_root=tmp_path)

    metrics = summary["metrics"]
    # 均分不看截止时间：09:00 两车各3kW，09:10 C车接入后各2kW，
    # A 在09:30拔枪时只拿到约1.17kWh，缺约0.83kWh。
    assert metrics["total_delivered_kwh"] == pytest.approx(6.1666667, abs=0.01)
    assert metrics["total_unmet_kwh"] == pytest.approx(0.8333333, abs=0.01)
    assert metrics["completion_percent"] == pytest.approx(66.6666667, abs=0.01)
    assert metrics["peak_power_kw"] <= 6.0 + 1e-9
    # 即使缺电，也不允许超限或给无需求车辆供电。
    assert all(item["passed"] for item in summary["invariants"])


def test_two_strategies_produce_a_comparison_table(tmp_path, case_and_raw):
    from src.edge.integration import compare

    case, raw = case_and_raw
    summaries = [
        run_once(strategy, case=case, raw=raw, run_id=f"t_cmp_{strategy}",
                 output_root=tmp_path)
        for strategy in ("edf", "equal_share")
    ]

    result = compare(summaries, tmp_path)

    assert [row["strategy"] for row in result["rows"]] == ["edf", "equal_share"]
    assert (tmp_path / "comparison.md").exists()
    assert (tmp_path / "comparison.json").exists()
