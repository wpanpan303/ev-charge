"""A的唯一仿真时钟和设备执行模型。策略、网关ACK与云端均为外部模块。

每个决策边界先积分，再释放事件，撤销上一段功率并生成一次缓存快照。
未收到新计划时保持0；B负责限额裁剪、幂等回执和断云策略。
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta
import math
from typing import Any, Callable, Iterable, Mapping

from src.common.control import PowerPlan
from src.common.schemas import PublicSnapshot
from src.data.normalize import parse_time, utc
from src.data.visibility import PrivateEventStream
from src.edge.device import completion_delay_seconds, integrate_energy


def _time(value: str | datetime) -> datetime:
    return parse_time(value.isoformat() if isinstance(value, datetime) else value)


def _capacity(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("capacity_kw必须是有限非负数")
    return float(value)


class SimulationEngine:
    """唯一会话电量保存在PrivateEventStream，设备函数仅计算本段增量。"""

    def __init__(self, private_events: Iterable[Mapping[str, Any]], *, run_id: str,
                 capacity_kw: float, max_vehicle_power_kw: float,
                 control_period_seconds: int = 300, efficiency: float = 1.0,
                 enforce_site_cap: bool = True,
                 capacity_events: Iterable[tuple[str, float]] = ()):
        integrate_energy(0, 0, 0, efficiency)
        if type(enforce_site_cap) is not bool:
            raise ValueError("enforce_site_cap必须是布尔值")
        self._stream = PrivateEventStream(private_events, run_id=run_id, capacity_kw=capacity_kw,
                                          max_vehicle_power_kw=max_vehicle_power_kw,
                                          control_period_seconds=control_period_seconds)
        self._run_id = run_id
        self._capacity = _capacity(capacity_kw)
        self._period = control_period_seconds
        self._efficiency = float(efficiency)
        self._enforce_cap = enforce_site_cap
        self._capacity_events = sorted((_time(at), _capacity(cap)) for at, cap in capacity_events)
        if len({at for at, _ in self._capacity_events}) != len(self._capacity_events):
            raise ValueError("容量事件不能有重复时刻")
        self._capacity_cursor = 0
        self._now: datetime | None = None
        self._next_control: datetime | None = None
        self._snapshot: PublicSnapshot | None = None
        self._power: dict[str, float] = {}
        self._plan: PowerPlan | None = None
        self._last_version = 0
        self._command_ids: set[str] = set()
        self._trace: list[dict] = []
        self._decisions: list[dict] = []
        self._commands: list[dict] = []
        self._reports: list[dict] = []
        self._execution_seq = 0
        self._finished: dict[str, dict] = {}

    @property
    def sim_time_utc(self) -> str:
        if self._now is None:
            raise ValueError("引擎尚未start")
        return utc(self._now)

    def start(self, at: str | datetime | None = None) -> PublicSnapshot:
        if self._now is not None:
            raise ValueError("每个引擎只能start一次；新run使用新实例")
        first = self._stream.next_event_time_utc()
        earliest = _time(first) if first else None
        if self._capacity_events:
            earliest = min(earliest, self._capacity_events[0][0]) if earliest else self._capacity_events[0][0]
        if at is None and earliest is None:
            raise ValueError("空事件流需要显式指定启动时刻")
        moment = _time(at) if at is not None else earliest
        if earliest is not None and moment > earliest:
            raise ValueError("启动时刻不能跳过首个私有事件或容量变化")
        next_control = moment + timedelta(seconds=self._period)
        capacity, cursor = self._pending_capacity(moment)
        working = deepcopy(self._stream)
        working.advance_to(moment, capacity_kw=capacity if cursor != self._capacity_cursor else None)
        self._stream, self._now, self._next_control = working, moment, next_control
        self._capacity, self._capacity_cursor = capacity, cursor
        self._decision(["START"])
        return self.snapshot()

    def snapshot(self) -> PublicSnapshot:
        """返回同一决策点的缓存对象；重复读取不会改变snapshot_seq。"""
        if self._snapshot is None:
            raise ValueError("请先start")
        return self._snapshot

    def _pending_capacity(self, moment: datetime) -> tuple[float, int]:
        cursor, capacity = self._capacity_cursor, self._capacity
        while cursor < len(self._capacity_events):
            at, next_capacity = self._capacity_events[cursor]
            if at > moment:
                break
            capacity, cursor = next_capacity, cursor + 1
        return capacity, cursor

    def _completion_time(self) -> datetime | None:
        times = []
        for vehicle in self._stream.current_vehicles():
            power = self._power.get(vehicle.session_id, 0.0)
            remaining = max((vehicle.target_energy_kwh or 0.0) - vehicle.delivered_energy_kwh, 0.0)
            if power > 0 and remaining > 0:
                horizon = (self._next_control - self._now).total_seconds()
                # 只需要下一控制点前的完成候选，极小正功率的远期完成不能构造timedelta。
                possible = integrate_energy(power, horizon, remaining, self._efficiency)
                if possible.delta_kwh < remaining:
                    continue
                delay = completion_delay_seconds(remaining, power, self._efficiency)
                # datetime的分辨率为1微秒；极小正时长至少推进1微秒，电量仍按剩余精确截断。
                step = max(timedelta(microseconds=1), timedelta(seconds=delay))
                times.append(self._now + step)
        return min(times) if times else None

    def next_decision_time(self) -> str:
        """仅执行器调用；包含未来私有事件时间，禁止传给策略或遥测。"""
        if self._now is None:
            raise ValueError("请先start")
        candidates = [self._next_control]
        event = self._stream.next_event_time_utc()
        if event:
            candidates.append(_time(event))
        if self._capacity_cursor < len(self._capacity_events):
            candidates.append(self._capacity_events[self._capacity_cursor][0])
        if self._plan:
            candidates.append(_time(self._plan.expires_at_sim))
        completion = self._completion_time()
        if completion:
            candidates.append(completion)
        result = min(candidates)
        if result <= self._now:
            raise RuntimeError("内部决策时刻没有向前推进")
        return utc(result)

    def _decision(self, reasons: list[str]) -> None:
        self._power = {v.session_id: 0.0 for v in self._stream.current_vehicles()}
        self._plan = None
        self._snapshot = self._stream.snapshot()
        self._decisions.append({"sim_time_utc": self.sim_time_utc,
                                "snapshot_seq": self._snapshot.snapshot_seq,
                                "reasons": sorted(set(reasons))})
        self._execution_seq += 1
        self._reports.append(self.execution_report())

    def apply_validated_plan(self, plan: PowerPlan) -> dict:
        """接B网关处理后的当前段计划；防御性拒绝，不执行业务限额裁剪或生成ACK。"""
        snapshot = self.snapshot()
        if type(plan) is not PowerPlan:
            raise ValueError("计划必须是PowerPlan")
        if plan.run_id != self._run_id or plan.snapshot_seq != snapshot.snapshot_seq:
            raise ValueError("计划run_id或snapshot_seq已过期/不匹配")
        if not (_time(plan.valid_from_sim) <= self._now < _time(plan.expires_at_sim)):
            raise ValueError("计划尚未生效或已失效")
        if plan.plan_version <= self._last_version or plan.command_id in self._command_ids:
            raise ValueError("重复command_id或非递增plan_version；幂等ACK由B处理")
        vehicles = {v.session_id: v for v in self._stream.current_vehicles()}
        if set(plan.power_kw) - set(vehicles):
            raise ValueError("计划包含未连接或已拔枪的会话")
        powers = {sid: float(plan.power_kw.get(sid, 0.0)) for sid in vehicles}
        for sid, power in powers.items():
            vehicle = vehicles[sid]
            if power > vehicle.max_power_kw:
                raise ValueError("计划超出单车上限，请由B网关先裁剪")
            if power > 0 and (vehicle.target_energy_kwh is None or vehicle.delivered_energy_kwh >= vehicle.target_energy_kwh):
                raise ValueError("等待需求或目标已满足的车辆不能受电")
        try:
            total_power = math.fsum(powers.values())
        except OverflowError as exc:
            raise ValueError("计划总功率超出可表示范围") from exc
        if self._enforce_cap and total_power > self._capacity:
            raise ValueError("计划超过当前站级容量，请由B网关先裁剪")
        self._power, self._plan = powers, plan
        self._last_version = plan.plan_version
        self._command_ids.add(plan.command_id)
        self._commands.append(plan.to_dict())
        self._execution_seq += 1
        report = self.execution_report()
        self._reports.append(report)
        return deepcopy(report)

    def set_capacity(self, capacity_kw: float) -> PublicSnapshot:
        """Apply an accepted station limit at the current simulation boundary."""
        snapshot = self.snapshot()
        capacity = _capacity(capacity_kw)
        if capacity == self._capacity:
            return snapshot
        self._stream.set_capacity(capacity)
        self._capacity = capacity
        self._decision(["CAPACITY_CHANGE"])
        return self.snapshot()

    def clear_plan(self) -> PublicSnapshot:
        """Invalidate the active plan at the current boundary before local takeover."""
        self.snapshot()
        if self._plan is not None:
            self._decision(["PLAN_CLEARED"])
        return self.snapshot()

    def _advance_one(self, moment: datetime, reasons: list[str]) -> None:
        # 先在独立状态上积分和释放事件；失败时保持原时钟、快照、电量和日志一致。
        working = deepcopy(self._stream)
        before = {v.session_id: v for v in self._stream.current_vehicles()}
        elapsed = (moment - self._now).total_seconds()
        deltas, active, grid = {}, {}, {}
        for sid, vehicle in before.items():
            remaining = max((vehicle.target_energy_kwh or 0.0) - vehicle.delivered_energy_kwh, 0.0)
            power = self._power.get(sid, 0.0)
            step = integrate_energy(power, elapsed, remaining, self._efficiency)
            working.record_delivery(sid, step.delta_kwh)
            deltas[sid], active[sid] = step.delta_kwh, step.active_seconds
            grid[sid] = power * (step.active_seconds / 3600.0)
        interval = {"start_sim": self.sim_time_utc, "end_sim": utc(moment),
                            "elapsed_seconds": elapsed, "capacity_kw": self._capacity,
                            "power_kw": {sid: self._power.get(sid, 0.0) for sid in before},
                            "active_seconds": active, "delivered_delta_kwh": deltas,
                            "grid_energy_kwh": grid,
                            "command_id": self._plan.command_id if self._plan else None,
                            "snapshot_seq": self._snapshot.snapshot_seq}
        integrated = {v.session_id: v for v in working.current_vehicles()}
        capacity, cursor = self._pending_capacity(moment)
        working.advance_to(moment, capacity_kw=capacity if cursor != self._capacity_cursor else None)
        after = {v.session_id for v in working.current_vehicles()}
        archived = {}
        for sid in integrated.keys() - after:
            vehicle = integrated[sid]
            archived[sid] = {**vehicle.to_dict(), "state": "DISCONNECTED",
                              "actual_disconnect_observed_utc": utc(moment),
                              "excess_delivered_kwh": max(vehicle.delivered_energy_kwh - (vehicle.target_energy_kwh or 0.0), 0.0)}
        self._stream, self._now = working, moment
        self._capacity, self._capacity_cursor = capacity, cursor
        self._finished.update(archived)
        self._trace.append(interval)
        while self._next_control <= moment:
            self._next_control += timedelta(seconds=self._period)
        self._decision(reasons)

    def advance_to(self, at: str | datetime) -> PublicSnapshot:
        """分段推进。若跨多个决策点且未提供新计划，首个边界之后保持0功率。"""
        self.snapshot()
        target = _time(at)
        if target < self._now:
            raise ValueError("仿真时间不能倒退")
        while self._now < target:
            boundary = _time(self.next_decision_time())
            moment = min(boundary, target)
            reasons = []
            if moment == self._next_control:
                reasons.append("CONTROL_TICK")
            if self._stream.next_event_time_utc() and moment == _time(self._stream.next_event_time_utc()):
                reasons.append("SESSION_EVENT")
            if self._capacity_cursor < len(self._capacity_events) and moment == self._capacity_events[self._capacity_cursor][0]:
                reasons.append("CAPACITY_CHANGE")
            if self._plan and moment == _time(self._plan.expires_at_sim):
                reasons.append("PLAN_EXPIRED")
            if self._completion_time() == moment:
                reasons.append("TARGET_COMPLETED")
            self._advance_one(moment, reasons or ["EXPLICIT_ADVANCE"])
        return self.snapshot()

    def run_until(self, at: str | datetime,
                  controller: Callable[[PublicSnapshot], Mapping[str, float] | PowerPlan]) -> PublicSnapshot:
        """内存联调用驱动器；controller只收到公开快照，正式MQTT调度由B/C接入。"""
        self.snapshot()
        target = _time(at)
        if target < self._now:
            raise ValueError("仿真时间不能倒退")
        while self._now < target:
            snapshot = self.snapshot()
            result = controller(snapshot)
            if type(result) is PowerPlan:
                plan = result
            else:
                version = self._last_version + 1
                plan = PowerPlan(run_id=self._run_id, command_id=f"{self._run_id}:memory:{version}",
                                 snapshot_seq=snapshot.snapshot_seq, plan_version=version,
                                 valid_from_sim=self.sim_time_utc,
                                 expires_at_sim=utc(self._now + timedelta(seconds=self._period)), power_kw=result)
            self.apply_validated_plan(plan)
            self.advance_to(min(_time(self.next_decision_time()), target))
        return self.snapshot()

    def execution_report(self) -> dict:
        """只包含已发生的执行状态，无私有队列、未来离站或历史原策略电量。"""
        snapshot = self.snapshot()
        vehicles = []
        for vehicle in self._stream.current_vehicles():
            power = self._power.get(vehicle.session_id, 0.0)
            state = "CHARGING" if power > 0 else vehicle.state
            vehicles.append({**vehicle.to_dict(), "state": state, "actual_power_kw": power,
                             "excess_delivered_kwh": max(vehicle.delivered_energy_kwh - (vehicle.target_energy_kwh or 0.0), 0.0)})
        return {"schema_version": 1, "run_id": self._run_id, "snapshot_seq": snapshot.snapshot_seq,
                "execution_seq": self._execution_seq,
                "sim_time_utc": self.sim_time_utc, "public_snapshot": snapshot.to_dict(),
                "command_id": self._plan.command_id if self._plan else None,
                "site_power_kw": math.fsum(self._power.values()), "capacity_kw": self._capacity,
                "vehicles": vehicles}

    def trace(self) -> list[dict]:
        return deepcopy(self._trace)

    def command_log(self) -> list[dict]:
        return deepcopy(self._commands)

    def decision_log(self) -> list[dict]:
        return deepcopy(self._decisions)

    def completed_sessions(self) -> list[dict]:
        return [deepcopy(self._finished[sid]) for sid in sorted(self._finished)]

    def telemetry_log(self) -> list[dict]:
        return deepcopy(self._reports)
