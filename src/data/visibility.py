"""私有事件的因果投影。只处理事件和可见性，不实现第9章功率积分或调度算法。

private_events留在执行器。B只接收PublicSnapshot，C只发布其to_dict()。
这是代码接口隔离；同一Python进程中不提供对恶意代码的权限沙箱。
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
import math
from typing import Any, Iterable, Mapping

from src.common.schemas import PublicSnapshot, PublicVehicle
from src.data.normalize import PRIORITY, parse_time, utc


@dataclass(slots=True)
class _Connected:
    session_id: str
    station_id: str
    connection_time_utc: str
    target_energy_kwh: float | None = None
    requested_departure_utc: str | None = None
    delivered_energy_kwh: float = 0.0


def _nonnegative(value: Any, label: str, *, positive: bool = False) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or (positive and value == 0)):
        raise ValueError(f"{label}必须是有限{'正' if positive else '非负'}数")
    return float(value)


class PrivateEventStream:
    """独占私有事件并按时释放。未知事件和载荷字段拒绝，不透明转发字典。"""

    def __init__(self, private_events: Iterable[Mapping[str, Any]], *, run_id: str,
                 capacity_kw: float, max_vehicle_power_kw: float,
                 control_period_seconds: int = 300):
        PublicSnapshot(run_id, 1, "1970-01-01T00:00:00Z", capacity_kw,
                       control_period_seconds, ())
        self._max_power_kw = _nonnegative(max_vehicle_power_kw, "max_vehicle_power_kw", positive=True)
        self._capacity_kw = float(capacity_kw)
        self._run_id = run_id
        self._period = control_period_seconds
        self._events = deepcopy(list(private_events))
        event_ids = set()
        allowed = {"schema_version", "event_id", "event_type", "effective_at", "session_id",
                   "station_id", "source_record_index", "payload", "sequence"}
        payload_keys = {"PLUGIN": {"timezone"}, "UNPLUG": set(),
                        "USER_UPDATE": {"target_energy_kwh", "requested_departure_utc",
                                        "original_modified_at", "source_input_index", "quality_flags"}}
        for event in self._events:
            if not isinstance(event, dict) or set(event) != allowed:
                raise ValueError("私有事件字段不符合标准化schema")
            kind = event["event_type"]
            if type(event["schema_version"]) is not int or event["schema_version"] != 1 or kind not in PRIORITY:
                raise ValueError("不支持的私有事件版本或类型")
            for key in ("event_id", "session_id", "station_id"):
                if not isinstance(event[key], str) or not event[key].strip():
                    raise ValueError(f"私有事件{key}不能为空")
            if event["event_id"] in event_ids:
                raise ValueError("私有event_id重复")
            event_ids.add(event["event_id"])
            parse_time(event["effective_at"])
            if not isinstance(event["payload"], dict) or set(event["payload"]) != payload_keys[kind]:
                raise ValueError("私有事件payload含未知字段或缺字段")
            if kind == "USER_UPDATE":
                _nonnegative(event["payload"]["target_energy_kwh"], "target_energy_kwh")
                parse_time(event["payload"]["requested_departure_utc"])
                parse_time(event["payload"]["original_modified_at"])
                if type(event["payload"]["source_input_index"]) is not int or event["payload"]["source_input_index"] < 0:
                    raise ValueError("source_input_index必须是非负整数")
        self._events.sort(key=lambda e: (
            parse_time(e["effective_at"]), PRIORITY[e["event_type"]], e["session_id"],
            parse_time(e["payload"].get("original_modified_at", e["effective_at"])),
            e["payload"].get("source_input_index", -1)))
        self._cursor = 0
        self._now: datetime | None = None
        self._connected: dict[str, _Connected] = {}
        self._snapshot_seq = 0

    def next_event_time_utc(self) -> str | None:
        """仅执行器用来选择下次推进时刻，禁止加入遥测或传给算法。"""
        return utc(parse_time(self._events[self._cursor]["effective_at"])) if self._cursor < len(self._events) else None

    def advance_to(self, moment: str | datetime, *, capacity_kw: float | None = None) -> None:
        """先由执行器结算上一段模型电量，再处理至该时刻的全部事件。"""
        now = parse_time(moment.isoformat() if isinstance(moment, datetime) else moment)
        if self._now is not None and now < self._now:
            raise ValueError("事件时钟不能倒退")
        connected = deepcopy(self._connected)
        cursor = self._cursor
        pending_capacity = (_nonnegative(capacity_kw, "capacity_kw")
                            if capacity_kw is not None else None)
        next_capacity = self._capacity_kw
        while cursor < len(self._events):
            event = self._events[cursor]
            if parse_time(event["effective_at"]) > now:
                break
            sid, station, payload = event["session_id"], event["station_id"], event["payload"]
            kind = event["event_type"]
            # 同刻UNPLUG先释放；容量随后生效，再处理PLUGIN/USER_UPDATE。
            # 使用局部状态，整批校验成功后一起提交。
            if pending_capacity is not None and parse_time(event["effective_at"]) == now and kind != "UNPLUG":
                next_capacity, pending_capacity = pending_capacity, None
            if kind == "PLUGIN":
                if sid in connected or any(v.station_id == station for v in connected.values()):
                    raise ValueError("重复接入或插口重叠")
                connected[sid] = _Connected(sid, station, utc(parse_time(event["effective_at"])))
            else:
                vehicle = connected.get(sid)
                if vehicle is None or vehicle.station_id != station:
                    raise ValueError("事件没有匹配的当前会话和插口")
                if kind == "UNPLUG":
                    del connected[sid]
                else:
                    target = float(payload["target_energy_kwh"])
                    if target > 0 or vehicle.target_energy_kwh is not None:
                        vehicle.target_energy_kwh = target
                        vehicle.requested_departure_utc = utc(parse_time(payload["requested_departure_utc"]))
            cursor += 1
        if pending_capacity is not None:
            next_capacity = pending_capacity
        self._connected, self._cursor, self._now = connected, cursor, now
        self._capacity_kw = next_capacity

    def record_delivery(self, session_id: str, delta_kwh: float) -> None:
        """只接本次设备模型增量。不能传历史kWhDelivered，也不能跨未释放事件积分。"""
        delta = _nonnegative(delta_kwh, "delta_kwh")
        if session_id not in self._connected:
            raise ValueError("不能向未连接会话增加交付量")
        vehicle = self._connected[session_id]
        if vehicle.target_energy_kwh is None:
            if delta != 0:
                raise ValueError("等待需求的车辆功率必须为0")
            return
        remaining = max(vehicle.target_energy_kwh - vehicle.delivered_energy_kwh, 0.0)
        if delta > remaining + 1e-9:
            raise ValueError("增量超过当前剩余需求；执行器必须在完成时刻截断")
        vehicle.delivered_energy_kwh += min(delta, remaining)

    def set_capacity(self, capacity_kw: float) -> None:
        """在容量变化实际发生时传入；不接收未来容量计划。"""
        self._capacity_kw = _nonnegative(capacity_kw, "capacity_kw")

    def current_vehicles(self) -> tuple[PublicVehicle, ...]:
        """当前公开车辆的只读投影，不分配快照序号，供设备模型内部计算。"""
        vehicles = []
        for sid in sorted(self._connected):
            vehicle = self._connected[sid]
            if vehicle.target_energy_kwh is None:
                state = "WAITING"
            elif vehicle.delivered_energy_kwh >= vehicle.target_energy_kwh:
                state = "TARGET_MET"
            else:
                state = "QUEUED"
            vehicles.append(PublicVehicle(
                vehicle.session_id, vehicle.station_id, vehicle.connection_time_utc,
                vehicle.target_energy_kwh, vehicle.delivered_energy_kwh,
                vehicle.requested_departure_utc, self._max_power_kw, state))
        return tuple(vehicles)

    def snapshot(self) -> PublicSnapshot:
        if self._now is None:
            raise ValueError("请先advance_to到当前仿真时刻")
        self._snapshot_seq += 1
        return PublicSnapshot(self._run_id, self._snapshot_seq, utc(self._now), self._capacity_kw,
                              self._period, self.current_vehicles())
