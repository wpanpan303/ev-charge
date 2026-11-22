"""第10章两车手算例子的回归测试（B 第一批回交清单第2项"算法手算"）。

手册第10章的算例：09:00 两车接入，站级容量 6kW，每车上限 6kW。

| 车辆 | 目标 | 申报/实际离站 |
| --- | --- | --- |
| A | 2 kWh | 09:30 |
| B | 4 kWh | 11:00 |

手册给的结论：
- 均分：前半小时各 3kW，A 只获得 1.5kWh，离站缺 0.5kWh；总交付 5.5kWh，
  电量满足率 91.67%，会话完成率 50%；
- 一种可行 LP 计划：09:00–09:30 A=4kW、B=2kW；09:30–10:00 B=6kW，
  两车都完成，峰值仍 6kW；
- EDF 在此例也能使两车完成；
- 无约束 ASAP 初始总功率 12kW，只用来展示容量压力。

本测试用真实闭环（A 引擎 + B 策略 + 网关）复现这些数字，而不是另写一套算法模拟。
"""
import pytest

from src.edge.integration import load_case, run_once

CASE_FILE = "two_cars_case.json"


@pytest.fixture(scope="module")
def two_cars():
    return load_case(case_file=CASE_FILE)


def run(strategy, tmp_path, two_cars, run_id):
    case, raw = two_cars
    return run_once(strategy, case=case, raw=raw, run_id=run_id,
                    output_root=tmp_path, case_file=CASE_FILE)


def test_equal_share_reproduces_manual_numbers(tmp_path, two_cars):
    summary = run("equal_share", tmp_path, two_cars, "two_equal")
    metrics = summary["metrics"]

    assert metrics["total_target_kwh"] == pytest.approx(6.0)
    assert metrics["total_delivered_kwh"] == pytest.approx(5.5, abs=1e-9)
    assert metrics["total_unmet_kwh"] == pytest.approx(0.5, abs=1e-9)
    assert metrics["satisfaction_percent"] == pytest.approx(91.6666667, abs=1e-4)
    assert metrics["completion_percent"] == pytest.approx(50.0, abs=1e-6)
    assert metrics["peak_power_kw"] == pytest.approx(6.0)

    # 缺电全部落在 A 车（B 车被均分"顺带"喂满）
    delivered = {row["session_id"]: row["delivered_energy_kwh"]
                 for row in summary["sessions"]}
    assert delivered["manual_A"] == pytest.approx(1.5, abs=1e-9)
    assert delivered["manual_B"] == pytest.approx(4.0, abs=1e-9)


def test_edf_completes_both_cars(tmp_path, two_cars):
    summary = run("edf", tmp_path, two_cars, "two_edf")
    metrics = summary["metrics"]

    assert metrics["total_delivered_kwh"] == pytest.approx(6.0, abs=1e-9)
    assert metrics["total_unmet_kwh"] == 0.0
    assert metrics["completion_percent"] == 100.0
    assert metrics["peak_power_kw"] == pytest.approx(6.0)
    assert all(item["passed"] for item in summary["invariants"])


def test_rolling_lp_completes_both_cars(tmp_path, two_cars):
    summary = run("rolling_lp", tmp_path, two_cars, "two_lp")
    metrics = summary["metrics"]

    # ε=1e-6kWh 的两阶段容差会让总量少一个微瓦时，按 1e-5 断言。
    assert metrics["total_delivered_kwh"] == pytest.approx(6.0, abs=1e-5)
    assert metrics["total_unmet_kwh"] == 0.0
    assert metrics["completion_percent"] == 100.0
    assert metrics["peak_power_kw"] == pytest.approx(6.0)
    assert summary["metrics"]["fallback_count"] == 0
    assert all(item["passed"] for item in summary["invariants"])


def test_asap_reference_exceeds_site_capacity(tmp_path, two_cars):
    """无约束即插即充：两车各 6kW → 12kW，仅为需求参考，不是受限方案。"""
    summary = run("asap", tmp_path, two_cars, "two_asap")
    metrics = summary["metrics"]

    assert metrics["peak_power_kw"] == pytest.approx(12.0)
    assert metrics["limit_exceedance_hours"] > 0.0
    # 参考模式下不得因为"超容量"被判为不变量失败
    capacity_check = next(item for item in summary["invariants"]
                          if "站级容量" in item["check"])
    assert capacity_check["passed"] is True
    assert "参考" in capacity_check["detail"]


def test_restricted_strategies_never_exceed_capacity(tmp_path, two_cars):
    for strategy in ("equal_share", "edf", "rolling_lp"):
        summary = run(strategy, tmp_path, two_cars, f"two_cap_{strategy}")
        assert summary["metrics"]["limit_exceedance_hours"] == 0.0
        passed = all(item["passed"] for item in summary["invariants"])
        assert passed, [item for item in summary["invariants"] if not item["passed"]]
