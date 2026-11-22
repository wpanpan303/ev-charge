"""B：统一策略接口（第8章 `schedule(snapshot) -> plan`）。

手册第8章把策略定义成一个纯函数：``schedule(snapshot) -> plan``，输入是公开快照，
输出是每个会话的 kW。第20章又把"统一策略接口"列为 B 的必交物。

之前四个策略各自叫 ``schedule_edf`` / ``schedule_equal_share`` / ``schedule_rolling_lp``
/ ``schedule_unconstrained``，参数也不一致（LP 还多 3 个），只能靠联调驱动里的
字典分发——这不满足"统一接口"。本模块提供唯一入口，同时**保留原函数名**，
已有测试和调用方不受影响。

用法：

    from src.algorithms import schedule, STRATEGY_NAMES
    plan = schedule("edf", public_snapshot)          # 直接吃 PublicSnapshot
    plan = schedule("rolling_lp", view, on_fallback=log.append)

信息边界：``schedule`` 只接受公开快照（或等价的策略视图），不接受私有事件、
未来拔枪或``next_decision_time()``。
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from src.algorithms.adapter import to_algorithm_view
from src.algorithms.edf import schedule_edf
from src.algorithms.equal_share import schedule_equal_share
from src.algorithms.rolling_lp import schedule_rolling_lp
from src.algorithms.unconstrained import schedule_unconstrained


# 顺序即注册表顺序；asap 是离线参考，不参与受限策略比较。
STRATEGIES: dict[str, Callable[..., dict[str, float]]] = {
    "equal_share": schedule_equal_share,
    "edf": schedule_edf,
    "rolling_lp": schedule_rolling_lp,
    "asap": schedule_unconstrained,
}

STRATEGY_NAMES: tuple[str, ...] = tuple(STRATEGIES)

# 需要站级容量约束的策略；asap 明确是无约束参考（第10章）。
RESTRICTED_STRATEGIES: tuple[str, ...] = ("equal_share", "edf", "rolling_lp")

# 接受额外关键字参数的策略，其余策略传 options 视为调用错误。
_ACCEPTS_OPTIONS = {"rolling_lp"}


def _as_view(snapshot: Any) -> dict[str, Any]:
    """把 PublicSnapshot / 白名单字典 / 已是策略视图的字典统一成策略视图。"""
    if hasattr(snapshot, "to_dict"):
        return to_algorithm_view(snapshot)

    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot 必须是 PublicSnapshot 或其白名单字典")

    vehicles = snapshot.get("vehicles") or []
    # 已经是策略视图：车辆带 id 而不是 session_id/state。
    if vehicles and all("id" in vehicle for vehicle in vehicles):
        return dict(snapshot)

    return to_algorithm_view(dict(snapshot))


def schedule(strategy_name: str, snapshot: Any, **options: Any) -> dict[str, float]:
    """第8章统一入口：返回 ``session_id -> kW``，未列出的车辆视为 0。"""
    if strategy_name not in STRATEGIES:
        raise ValueError(
            f"未知策略：{strategy_name!r}；可选 {', '.join(STRATEGY_NAMES)}")

    if options and strategy_name not in _ACCEPTS_OPTIONS:
        raise TypeError(
            f"策略 {strategy_name} 不接受额外参数：{sorted(options)}")

    view = _as_view(snapshot)
    plan = STRATEGIES[strategy_name](view, **options)

    if not isinstance(plan, dict):
        raise ValueError(f"策略 {strategy_name} 没有返回字典")
    return plan


def requires_site_cap(strategy_name: str) -> bool:
    """asap 是明确的无约束参考，其余策略必须受站级容量约束。"""
    if strategy_name not in STRATEGIES:
        raise ValueError(f"未知策略：{strategy_name!r}")
    return strategy_name in RESTRICTED_STRATEGIES
