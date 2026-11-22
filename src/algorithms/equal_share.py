"""B：受限水位均分。

把站点容量平均分给**当前有资格受电**的车辆；某车达到单桩上限后，把剩余额度
继续均分给其余车辆，直到容量用尽或所有车辆都到上限。

资格规则与 ``edf.py`` 完全一致（第10章"所有策略共用设备上限、完成截断与输入
可见性"）：无有效需求（WAITING）、目标已满足（TARGET_MET）、已拔枪
（DISCONNECTED）以及剩余需求为 0 的车辆功率必须为 0，既不参与分配，也
不能把份额"存起来"让别人少分。

修复记录：旧版本没有过滤资格，会把容量均分给等待需求或已完成的车辆，
A 的 ``apply_validated_plan`` 会因此整单拒绝（"等待需求或目标已满足的车辆
不能受电"）。此处按第12章伪代码"若没有有效待充会话：全部功率置0"补齐。
"""
from __future__ import annotations

from typing import Any, Mapping


INELIGIBLE_STATUSES = frozenset({"WAITING", "TARGET_MET", "DISCONNECTED"})


def _is_eligible(vehicle: Mapping[str, Any]) -> bool:
    """缺省字段视为可受电，保持与既有手算测试一致。"""
    status = str(vehicle.get("status", "CHARGING")).upper()

    if status in INELIGIBLE_STATUSES:
        return False

    remaining_kwh = vehicle.get("remaining_kwh")

    if remaining_kwh is not None and float(remaining_kwh) <= 0.0:
        return False

    return max(0.0, float(vehicle.get("max_power_kw", 6.0))) > 0.0


def schedule_equal_share(snapshot: Mapping[str, Any]) -> dict[str, float]:
    """返回 ``session_id -> kW`` 的完整映射；未列出的车辆由网关/A 视为 0。"""
    capacity = max(0.0, float(snapshot.get("capacity_kw", 0.0)))
    vehicles = snapshot.get("vehicles", [])

    if not vehicles:
        return {}

    plan: dict[str, float] = {}
    max_powers: dict[str, float] = {}

    for vehicle in vehicles:
        vehicle_id = vehicle["id"]
        plan[vehicle_id] = 0.0
        if _is_eligible(vehicle):
            max_powers[vehicle_id] = max(0.0, float(vehicle.get("max_power_kw", 6.0)))

    pending = list(max_powers)
    remaining_capacity = capacity
    tolerance = 1e-9

    while pending and remaining_capacity > tolerance:
        share = remaining_capacity / len(pending)

        capped = [
            vehicle_id
            for vehicle_id in pending
            if max_powers[vehicle_id] <= share + tolerance
        ]

        if not capped:
            for vehicle_id in pending:
                plan[vehicle_id] = share

            remaining_capacity = 0.0
            break

        for vehicle_id in capped:
            allocated_power = max_powers[vehicle_id]
            plan[vehicle_id] = allocated_power
            remaining_capacity -= allocated_power
            pending.remove(vehicle_id)

    return {
        vehicle_id: round(power, 6)
        for vehicle_id, power in plan.items()
    }


def schedule(snapshot):
    """C 云端调用约定：``src.algorithms.equal_share.schedule(PublicSnapshot)``。"""
    from src.algorithms.adapter import as_strategy_view

    return schedule_equal_share(as_strategy_view(snapshot))
