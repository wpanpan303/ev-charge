"""B：把策略输出整理成 A 侧 ``PowerPlan``（第13章指令契约）。

职责边界（见 docs/chapter9_interface_handoff.md 第6节"B需要接什么"）：

- 以 ``PublicSnapshot`` 作为唯一状态输入，输出带正确 ``run_id``、
  ``snapshot_seq`` 和仿真有效期的 ``PowerPlan``；
- 会话一律用 ``session_id`` 作键，**未列出的当前车辆功率为 0**，不继承旧命令；
- 有效区间为 ``[valid_from_sim, expires_at_sim)``，默认宽度等于一个控制周期；
- 不在这里做限额裁剪、幂等 ACK 或降级——那些属于网关（``src/edge/gateway.py``）。

本模块不做任何数值修正：如果策略返回负数、NaN、未知会话或超出单车上限的功率，
就直接拒绝，由前端记录原因，而不是偷偷裁剪（A 也会整单拒绝）。
"""
from __future__ import annotations

from datetime import timedelta
import math
from typing import Any, Mapping

from src.common.control import PowerPlan
from src.common.schemas import utc_time
from src.data.normalize import utc


def _finite_power(value: Any, session_id: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{session_id}的功率必须是有限非负数")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{session_id}的功率必须是有限非负数")
    return number


def build_power_plan(
    snapshot: Any,
    power_kw: Mapping[str, float],
    *,
    command_id: str,
    plan_version: int,
    period_seconds: int | None = None,
) -> PowerPlan:
    """用当前决策快照包装一段功率计划。

    参数 ``snapshot`` 可以是 ``PublicSnapshot`` 或它的白名单字典；
    ``power_kw`` 允许只包含部分车辆，其余当前车辆按 0 处理。
    """
    data = snapshot.to_dict() if hasattr(snapshot, "to_dict") else dict(snapshot)

    run_id = data["run_id"]
    snapshot_seq = data["snapshot_seq"]
    sim_time_utc = data["sim_time_utc"]
    period = data["control_period_seconds"] if period_seconds is None else period_seconds

    if type(period) is not int or period <= 0:
        raise ValueError("period_seconds必须是正整数")

    if not isinstance(power_kw, Mapping):
        raise ValueError("power_kw必须是会话到功率的映射")

    sessions = {vehicle["session_id"] for vehicle in data["vehicles"]}
    unknown = set(power_kw) - sessions
    if unknown:
        raise ValueError(
            "计划包含未连接或已拔枪的会话：" + "、".join(sorted(map(str, unknown))))

    covered: dict[str, float] = {}
    for session_id in sorted(sessions):
        raw = power_kw.get(session_id, 0.0)
        covered[session_id] = round(_finite_power(raw, session_id), 6)

    valid_from = utc(utc_time(sim_time_utc))
    expires_at = utc(utc_time(sim_time_utc) + timedelta(seconds=period))

    return PowerPlan(
        run_id=run_id,
        command_id=command_id,
        snapshot_seq=snapshot_seq,
        plan_version=plan_version,
        valid_from_sim=valid_from,
        expires_at_sim=expires_at,
        power_kw=covered,
    )


def build_plan_message(snapshot: Any, power_kw: Mapping[str, float], *,
                       command_id: str, plan_version: int,
                       period_seconds: int | None = None) -> dict[str, Any]:
    """第13章 ``ev/site/command`` 的消息体；C 与 MQTT 层直接序列化这个字典。"""
    return build_power_plan(
        snapshot, power_kw, command_id=command_id, plan_version=plan_version,
        period_seconds=period_seconds).to_dict()


def zero_power(snapshot: Any) -> dict[str, float]:
    """没有有效待充会话时的全 0 计划（第12章）。"""
    data = snapshot.to_dict() if hasattr(snapshot, "to_dict") else dict(snapshot)
    return {vehicle["session_id"]: 0.0 for vehicle in data["vehicles"]}
