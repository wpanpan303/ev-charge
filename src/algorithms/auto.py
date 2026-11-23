"""B：自适应策略选择——按"容量紧张度 ρ"在 EDF 与两阶段 LP 之间切换。

为什么需要它
------------
28 天 × 60 kW 的实测（84 次运行）说明三策略各有胜场：

- 容量充足时三者结果**完全相同**（有 4 天完全相同；147 kW 档三者都是 95.3%）→ 用 LP 是白花算力；
- 容量紧张时 LP 才划算（18 个紧张日里缺电少 99.9 kWh，占全部收益的 99%）；
- 中间地带 LP 只多 +0.4 个百分点，不值得 3–5 倍求解时间。

所以"永远用 LP"和"永远用 EDF"都不是最优，按紧张度选才合理。

ρ 的定义与信息边界
------------------
    ρ = 站点容量 / 需求上限

需求上限默认取**当前在站、仍可充电车辆的单车功率上限之和**——只用公开快照里的
``capacity_kw`` 与 ``vehicles[].max_power_kw``，不读未来到达、不读私有事件，
符合第5章"不得使用未来信息"。

也可以用配置的**参考峰值**（开发集或前一日的 ASAP 峰值）代替分母：那是离线统计量，
不是实时未来信息；报告中需写明来源。给了参考峰值时，ρ 变成"当天的容量/需求比"，
与第18章"容量档位 = 参考峰值 × 比例"的口径一致。

阈值来源
--------
``tight=0.6``：ρ<0.6 的日子对应我们实测的"紧张日"，LP 缺电少 6.8%；
``slack=0.9``：ρ≥0.9 时容量足够，三者结果趋同；
两者之间选 EDF（LP 收益 +0.4pp，不值得 13 ms/次）。
阈值是经验值，可用 ``--strategies auto`` 的批量实验重新标定。
"""
from __future__ import annotations

from typing import Any, Mapping

from src.algorithms.edf import schedule_edf
from src.algorithms.rolling_lp import schedule_rolling_lp


# 与其它策略一致的"不可调度"状态（等待申报、已达标、已断开）
INELIGIBLE_STATUSES = frozenset({"WAITING", "TARGET_MET", "DISCONNECTED"})

DEFAULT_SLACK = 0.9
DEFAULT_TIGHT = 0.6

# ρ 落在中间区间时选的策略；LP 只多 +0.4pp，不值得 3–5 倍耗时
MIDDLE_STRATEGY = "edf"
TIGHT_STRATEGY = "rolling_lp"


def _eligible(vehicle: Mapping[str, Any]) -> bool:
    if str(vehicle.get("status", "CHARGING")).upper() in INELIGIBLE_STATUSES:
        return False
    remaining = vehicle.get("remaining_kwh")
    if remaining is not None and float(remaining) <= 0.0:
        return False
    return max(0.0, float(vehicle.get("max_power_kw", 0.0))) > 0.0


def demand_ceiling_kw(view: Mapping[str, Any]) -> float:
    """当前可充电车辆的单车功率上限之和（需求上限，不看未来）。"""
    return sum(max(0.0, float(vehicle.get("max_power_kw", 0.0)))
               for vehicle in view.get("vehicles") or [] if _eligible(vehicle))


def tension_ratio(view: Mapping[str, Any],
                 reference_peak_kw: float | None = None) -> float:
    """ρ = 容量 / 需求上限。分母为 0 时返回 ``inf``（视为极宽松）。"""
    capacity = float(view.get("capacity_kw") or 0.0)
    denominator = float(reference_peak_kw) if reference_peak_kw else demand_ceiling_kw(view)
    if denominator <= 0.0:
        return float("inf")
    return capacity / denominator


def select_strategy(view: Mapping[str, Any], *,
                    reference_peak_kw: float | None = None,
                    slack: float = DEFAULT_SLACK,
                    tight: float = DEFAULT_TIGHT) -> str:
    """按 ρ 选策略：ρ<tight → LP；其余 → EDF（含中间区间）。"""
    for name, value in (("slack", slack), ("tight", tight)):
        if not 0.0 < float(value) <= 10.0:
            raise ValueError(f"{name} 必须是 (0, 10] 内的正数，收到 {value!r}")
    if float(tight) > float(slack):
        raise ValueError("tight 不能大于 slack")

    ratio = tension_ratio(view, reference_peak_kw)
    return TIGHT_STRATEGY if ratio < float(tight) else MIDDLE_STRATEGY


def schedule_auto(view: Mapping[str, Any], *, reference_peak_kw: float | None = None,
                  slack: float = DEFAULT_SLACK, tight: float = DEFAULT_TIGHT,
                  last_strategy: str | None = None, **options: Any) -> dict[str, float]:
    """自适应入口：先选策略再调用它，返回与其它策略相同的 ``session_id -> kW``。

    ``last_strategy`` 仅用于回填报告；切换本身不做滞回，避免状态耦合。
    """
    name = select_strategy(view, reference_peak_kw=reference_peak_kw,
                           slack=slack, tight=tight)
    if name == TIGHT_STRATEGY:
        plan = schedule_rolling_lp(view, **options)
    else:
        if options:
            raise TypeError(f"EDF 不接受额外参数：{sorted(options)}")
        plan = schedule_edf(view)
    return plan


# C 的调用约定：src.algorithms.auto.schedule(PublicSnapshot)
def schedule(snapshot: Any, **options: Any) -> dict[str, float]:
    """模块级入口，接受 PublicSnapshot；内部投影成策略视图后再决策。"""
    from src.algorithms.adapter import as_strategy_view

    return schedule_auto(as_strategy_view(snapshot), **options)
