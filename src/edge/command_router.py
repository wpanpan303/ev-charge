"""B：边缘命令路由 —— 纯逻辑，不依赖 MQTT，便于单元测试。

`edge_node.py` 只负责连接、订阅和收发；"收到一坨 JSON 之后该怎么办"全部在这里，
所以不需要起 broker 就能测：计划消息怎么校验、遥测怎么更新本地权威状态、
断网时本地计划从哪里取。

三条硬规则：

1. **计划消息**按第13章 `ev/site/command` 的白名单走 ``gateway.receive_public_plan``，
   幂等、版本、限额、同ID异内容全部由网关裁决，路由层不做二次业务判断；
2. **遥测消息**只用来更新网关掌握的"本地权威车辆状态"，绝不用硬编码车辆顶替；
3. **本地接管**时如果从未收到过任何遥测，就不调度、不猜车辆，只记日志。
"""
from __future__ import annotations

import json
from typing import Any


class CommandRouter:
    """把一条消息变成一次网关调用和一条回执。"""

    def __init__(self, gateway: Any, *, recorder: Any = None):
        self.gateway = gateway
        self.recorder = recorder

    # ------------------------------------------------------------- 内部工具

    def _record(self, event_type: str, data: dict[str, Any]) -> None:
        if self.recorder is not None:
            self.recorder.append(event_type, data)
        return None

    @staticmethod
    def _parse(payload: Any) -> dict[str, Any]:
        if isinstance(payload, (bytes, bytearray)):
            payload = payload.decode("utf-8")
        if not isinstance(payload, str):
            raise ValueError("消息载荷必须是文本或字节")
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("消息载荷必须是JSON对象")
        return data

    @staticmethod
    def _rejected(reason: str, *, command_id: Any = None) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "command_id": command_id,
            "status": "REJECTED",
            "reason": reason,
            "snapshot_seq": None,
            "plan_version": None,
            "accepted_power_kw": {},
            "source": "edge_node",
            "gateway_mode": None,
        }

    # --------------------------------------------------------------- 计划命令

    def handle_command(self, payload: Any) -> dict[str, Any]:
        """返回可直接发布到 `ev/site/ack` 的回执字典。"""
        try:
            data = self._parse(payload)
        except (ValueError, UnicodeDecodeError) as error:
            ack = self._rejected(f"命令不是合法的JSON对象：{error}")
            self._record("command_unparseable", {"reason": ack["reason"]})
            return ack

        # 第13章正式格式：字段白名单由网关严格校验，路由不预判细节。
        if "power_kw" in data:
            ack = self.gateway.receive_public_plan(data)
            ack.setdefault("source", "cloud")
            return ack

        # 兼容联调阶段的旧格式：{"plans": {...}, "snapshot_seq": n, "command_id": id}
        if "plans" in data:
            plan = data.get("plans")
            if not isinstance(plan, dict):
                ack = self._rejected("plans必须是会话到功率的映射",
                                     command_id=data.get("command_id"))
                self._record("command_invalid", {"reason": ack["reason"]})
                return ack
            result = self.gateway.receive_cloud_plan(
                plan,
                data.get("snapshot_seq", 0),
                command_id=data.get("command_id"),
            )
            ack = {
                "schema_version": 1,
                "command_id": data.get("command_id"),
                "status": result.get("status"),
                "reason": result.get("reason"),
                "snapshot_seq": data.get("snapshot_seq"),
                "plan_version": None,
                "accepted_power_kw": result.get("plan", {}),
                "source": "legacy_cloud",
                "gateway_mode": self.gateway.mode,
            }
            self._record("legacy_command", {"command_id": ack["command_id"],
                                            "status": ack["status"]})
            return ack

        ack = self._rejected("无法识别的命令格式：既没有power_kw也没有plans",
                             command_id=data.get("command_id"))
        self._record("command_invalid", {"reason": ack["reason"]})
        return ack

    # ----------------------------------------------------------------- 遥测

    def handle_telemetry(self, payload: Any) -> dict[str, Any]:
        """从遥测更新网关的本地权威状态；返回 update_local_state 的结果。"""
        try:
            data = self._parse(payload)
        except (ValueError, UnicodeDecodeError) as error:
            self._record("telemetry_invalid", {"reason": str(error)})
            raise ValueError(f"遥测不是合法的JSON对象：{error}") from error

        if "vehicles" not in data or not isinstance(data["vehicles"], list):
            self._record("telemetry_without_vehicles", {})
            raise ValueError("遥测缺少vehicles列表，无法更新本地状态")

        if "sim_time_utc" in data and "control_period_seconds" in data:
            # A 的 PublicSnapshot v1 白名单字典：先投影成策略/网关视图。
            from src.algorithms.adapter import to_algorithm_view
            view = to_algorithm_view(data)
        else:
            # 已经是B侧视图（含 id / status / remaining_kwh）。
            view = data

        result = self.gateway.update_local_state(view)
        self._record("telemetry_applied", {
            "capacity_kw": self.gateway.capacity_kw,
            "vehicle_count": len(view.get("vehicles", [])),
            "status": result["status"],
        })
        return result

    # ------------------------------------------------------------- 本地接管

    def local_schedule(self) -> dict[str, float] | None:
        """断网时用网关掌握的本地状态跑受限EDF；状态未知就返回None，不猜车辆。"""
        if self.gateway.mode != "FALLBACK":
            return None
        if self.gateway.local_vehicles is None:
            self._record("local_schedule_skipped", {
                "reason": "尚未收到任何遥测，本地没有权威车辆状态",
            })
            return None
        return self.gateway.get_local_schedule({
            "capacity_kw": self.gateway.capacity_kw,
            "vehicles": list(self.gateway.local_vehicles.values()),
        })
