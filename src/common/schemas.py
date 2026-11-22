"""第5章公开调度接口。白名单序列化，禁止夹带原始记录或未来事件。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any, Mapping


def utc_time(value: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError("公开时间必须是带UTC时区的ISO字符串")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("公开时间必须是ISO字符串") from exc
    if moment.tzinfo is None or moment.utcoffset() != timezone.utc.utcoffset(moment):
        raise ValueError("公开时间必须明确使用UTC")
    return moment


def _text(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}必须是非空字符串")


def _number(value: Any, name: str, *, positive: bool = False) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or (positive and value == 0)):
        raise ValueError(f"{name}必须是有限{'正' if positive else '非负'}数")


def _keys(value: Any, allowed: set[str], name: str) -> None:
    if not isinstance(value, Mapping) or set(value) != allowed:
        raise ValueError(f"{name}字段必须与白名单完全一致，不接受额外字段或缺字段")


@dataclass(frozen=True, slots=True)
class PublicVehicle:
    session_id: str
    station_id: str
    connection_time_utc: str
    target_energy_kwh: float | None
    delivered_energy_kwh: float
    requested_departure_utc: str | None
    max_power_kw: float
    state: str

    def __post_init__(self) -> None:
        _text(self.session_id, "session_id")
        _text(self.station_id, "station_id")
        utc_time(self.connection_time_utc)
        _number(self.delivered_energy_kwh, "delivered_energy_kwh")
        _number(self.max_power_kw, "max_power_kw", positive=True)
        if self.state not in {"WAITING", "QUEUED", "CHARGING", "TARGET_MET"}:
            raise ValueError("公开车辆状态无效")
        if self.target_energy_kwh is None:
            if self.requested_departure_utc is not None or self.state != "WAITING":
                raise ValueError("无需求车辆必须等待，且不能带申报离站")
            if self.delivered_energy_kwh != 0:
                raise ValueError("等待首次需求的车辆不应已有交付量")
        else:
            _number(self.target_energy_kwh, "target_energy_kwh")
            utc_time(self.requested_departure_utc)
            met = self.delivered_energy_kwh >= self.target_energy_kwh
            if self.state == "WAITING" or (met != (self.state == "TARGET_MET")):
                raise ValueError("车辆状态与当前目标及交付量不一致")

    def to_dict(self) -> dict[str, Any]:
        return {"session_id": self.session_id, "station_id": self.station_id,
                "connection_time_utc": self.connection_time_utc,
                "target_energy_kwh": self.target_energy_kwh,
                "delivered_energy_kwh": self.delivered_energy_kwh,
                "requested_departure_utc": self.requested_departure_utc,
                "max_power_kw": self.max_power_kw, "state": self.state}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> PublicVehicle:
        _keys(value, set(cls.__dataclass_fields__), "公开车辆")
        return cls(**value)


@dataclass(frozen=True, slots=True)
class PublicSnapshot:
    run_id: str
    snapshot_seq: int
    sim_time_utc: str
    capacity_kw: float
    control_period_seconds: int
    vehicles: tuple[PublicVehicle, ...]
    schema_version: int = 1

    def __post_init__(self) -> None:
        _text(self.run_id, "run_id")
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("不支持的公开快照schema_version")
        if type(self.snapshot_seq) is not int or self.snapshot_seq < 1:
            raise ValueError("snapshot_seq必须是正整数")
        if type(self.control_period_seconds) is not int or self.control_period_seconds <= 0:
            raise ValueError("control_period_seconds必须是正整数")
        now = utc_time(self.sim_time_utc)
        _number(self.capacity_kw, "capacity_kw")
        if not isinstance(self.vehicles, tuple) or any(type(v) is not PublicVehicle for v in self.vehicles):
            raise ValueError("vehicles必须是公开车辆组成的不可变tuple")
        if len({v.session_id for v in self.vehicles}) != len(self.vehicles):
            raise ValueError("公开快照不能重复session_id")
        if len({v.station_id for v in self.vehicles}) != len(self.vehicles):
            raise ValueError("一个插口不能同时绑定两个会话")
        if any(utc_time(v.connection_time_utc) > now for v in self.vehicles):
            raise ValueError("公开快照不能包含尚未接入车辆")

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": self.schema_version, "run_id": self.run_id,
                "snapshot_seq": self.snapshot_seq, "sim_time_utc": self.sim_time_utc,
                "capacity_kw": self.capacity_kw,
                "control_period_seconds": self.control_period_seconds,
                "vehicles": [vehicle.to_dict() for vehicle in self.vehicles]}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> PublicSnapshot:
        _keys(value, set(cls.__dataclass_fields__), "公开快照")
        if not isinstance(value["vehicles"], list):
            raise ValueError("JSON快照的vehicles必须是列表")
        values = dict(value)
        values["vehicles"] = tuple(PublicVehicle.from_dict(v) for v in value["vehicles"])
        return cls(**values)
