"""断云接管的闭环测试（第15章 / G3 闸门）。

断言的是"可靠性行为正确"，不是算法优劣：
- 断网期间必须由本地受限 EDF 持续接管，且仍由驱动唯一提交；
- 恢复后必须先进入 RESYNC，只接受新快照的计划，断网期间的旧计划被拒绝；
- 断云全过程不得超容量、电量不得跳变或重复累计。
"""
import json

import pytest

from src.edge.integration import load_case, run_once

OUTAGE = ("2019-05-01T09:05:00Z", "2019-05-01T09:35:00Z")


@pytest.fixture(scope="module")
def case_and_raw():
    return load_case()


def test_outage_hands_over_to_local_edf_and_recovers(tmp_path, case_and_raw):
    case, raw = case_and_raw

    summary = run_once(
        "edf", case=case, raw=raw, run_id="t_outage_edf", output_root=tmp_path,
        outage=OUTAGE, stale_plan_probe=True)

    scenario = summary["scenario"]
    metrics = summary["metrics"]

    # 断网期间确实有本地计划，且恢复后回到云端
    assert scenario["local_plan_count"] > 0
    assert scenario["cloud_plan_count"] > 0
    transitions = [(row["from"], row["to"]) for row in scenario["link_log"]]
    assert transitions[0] == ("CLOUD", "FALLBACK")
    assert ("FALLBACK", "RESYNC") in transitions

    # 旧计划探针必须被拒绝，且不推进网关版本
    probes = scenario["stale_plan_probes"]
    assert len(probes) == 1
    assert probes[0]["status"] == "REJECTED"
    assert "newer" in probes[0]["reason"].lower()

    # 本地接管用的是受限EDF，所以仍然服务满7kWh，且不超限
    assert metrics["total_delivered_kwh"] == pytest.approx(7.0, abs=1e-9)
    assert metrics["peak_power_kw"] <= 6.0 + 1e-9
    assert metrics["limit_exceedance_hours"] == 0.0
    assert metrics["fallback_count"] > 0

    # 所有不变量通过，包括"电量连续"
    failed = [item["check"] for item in summary["invariants"] if not item["passed"]]
    assert not failed, failed

    # 回执里能区分云端受理与本地接管
    acks = [json.loads(line) for line in
            (tmp_path / "t_outage_edf" / "acks.jsonl").read_text(encoding="utf-8").splitlines()
            if line]
    sources = {ack["source"] for ack in acks}
    assert "edge_fallback" in sources
    assert "cloud" in sources
    assert all(ack["status"] in {"ACCEPTED", "ACCEPTED_CLIPPED", "LOCAL_ACCEPTED"}
               for ack in acks)

    # 链路事件落盘，可供报告引用
    link_events = [json.loads(line) for line in
                   (tmp_path / "t_outage_edf" / "link_events.jsonl")
                   .read_text(encoding="utf-8").splitlines() if line]
    assert link_events == scenario["link_log"]


def test_outage_does_not_change_total_energy_vs_no_outage(tmp_path, case_and_raw):
    case, raw = case_and_raw

    baseline = run_once("edf", case=case, raw=raw, run_id="t_no_outage",
                        output_root=tmp_path)
    outage = run_once("edf", case=case, raw=raw, run_id="t_with_outage",
                      output_root=tmp_path, outage=OUTAGE)

    # 本地受限EDF与云端EDF同规则，所以断云前后总量一致、时段功率一致
    assert (outage["metrics"]["total_delivered_kwh"]
            == pytest.approx(baseline["metrics"]["total_delivered_kwh"], abs=1e-9))
    assert [interval["power_kw"] for interval in _trace(tmp_path / "t_with_outage")] \
        == [interval["power_kw"] for interval in _trace(tmp_path / "t_no_outage")]


def test_equal_share_improves_when_local_edf_takes_over(tmp_path, case_and_raw):
    case, raw = case_and_raw

    pure = run_once("equal_share", case=case, raw=raw, run_id="t_pure_equal",
                    output_root=tmp_path)
    with_outage = run_once("equal_share", case=case, raw=raw, run_id="t_equal_outage",
                           output_root=tmp_path, outage=OUTAGE)

    # 均分在截止时间上会缺电；断云期间改由本地EDF接管，缺电应当减少。
    assert with_outage["metrics"]["total_unmet_kwh"] < pure["metrics"]["total_unmet_kwh"]
    assert with_outage["metrics"]["total_delivered_kwh"] > pure["metrics"]["total_delivered_kwh"]


def test_no_outage_run_reports_no_link_events(tmp_path, case_and_raw):
    case, raw = case_and_raw

    summary = run_once("edf", case=case, raw=raw, run_id="t_no_link",
                       output_root=tmp_path)

    assert summary["scenario"]["cloud_outage"] is None
    assert summary["scenario"]["link_log"] == []
    assert summary["scenario"]["local_plan_count"] == 0
    assert all(item["passed"] for item in summary["invariants"])


def _trace(run_dir):
    return [json.loads(line) for line in
            (run_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line]
