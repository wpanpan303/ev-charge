"""C 的调用约定：C 会 import src.algorithms.<strategy> 再取模块级 schedule。

C 的 docs/c-integration.md 明确写：
    正式云端调用 B 的 ``src.algorithms.<strategy>.schedule(PublicSnapshot)``
所以这个契约必须有测试钉住，否则合并后 C 会得到
ValueError("B strategy edf has not been supplied")。
"""
import importlib

import pytest

from src.common.schemas import PublicSnapshot, PublicVehicle


def snapshot():
    return PublicSnapshot(
        run_id="c-call-test", snapshot_seq=1, sim_time_utc="2019-05-01T09:00:00Z",
        capacity_kw=6.0, control_period_seconds=300,
        vehicles=(
            PublicVehicle("manual_A", "P1", "2019-05-01T09:00:00Z", 2.0, 0.0,
                          "2019-05-01T09:30:00Z", 6.0, "QUEUED"),
            PublicVehicle("manual_B", "P2", "2019-05-01T09:00:00Z", 4.0, 0.0,
                          "2019-05-01T11:00:00Z", 6.0, "QUEUED"),
        ),
    )


@pytest.mark.parametrize("strategy", ["edf", "equal_share", "rolling_lp"])
def test_module_level_schedule_accepts_public_snapshot(strategy):
    module = importlib.import_module(f"src.algorithms.{strategy}")
    function = getattr(module, "schedule", None)

    assert callable(function), f"{strategy} 模块缺少 C 约定的 schedule 函数"

    plan = function(snapshot())

    assert isinstance(plan, dict)
    assert set(plan) == {"manual_A", "manual_B"}
    assert all(power >= 0.0 for power in plan.values())
    assert sum(plan.values()) <= 6.0 + 1e-9


@pytest.mark.parametrize("strategy", ["edf", "equal_share", "rolling_lp"])
def test_module_level_schedule_also_accepts_plain_dict(strategy):
    module = importlib.import_module(f"src.algorithms.{strategy}")
    assert isinstance(module.schedule(snapshot().to_dict()), dict)


def test_rolling_lp_module_level_schedule_forwards_on_fallback():
    module = importlib.import_module("src.algorithms.rolling_lp")
    reasons = []

    plan = module.schedule(snapshot(), on_fallback=reasons.append)

    assert isinstance(plan, dict)
    assert isinstance(reasons, list)
