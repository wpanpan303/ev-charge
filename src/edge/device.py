"""A：无状态的充电完成时间与电量积分，不持有第二份车辆能量状态。

功率单位kW、电量单位kWh、时长单位秒。功率取自执行器当前计划；
调用方必须先在真实拔枪或其他外部事件处分段。本模块只负责目标完成截断，
不读取配置，不实现站点限额、调度策略或历史充电轨迹回放。
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any


def _nonnegative(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}必须是有限非负数，不能是布尔值")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(f"{name}超出有限浮点数范围") from exc
    if not math.isfinite(result) or result < 0:
        raise ValueError(f"{name}必须是有限非负数")
    return result


def _efficiency(value: Any) -> float:
    result = _nonnegative(value, "efficiency")
    if not 0 < result <= 1:
        raise ValueError("efficiency必须满足0 < efficiency <= 1")
    return result


def _positive_float(value: Fraction, name: str) -> float:
    """拒绝不可表示的正结果，避免inf或假0破坏执行器的时间推进。"""
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name}超出有限浮点数可表示范围") from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{name}超出正浮点数可表示范围")
    return result


@dataclass(frozen=True, slots=True)
class EnergyStep:
    delta_kwh: float
    active_seconds: float
    target_met: bool

    def __post_init__(self) -> None:
        _nonnegative(self.delta_kwh, "delta_kwh")
        _nonnegative(self.active_seconds, "active_seconds")
        if type(self.target_met) is not bool:
            raise ValueError("target_met必须是布尔值")


def completion_delay_seconds(remaining_kwh: float, power_kw: float,
                             efficiency: float = 1.0) -> float | None:
    """按当前恒定功率完成剩余目标的秒数；零功率且仍有需求返回None。"""
    remaining = _nonnegative(remaining_kwh, "remaining_kwh")
    power = _nonnegative(power_kw, "power_kw")
    eta = _efficiency(efficiency)
    if remaining == 0:
        return 0.0
    if power == 0:
        return None
    # 精确比例避免remaining*3600或power*efficiency的中间溢出/下溢。
    delay = Fraction(remaining) * 3600 / (Fraction(power) * Fraction(eta))
    seconds = _positive_float(delay, "完成时长")
    # 完成时长舍入后，交付量不能仍少一个ULP，否则引擎会反复调度完成事件。
    # 按与integrate_energy相同的float电量精度判断；不使用吞掉小需求的绝对容差。
    delivered = Fraction(power) * Fraction(seconds) * Fraction(eta) / 3600
    if delivered < Fraction(remaining) and float(delivered) < remaining:
        seconds = math.nextafter(seconds, math.inf)
        if not math.isfinite(seconds):
            raise ValueError("完成时长超出有限浮点数可表示范围")
    return seconds


def integrate_energy(power_kw: float, elapsed_seconds: float, remaining_kwh: float,
                     efficiency: float = 1.0) -> EnergyStep:
    """结算当前区间的模型增量；完成后的等待不计入active_seconds。

交付量为min(剩余目标, 功率*时长/3600*效率)。所有数值均先验证，
即使剩余目标或时长为0也不接受非法的其他参数。最终电量按float舍入，
与执行器持有的float累计目标比较，不使用固定绝对epsilon吞掉小需求。
"""
    power = _nonnegative(power_kw, "power_kw")
    elapsed = _nonnegative(elapsed_seconds, "elapsed_seconds")
    remaining = _nonnegative(remaining_kwh, "remaining_kwh")
    eta = _efficiency(efficiency)
    if remaining == 0:
        return EnergyStep(0.0, 0.0, True)
    if power == 0 or elapsed == 0:
        return EnergyStep(0.0, 0.0, False)

    potential = Fraction(power) * Fraction(elapsed) * Fraction(eta) / 3600
    if potential >= Fraction(remaining):
        delta = remaining
    else:
        # 小于remaining的结果不可能上溢；仍防止正电量静默下溢为0。
        delta = min(remaining, _positive_float(potential, "本段交付电量"))
    met = delta >= remaining
    if met:
        delay = completion_delay_seconds(remaining, power, eta)
        assert delay is not None
        active = min(elapsed, delay)
    else:
        active = elapsed
    return EnergyStep(delta, active, met)
