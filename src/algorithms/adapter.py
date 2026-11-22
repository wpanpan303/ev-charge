"""B：把 A 的 ``PublicSnapshot`` v1 投影为 B 侧策略视图。

策略函数只读公开快照（第5章）。为了让已完成的均分/EDF/LP 实现与既有测试保持
不变，本模块把 A 的白名单字段映射成策略一直使用的字段名，而不是改动三个策略：

    A 的 PublicSnapshot v1                B 的策略视图
    ---------------------------------------------------------------
    vehicles[].session_id          ->     id / session_id
    vehicles[].state               ->     status
    target_energy_kwh - delivered  ->     remaining_kwh
    vehicles[].requested_departure ->     departure_time
    vehicles[].connection_time_utc ->     connection_time
    (申报离站 - 仿真时刻) / 控制周期 ->    steps_left

约束（第5章信息隔离）：
- 只使用快照里的当前申报离站，绝不读取 ``next_decision_time()``、私有事件队列
  或任何未来拔枪信息；
- 剩余需求一律按"当前累计目标减本次已交付"计算，不读历史 ``kWhDelivered``；
- 目标为空（还没有有效申报）的车辆 ``remaining_kwh = 0``，由策略过滤为 0 功率。
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Mapping


# 与 src/algorithms/edf.py 的 INELIGIBLE_STATUSES 保持一致。
INELIGIBLE_STATUSES = frozenset({"WAITING", "TARGET_MET", "DISCONNECTED"})

# 没有申报离站的车辆按固定规划长度处理，避免 LP 把一个未知期限当成无限长。
DEFAULT_HORIZON_STEPS = 12


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    else:
        raise ValueError(f"时间必须是非空ISO 8601字符串：{value!r}")
    if moment.tzinfo is None:
        raise ValueError("时间必须带时区")
    return moment.astimezone(timezone.utc)


def _finite(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}必须是有限数值，不能是布尔值")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name}必须是有限数值")
    return number


def steps_left(departure_utc: str | None, sim_time_utc: str, period_seconds: int,
               default_steps: int = DEFAULT_HORIZON_STEPS) -> int:
    """申报离站前的剩余控制周期数（向上取整）。

    申报截止已过但车辆仍连接时，按第12章规则把本轮规划截止移到下一控制点，
    因此返回 1 而不是 0；``None`` 表示没有申报离站，用固定规划长度。
    """
    if not departure_utc:
        return max(1, int(default_steps))
    remaining_seconds = (_parse_time(departure_utc) - _parse_time(sim_time_utc)).total_seconds()
    if remaining_seconds <= 0:
        return 1
    return max(1, math.ceil(remaining_seconds / int(period_seconds)))


def to_algorithm_view(snapshot: Any, *,
                      default_horizon_steps: int = DEFAULT_HORIZON_STEPS) -> dict[str, Any]:
    """``snapshot`` 可以是 ``PublicSnapshot`` 或它的 ``to_dict()`` 白名单字典。"""
    data = snapshot.to_dict() if hasattr(snapshot, "to_dict") else dict(snapshot)

    period = data["control_period_seconds"]
    if type(period) is not int or period <= 0:
        raise ValueError("control_period_seconds必须是正整数")
    sim_time_utc = data["sim_time_utc"]
    capacity_kw = _finite(data["capacity_kw"], "capacity_kw")
    if capacity_kw < 0:
        raise ValueError("capacity_kw不能为负")

    vehicles = []
    for vehicle in data["vehicles"]:
        session_id = vehicle["session_id"]
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("session_id必须是非空字符串")

        delivered = _finite(vehicle["delivered_energy_kwh"], "delivered_energy_kwh")
        target = vehicle["target_energy_kwh"]
        if target is None:
            remaining = 0.0
        else:
            remaining = max(_finite(target, "target_energy_kwh") - delivered, 0.0)

        state = str(vehicle["state"]).upper()
        departure = vehicle["requested_departure_utc"]

        vehicles.append({
            "id": session_id,
            "session_id": session_id,
            "station_id": vehicle["station_id"],
            "status": state,
            "remaining_kwh": remaining,
            "max_power_kw": _finite(vehicle["max_power_kw"], "max_power_kw"),
            "departure_time": departure,
            "connection_time": vehicle["connection_time_utc"],
            "steps_left": steps_left(
                departure, sim_time_utc, period, default_horizon_steps),
        })

    return {
        "schema_version": data.get("schema_version", 1),
        "run_id": data.get("run_id"),
        "snapshot_seq": data.get("snapshot_seq"),
        "sim_time_utc": sim_time_utc,
        "capacity_kw": capacity_kw,
        "control_period_seconds": period,
        "vehicles": vehicles,
    }


def eligible_vehicles(view: Mapping[str, Any]) -> list[dict[str, Any]]:
    """可供受电的车辆：有剩余需求、上限为正、状态允许。"""
    result = []
    for vehicle in view["vehicles"]:
        if str(vehicle["status"]).upper() in INELIGIBLE_STATUSES:
            continue
        if float(vehicle["remaining_kwh"]) <= 0.0:
            continue
        if float(vehicle["max_power_kw"]) <= 0.0:
            continue
        result.append(vehicle)
    return result


def as_strategy_view(snapshot: Any) -> dict[str, Any]:
    """统一入参：PublicSnapshot / 白名单字典 / 已是策略视图的字典 → 策略视图。

    这是对外的稳定入口，尤其给 C 的云端用：C 按
    ``src.algorithms.<strategy>.schedule(PublicSnapshot)`` 调用，内部都先经过它。
    """
    if hasattr(snapshot, "to_dict"):
        return to_algorithm_view(snapshot)

    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot 必须是 PublicSnapshot 或其白名单字典")

    vehicles = snapshot.get("vehicles") or []
    # 已经是策略视图：车辆带 id 而不是 session_id/state。
    if vehicles and all("id" in vehicle for vehicle in vehicles):
        return dict(snapshot)

    return to_algorithm_view(dict(snapshot))
