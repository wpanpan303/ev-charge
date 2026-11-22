"""A：不可变的公开功率计划 DTO；不负责算法、网关或执行回执。"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Any

from src.common.schemas import utc_time


_PLAN_FIELDS = frozenset({
    "schema_version", "run_id", "command_id", "snapshot_seq", "plan_version",
    "valid_from_sim", "expires_at_sim", "power_kw",
})


def _text(value: Any, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}必须是非空字符串")


def _positive_int(value: Any, name: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name}必须是正整数")


@dataclass(frozen=True, slots=True)
class PowerPlan:
    """第13章的计划消息，只保存可公开的身份、有效期与各会话功率。

    ``power_kw`` 被复制为只含不可变值的独立映射，调用者修改输入字典
    或 ``to_dict()`` 的结果都不会反向改动计划。空映射表示无车辆计划。
    """

    run_id: str
    command_id: str
    snapshot_seq: int
    plan_version: int
    valid_from_sim: str
    expires_at_sim: str
    power_kw: Mapping[str, float]
    schema_version: int = 1

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("不支持的功率计划schema_version")
        _text(self.run_id, "run_id")
        _text(self.command_id, "command_id")
        _positive_int(self.snapshot_seq, "snapshot_seq")
        _positive_int(self.plan_version, "plan_version")
        valid_from = utc_time(self.valid_from_sim)
        expires_at = utc_time(self.expires_at_sim)
        if expires_at <= valid_from:
            raise ValueError("expires_at_sim必须晚于valid_from_sim")
        if not isinstance(self.power_kw, Mapping):
            raise ValueError("power_kw必须是会话到功率的映射")
        copied: dict[str, float] = {}
        for session_id, value in self.power_kw.items():
            _text(session_id, "power_kw会话键")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("power_kw功率必须是有限非负数")
            try:
                power = float(value)
            except (OverflowError, ValueError) as exc:
                raise ValueError("power_kw功率必须是有限非负数") from exc
            if not math.isfinite(power) or power < 0:
                raise ValueError("power_kw功率必须是有限非负数")
            copied[session_id] = power
        object.__setattr__(self, "power_kw", MappingProxyType(copied))

    def to_dict(self) -> dict[str, Any]:
        """白名单序列化；返回独立的普通字典，适用于 JSON 消息。"""
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "command_id": self.command_id,
            "snapshot_seq": self.snapshot_seq,
            "plan_version": self.plan_version,
            "valid_from_sim": self.valid_from_sim,
            "expires_at_sim": self.expires_at_sim,
            "power_kw": dict(self.power_kw),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> PowerPlan:
        """严格读取完整消息；拒绝缺失、额外和未来私有字段。"""
        if not isinstance(value, Mapping) or set(value) != _PLAN_FIELDS:
            raise ValueError("功率计划字段必须与白名单完全一致，不接受额外字段或缺字段")
        return cls(**dict(value))
