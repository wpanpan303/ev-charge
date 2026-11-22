"""B：无约束即插即充（ASAP）—— 只作离线需求参考，不是受限策略。

第10章的定义："对每辆已确认需求的车辆给设备上限，**不施加站级容量**；标记为可能超限参考。"
所以每辆有剩余需求的车辆直接拿单车模型上限 ``max_power_kw``，由设备在目标完成时刻截断。

修复记录：旧实现写的是 ``min(max_power_kw, remaining_kwh)``，把"剩余电量"当成"允许功率"，
量纲不对——两车各 6kW 上限的手算例子里它只给出 2kW 和 4kW（合计 6kW），
而手册明确该例 ASAP 初始总功率应为 **12kW**。这会让"削峰比例"的参考基线偏低，
所以按第10章改正。

注意：本策略只能配合 ``enforce_site_cap=False`` 使用，且结果必须标明
"可能超限的参考曲线"，不能当作满足站级容量的方案。
"""
from __future__ import annotations

from typing import Any, Mapping


INELIGIBLE_STATUSES = frozenset({"WAITING", "TARGET_MET", "DISCONNECTED"})


def _can_charge(vehicle: Mapping[str, Any]) -> bool:
    if str(vehicle.get("status", "CHARGING")).upper() in INELIGIBLE_STATUSES:
        return False
    remaining = vehicle.get("remaining_kwh")
    if remaining is not None and float(remaining) <= 0.0:
        return False
    return max(0.0, float(vehicle.get("max_power_kw", 6.0))) > 0.0


def schedule_unconstrained(snapshot: Mapping[str, Any]) -> dict[str, float]:
    """"能充多快充多快"：有需求的车辆直接给单车上限，不看站级容量。"""
    plan: dict[str, float] = {}
    for vehicle in snapshot.get("vehicles", []):
        vehicle_id = vehicle["id"]
        if _can_charge(vehicle):
            plan[vehicle_id] = round(max(0.0, float(vehicle.get("max_power_kw", 6.0))), 6)
        else:
            plan[vehicle_id] = 0.0
    return plan
