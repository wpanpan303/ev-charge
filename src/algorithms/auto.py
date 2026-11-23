"""B：自适应策略选择——按"容量紧张度 ρ"在 EDF 与两阶段 LP 之间切换。

为什么需要它
------------
28 天 × 60 kW 的实测（84 次运行）说明三策略各有胜场：

- 容量充足时三者结果**完全相同**（147 kW 档三者都是 95.3%；28 天里有 4 天完全相同）→ 用 LP 白花算力；
- 容量紧张时 LP 才划算（18 个紧张日缺电少 99.9 kWh，占全部收益的 99%）；
- 中间地带 LP 只多 +0.4 个百分点，不值得 3–5 倍求解时间。

所以"永远用 LP"和"永远用 EDF"都不是最优。

ρ 的定义（v2：需求压力）
-------------------------
    pressure = Σ_i min(max_power_i, remaining_i / hours_left_i)     仅统计有申报离站时间的车
    ρ        = 站点容量 / pressure

为什么用"必要平均功率"而不是"功率上界之和"：

1. v1 用 `Σ max_power`，早间只有 2–3 辆车时 ρ 高达 4 以上，整天判为宽松——
   而当天峰值时 ρ 只有 0.29–0.43，本该判紧张。实测阈值命中率仅 68%。
2. `remaining / hours_left` 才是"要按期充完，平均每小时需要多少功率"，
   与"容量够不够"直接可比；ρ=1 恰好是"平均刚好够"的分界。
3. 用 `min(·, max_power)` 封顶：单车再怎么缺电也只能拿 max_power，
   不封顶会被"5 分钟后到期"的样本引爆（离线诊断里出现过 12000 kW 的假值）。

信息边界：`remaining_kwh`、`steps_left`、`max_power_kw` 都是公开快照字段，
不读未来到达、不读私有事件、不调用 `next_decision_time()`（第5章）。

阈值与两种口径的实测对比（28 天 @60 kW，84 次对照运行）
----------------------------------------------------------
默认 **ceiling 口径**（分母 = Σ 单车上限）：``tight=0.6`` → LP，其余 → EDF。

| 方案 | 满足率均值 | 总缺电 | 抓住 LP 收益 | 平均遗憾 |
| --- | --- | --- | --- | --- |
| EDF | 84.615% | 1819.9 kWh | 0% | — |
| 两阶段 LP | 85.211% | 1719.2 kWh | 100% | — |
| **ceiling@0.6（默认）** | **85.082%** | **1737.1 kWh** | **82.3%** | **0.358 pp** |
| pressure@1.0 | 84.798% | 1783.6 kWh | 36.0% | 0.636 pp |
| pressure@2.2 | 85.070% | 1738.3 kWh | 81.0% | 0.366 pp |

结论：**"需求压力"口径在标定阈值（2.2）后与"功率上界"口径基本等价**（81.0% vs 82.3%），
因为 pressure ≤ ceiling 且两者高度相关，区别只是尺度。
因此默认保留 ceiling 口径——它不依赖申报离站时间，申报缺失时更鲁棒，且只有一个超参。
pressure 作为可选（``tension_mode="pressure"``，建议 ``tight=2.2, slack=3.5``）保留。
"""
from __future__ import annotations

from typing import Any, Mapping

from src.algorithms.edf import schedule_edf
from src.algorithms.rolling_lp import schedule_rolling_lp


INELIGIBLE_STATUSES = frozenset({"WAITING", "TARGET_MET", "DISCONNECTED"})

DEFAULT_SLACK = 0.9
DEFAULT_TIGHT = 0.6
DEFAULT_TENSION_MODE = "ceiling"

MIDDLE_STRATEGY = "edf"
TIGHT_STRATEGY = "rolling_lp"

# 快照里没有 control_period_seconds 时的兜底（手册默认 300 秒）
DEFAULT_PERIOD_SECONDS = 300


def _eligible(vehicle: Mapping[str, Any]) -> bool:
    if str(vehicle.get("status", "CHARGING")).upper() in INELIGIBLE_STATUSES:
        return False
    remaining = vehicle.get("remaining_kwh")
    if remaining is not None and float(remaining) <= 0.0:
        return False
    return max(0.0, float(vehicle.get("max_power_kw", 0.0))) > 0.0


def demand_ceiling_kw(view: Mapping[str, Any]) -> float:
    """当前可充电车辆的单车功率上限之和（v1 口径，用于对照）。"""
    return sum(max(0.0, float(vehicle.get("max_power_kw", 0.0)))
               for vehicle in view.get("vehicles") or [] if _eligible(vehicle))


def demand_pressure_kw(view: Mapping[str, Any]) -> float:
    """必要平均功率之和：Σ min(单车上限, 剩余电量 / 距离站时长)。

    没有离站时间或剩余电量为 0 的车不计入。
    """
    period = view.get("control_period_seconds") or DEFAULT_PERIOD_SECONDS
    period_hours = float(period) / 3600.0
    total = 0.0
    for vehicle in view.get("vehicles") or []:
        if not _eligible(vehicle):
            continue
        steps_left = vehicle.get("steps_left")
        try:
            steps = float(steps_left)
        except (TypeError, ValueError):
            continue
        hours = max(steps * period_hours, period_hours)      # 至少一个控制周期
        remaining = max(0.0, float(vehicle.get("remaining_kwh") or 0.0))
        needed = remaining / hours
        cap = max(0.0, float(vehicle.get("max_power_kw", 0.0)))
        total += min(cap, needed)
    return total


def tension_ratio(view: Mapping[str, Any],
                  reference_peak_kw: float | None = None,
                  mode: str = DEFAULT_TENSION_MODE) -> float:
    """ρ = 容量 / 分母。分母为 0 时返回 ``inf``（视为极宽松）。"""
    capacity = float(view.get("capacity_kw") or 0.0)
    if reference_peak_kw:
        denominator = float(reference_peak_kw)
    elif str(mode) == "ceiling":
        denominator = demand_ceiling_kw(view)
    else:
        denominator = demand_pressure_kw(view)
        if denominator <= 0.0:
            # 没有任何离站时间信息时退回功率上界口径
            denominator = demand_ceiling_kw(view)
    if denominator <= 0.0:
        return float("inf")
    return capacity / denominator


def select_strategy(view: Mapping[str, Any], *,
                    reference_peak_kw: float | None = None,
                    slack: float = DEFAULT_SLACK,
                    tight: float = DEFAULT_TIGHT,
                    mode: str = DEFAULT_TENSION_MODE) -> str:
    """按 ρ 选策略：ρ<tight → LP；其余 → EDF（含中间区间）。"""
    for name, value in (("slack", slack), ("tight", tight)):
        if not 0.0 < float(value) <= 10.0:
            raise ValueError(f"{name} 必须是 (0, 10] 内的正数，收到 {value!r}")
    if float(tight) > float(slack):
        raise ValueError("tight 不能大于 slack")

    ratio = tension_ratio(view, reference_peak_kw, mode)
    return TIGHT_STRATEGY if ratio < float(tight) else MIDDLE_STRATEGY


def schedule_auto(view: Mapping[str, Any], *, reference_peak_kw: float | None = None,
                  slack: float = DEFAULT_SLACK, tight: float = DEFAULT_TIGHT,
                  tension_mode: str = DEFAULT_TENSION_MODE,
                  **options: Any) -> dict[str, float]:
    """自适应入口：先选策略再调用它，返回 ``session_id -> kW``。"""
    name = select_strategy(view, reference_peak_kw=reference_peak_kw,
                           slack=slack, tight=tight, mode=tension_mode)
    if name == TIGHT_STRATEGY:
        return schedule_rolling_lp(view, **options)
    if options:
        raise TypeError(f"EDF 不接受额外参数：{sorted(options)}")
    return schedule_edf(view)


# C 的调用约定：src.algorithms.auto.schedule(PublicSnapshot)
def schedule(snapshot: Any, **options: Any) -> dict[str, float]:
    """模块级入口，接受 PublicSnapshot；内部投影成策略视图后再决策。"""
    from src.algorithms.adapter import as_strategy_view

    return schedule_auto(as_strategy_view(snapshot), **options)
