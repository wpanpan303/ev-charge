"""B：边缘网关——计划的最终执行裁判（第12、13、15章）。

三条职责，边界严格：

1. **校验**：计划只能引用当前连接的会话，功率必须是有限非负数，``snapshot_seq``
   不能是旧快照，``plan_version`` 必须严格递增；
2. **限额**：单车按模型上限裁剪，站级按当前容量裁剪（超限时等比缩放并记录原因），
   剔除已拔枪/已完成/等待需求的车辆；容量突降时**立即**重裁当前计划，不等下一
   个 5 分钟点；
3. **幂等与降级**：``command_id`` 重复到达返回缓存回执、不再调用设备；同 ID 不同
   内容视为 ID 复用并拒绝；等待云端计划超时按墙钟切换 ``FALLBACK``，由本地受限
   EDF 接管；云端恢复进入 ``RESYNC``，只用**新快照**的新计划才切回 ``CLOUD``。

本模块不做的事：不实现调度策略（``src/algorithms``），不推进仿真时钟、不累计电量
（A 的 ``SimulationEngine``），不写数据库（C 的 cloud）。网关只产出一个"实际执行
计划"和一条回执，由联调脚本交给 A 的 ``apply_validated_plan``——**提交点只有一处**。

与 A 的接口：``receive_public_plan`` 吃第13章 ``ev/site/command`` 消息体（字段白名单
与 ``PowerPlan`` 一致），回执带 ``command_id``、``status``、``accepted_power_kw``、
``reason``、``snapshot_seq``、``plan_version``，供 C 落库。
"""
from copy import deepcopy
import hashlib
import json
import logging
import math
import os
import time

from src.algorithms.edf import schedule_edf


logger = logging.getLogger("EdgeGateway")
logger.setLevel(logging.INFO)


def _configure_logging():
    """按需挂载日志处理器；导入模块不再产生文件读写副作用。"""
    if logger.handlers:
        return
    formatter = logging.Formatter(
        "%(asctime)s - [%(levelname)s] - %(message)s"
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    try:
        os.makedirs("runs", exist_ok=True)
        file_handler = logging.FileHandler(
            "runs/gateway.log",
            encoding="utf-8",
        )
    except OSError:
        # 目录只读（例如受限测试环境）时退化为仅控制台输出，不影响网关功能。
        return

    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)


INELIGIBLE_STATUSES = {
    "WAITING",
    "TARGET_MET",
    "DISCONNECTED",
}

# 第13章 ev/site/command 的字段白名单，与 src/common/control.py 的 PowerPlan 一致。
PLAN_MESSAGE_FIELDS = frozenset({
    "schema_version", "run_id", "command_id", "snapshot_seq", "plan_version",
    "valid_from_sim", "expires_at_sim", "power_kw",
})

ACCEPTED_STATUSES = {"ACCEPTED", "ACCEPTED_CLIPPED"}


def _digest(value):
    """稳定的内容摘要，用于区分"重传"和"同ID不同内容"。"""
    serialized = json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class EdgeGateway:
    def __init__(
        self,
        capacity_kw,
        reply_timeout_wall_seconds=2.0,
        event_recorder=None,
        run_id=None,
        enforce_site_cap=True,
    ):
        _configure_logging()

        if type(enforce_site_cap) is not bool:
            raise ValueError("enforce_site_cap必须是布尔值")
        # 只在明确的离线参考（ASAP）里为False；受限策略与正常演示始终为True。
        self.enforce_site_cap = enforce_site_cap

        capacity_kw = self._nonnegative_float(
            capacity_kw,
            "capacity_kw",
        )
        reply_timeout_wall_seconds = float(
            reply_timeout_wall_seconds
        )

        if not math.isfinite(
            reply_timeout_wall_seconds
        ):
            raise ValueError(
                "reply_timeout_wall_seconds "
                "must be finite"
            )

        if reply_timeout_wall_seconds <= 0.0:
            raise ValueError(
                "reply_timeout_wall_seconds "
                "must be positive"
            )

        self.capacity_kw = capacity_kw
        self.reply_timeout_wall_seconds = (
            reply_timeout_wall_seconds
        )

        self.mode = "CLOUD"
        self.latest_version = 0
        self.command_results = {}

        self.pending_snapshot_version = None
        self.reply_deadline = None

        # None表示尚未接收到本地权威车辆状态。
        self.local_vehicles = None

        # 当前真正由网关采用的执行功率。
        self.current_plan = {}

        # 可选的边缘事件记录器（src/edge/event_log.py）；None表示不落盘。
        self.event_recorder = event_recorder
        self.run_id = None if run_id is None else str(run_id)

        # command_id -> 首次受理时的消息摘要，用于"同ID不同内容"拒绝。
        self.command_payloads = {}
        # 已采用的最大plan_version；A要求同一run内严格递增。
        self.latest_plan_version = 0
        # 最近一次回执，供C关联命令与ACK。
        self.last_ack = None

        logger.info(
            "网关初始化完成，物理容量: "
            f"{capacity_kw}kW, 当前模式: {self.mode}"
        )

    # ---------------------------------------------------------------- 基础工具

    @staticmethod
    def _nonnegative_float(
        value,
        field_name,
    ):
        number = float(value)

        if not math.isfinite(number):
            raise ValueError(
                f"{field_name} must be finite"
            )

        if number < 0.0:
            raise ValueError(
                f"{field_name} must be nonnegative"
            )

        return number

    def _validate_wall_time(self, wall_time):
        if wall_time is None:
            return time.monotonic()

        wall_time = float(wall_time)

        if not math.isfinite(wall_time):
            raise ValueError(
                "wall_time must be finite"
            )

        return wall_time

    def _record(self, event_type, data, sim_time=None):
        """写入可选的事件记录器；没有记录器时静默跳过。"""
        if self.event_recorder is None:
            return None

        return self.event_recorder.append(
            event_type,
            data,
            sim_time=sim_time,
        )

    def _set_mode(self, new_mode, reason):
        previous_mode = self.mode
        if previous_mode == new_mode:
            return
        self.mode = new_mode
        self._record("mode_changed", {
            "previous_mode": previous_mode,
            "new_mode": new_mode,
            "reason": reason,
        })

    def _remember_payload(self, cache_key, payload):
        """首次记住该command_id的消息内容；内容不同则返回拒绝原因。"""
        if cache_key is None:
            return None

        current_digest = _digest(payload)
        previous_digest = self.command_payloads.get(cache_key)

        if previous_digest is None:
            self.command_payloads[cache_key] = current_digest
            return None

        if previous_digest != current_digest:
            return (
                "command_id已被不同的计划内容使用过，"
                "拒绝执行（同ID不同内容）"
            )

        return None

    def _clear_pending_wait(self):
        self.pending_snapshot_version = None
        self.reply_deadline = None

    # ------------------------------------------------------------ 云端等待与降级

    def begin_cloud_wait(
        self,
        snapshot_version,
        wall_time=None,
    ):
        if self.mode not in {
            "CLOUD",
            "RESYNC",
        }:
            raise RuntimeError(
                "Cannot wait for cloud plan "
                f"while gateway is in {self.mode} mode"
            )

        current_wall_time = (
            self._validate_wall_time(wall_time)
        )

        self.pending_snapshot_version = (
            snapshot_version
        )
        self.reply_deadline = (
            current_wall_time
            + self.reply_timeout_wall_seconds
        )

        logger.info(
            "开始等待云端计划，"
            f"快照版本V{snapshot_version}，"
            "超时时间"
            f"{self.reply_timeout_wall_seconds}秒"
        )

    def check_cloud_timeout(
        self,
        wall_time=None,
    ):
        if (
            self.pending_snapshot_version is None
            or self.reply_deadline is None
        ):
            return False

        current_wall_time = (
            self._validate_wall_time(wall_time)
        )

        if current_wall_time < self.reply_deadline:
            return False

        timed_out_version = (
            self.pending_snapshot_version
        )

        logger.error(
            "[云端超时] 等待快照版本"
            f"V{timed_out_version}的计划超过"
            f"{self.reply_timeout_wall_seconds}秒"
        )

        self._record("cloud_plan_timeout", {
            "snapshot_version": timed_out_version,
            "reply_timeout_wall_seconds": self.reply_timeout_wall_seconds,
        })

        self.disconnect_cloud(reason="cloud_timeout")
        return True

    def disconnect_cloud(self, reason="cloud_disconnected"):
        self._clear_pending_wait()
        self._set_mode("FALLBACK", reason)

        logger.error(
            "[断网事件] 云端断联，"
            "切换至边缘自治模式 (FALLBACK)"
        )

    def reconnect_cloud(self):
        self._clear_pending_wait()
        self._set_mode("RESYNC", "cloud_reconnected")

        logger.info(
            "[恢复事件] 云端连接恢复，"
            "进入状态同步模式 (RESYNC)"
        )

    def _finish_resync_if_needed(self):
        if self.mode == "RESYNC":
            self._set_mode("CLOUD", "new_plan_accepted")
            logger.info(
                "[恢复完成] 新状态计划已接受，"
                "从 RESYNC 切换至 CLOUD"
            )

    # ---------------------------------------------------------------- 计划校验

    def _validate_plan(self, plan):
        if not isinstance(plan, dict):
            return (
                None,
                "Power plan must be a dictionary",
            )

        validated_plan = {}

        for vehicle_id, raw_power in plan.items():
            try:
                power = self._nonnegative_float(
                    raw_power,
                    f"power for {vehicle_id}",
                )
            except (TypeError, ValueError):
                return (
                    None,
                    f"Invalid power for {vehicle_id}: "
                    "must be finite and nonnegative",
                )

            validated_plan[vehicle_id] = power

        return validated_plan, None

    def _vehicle_can_charge(self, vehicle):
        status = str(
            vehicle.get("status", "CHARGING")
        ).upper()

        if status in INELIGIBLE_STATUSES:
            return False

        remaining_kwh = vehicle.get(
            "remaining_kwh"
        )

        if remaining_kwh is not None:
            try:
                remaining_kwh = (
                    self._nonnegative_float(
                        remaining_kwh,
                        "remaining_kwh",
                    )
                )
            except (TypeError, ValueError):
                return False

            if remaining_kwh <= 0.0:
                return False

        return True

    def _apply_execution_limits(self, plan):
        """
        使用本地车辆状态、单车功率上限和站级容量，
        对待执行计划进行最终裁剪。
        """
        limited_plan = {}
        changed = False

        for vehicle_id, requested_power in (
            plan.items()
        ):
            applied_power = requested_power

            if self.local_vehicles is not None:
                local_vehicle = (
                    self.local_vehicles.get(
                        vehicle_id
                    )
                )

                if local_vehicle is None:
                    applied_power = 0.0
                elif not self._vehicle_can_charge(
                    local_vehicle
                ):
                    applied_power = 0.0
                else:
                    max_power_kw = (
                        self._nonnegative_float(
                            local_vehicle.get(
                                "max_power_kw",
                                6.0,
                            ),
                            "max_power_kw",
                        )
                    )
                    applied_power = min(
                        applied_power,
                        max_power_kw,
                    )

            applied_power = round(
                max(applied_power, 0.0),
                6,
            )

            if abs(
                applied_power - requested_power
            ) > 1e-9:
                changed = True

            limited_plan[vehicle_id] = (
                applied_power
            )

        total_power = sum(
            limited_plan.values()
        )

        if not self.enforce_site_cap:
            # 第10章：ASAP 只在离线参考模式运行，明确跳过站级限额；
            # 单车上限、资格过滤与完成截断照常执行，超限时长仅作需求参考记录。
            return limited_plan, changed

        if total_power > self.capacity_kw + 1e-9:
            changed = True

            if self.capacity_kw <= 0.0:
                limited_plan = {
                    vehicle_id: 0.0
                    for vehicle_id
                    in limited_plan
                }
            else:
                ratio = (
                    self.capacity_kw
                    / total_power
                )
                limited_plan = {
                    vehicle_id: round(
                        power * ratio,
                        6,
                    )
                    for vehicle_id, power
                    in limited_plan.items()
                }

        # 等比缩放后逐项保留6位小数，仍可能让总和高于容量：例如9辆车共享60kW时
        # 每辆6.666667，合计60.000003；23辆车时甚至会出现"十进制正好60、浮点求和
        # 却是60.00000000000001"的情况。A 的 apply_validated_plan 对
        # "总功率 > 站级容量"零容忍（不带任何容差），所以这里必须真正压回容量以内。
        #
        # 关键点：不能只减去"超出量"再四舍五入——当超出量小于6位小数的舍入步长
        # (1e-6)时那是空操作，循环永远不会收敛。这里改为每次至少扣掉一个完整步长，
        # 并用 floor 保证数值严格下降，最多几轮就能收敛。
        for _ in range(16):
            total_power = math.fsum(limited_plan.values())
            if total_power <= self.capacity_kw:
                break
            changed = True
            largest = max(limited_plan, key=lambda key: limited_plan[key])
            step = max(total_power - self.capacity_kw, 1e-6)
            reduced = max(limited_plan[largest] - step, 0.0)
            limited_plan[largest] = math.floor(reduced * 1e6) / 1e6

        return limited_plan, changed

    def update_local_state(self, snapshot):
        """
        更新网关掌握的本地权威状态。

        如果容量或车辆状态变化导致当前计划不安全，
        立即重新裁剪当前计划（容量突降保护）。
        """
        if not isinstance(snapshot, dict):
            raise ValueError(
                "snapshot must be a dictionary"
            )

        previous_capacity_kw = self.capacity_kw

        new_capacity = self._nonnegative_float(
            snapshot.get(
                "capacity_kw",
                self.capacity_kw,
            ),
            "capacity_kw",
        )

        vehicles = snapshot.get(
            "vehicles",
            [],
        )

        if not isinstance(vehicles, list):
            raise ValueError(
                "vehicles must be a list"
            )

        local_vehicles = {}

        for vehicle in vehicles:
            if not isinstance(vehicle, dict):
                raise ValueError(
                    "each vehicle must be a dictionary"
                )

            if "id" not in vehicle:
                raise ValueError(
                    "vehicle id is required"
                )

            vehicle_id = vehicle["id"]

            max_power_kw = (
                self._nonnegative_float(
                    vehicle.get(
                        "max_power_kw",
                        6.0,
                    ),
                    "max_power_kw",
                )
            )

            normalized_vehicle = dict(vehicle)
            normalized_vehicle[
                "max_power_kw"
            ] = max_power_kw

            local_vehicles[vehicle_id] = (
                normalized_vehicle
            )

        old_plan = deepcopy(
            self.current_plan
        )

        self.capacity_kw = new_capacity
        self.local_vehicles = local_vehicles

        clipped_plan, changed = (
            self._apply_execution_limits(
                old_plan
            )
        )

        self.current_plan = clipped_plan

        status = (
            "STATE_UPDATED_CLIPPED"
            if changed
            else "STATE_UPDATED"
        )

        logger.info(
            "[本地状态更新] "
            f"容量={self.capacity_kw}kW，"
            f"车辆数={len(local_vehicles)}，"
            f"当前计划={self.current_plan}"
        )

        self._record("local_state_updated", {
            "previous_capacity_kw": previous_capacity_kw,
            "capacity_kw": self.capacity_kw,
            "vehicle_count": len(local_vehicles),
            "previous_plan": old_plan,
            "applied_plan": deepcopy(clipped_plan),
            "status": status,
        }, sim_time=snapshot.get("sim_time_utc"))

        return {
            "status": status,
            "plan": deepcopy(
                self.current_plan
            ),
        }

    def _remember_successful_command(
        self,
        command_id,
        result,
    ):
        if command_id is not None:
            cache_key = str(command_id)
            self.command_results[cache_key] = deepcopy(
                result
            )

        return result

    # ------------------------------------------------- 第13章：A侧计划消息入口

    def receive_public_plan(self, message):
        """接收 ``ev/site/command`` 消息体（``PowerPlan.to_dict()``），返回回执字典。

        回执字段：``command_id``、``snapshot_seq``、``plan_version``、``status``、
        ``accepted_power_kw``、``requested_power_kw``、``reason``、``gateway_mode``、
        ``duplicate``。``duplicate=True`` 表示命中缓存，调用方**不得**再次提交给设备。
        """
        if not isinstance(message, dict):
            return self._reject_message(
                None, "计划消息必须是字典", None, None)

        if set(message) != PLAN_MESSAGE_FIELDS:
            return self._reject_message(
                message.get("command_id"),
                "计划消息字段必须与白名单完全一致，不接受额外字段或缺字段",
                message.get("snapshot_seq"), message.get("plan_version"))

        command_id = message["command_id"]
        if not isinstance(command_id, str) or not command_id.strip():
            return self._reject_message(
                None, "command_id必须是非空字符串", None, None)

        if message["schema_version"] != 1 or isinstance(message["schema_version"], bool):
            return self._reject_message(
                command_id, "不支持的schema_version", None, None)

        if self.run_id is not None and message["run_id"] != self.run_id:
            return self._reject_message(
                command_id, "run_id与当前运行不匹配，拒绝旧运行的命令",
                message["snapshot_seq"], message["plan_version"])

        snapshot_seq = message["snapshot_seq"]
        plan_version = message["plan_version"]

        if type(snapshot_seq) is not int or snapshot_seq <= 0:
            return self._reject_message(
                command_id, "snapshot_seq必须是正整数", None, plan_version)

        if type(plan_version) is not int or plan_version <= 0:
            return self._reject_message(
                command_id, "plan_version必须是正整数", snapshot_seq, None)

        cache_key = str(command_id)

        if cache_key in self.command_results:
            cached = deepcopy(self.command_results[cache_key])
            same_plan = (
                self.command_payloads.get(cache_key) == _digest(message))
            if not same_plan:
                return self._reject_message(
                    command_id,
                    "command_id已被不同的计划内容使用过，拒绝执行（同ID不同内容）",
                    snapshot_seq, plan_version)
            logger.info(
                f"收到重复命令({cache_key})，返回首次执行回执。")
            cached["duplicate"] = True
            self.last_ack = cached
            self._record("cloud_plan_duplicate", {
                "snapshot_version": snapshot_seq,
                "plan_version": plan_version,
                "command_id": command_id,
            }, sim_time=message.get("valid_from_sim"))
            return cached

        if self.mode == "FALLBACK":
            return self._reject_message(
                command_id, "Gateway is in FALLBACK mode",
                snapshot_seq, plan_version)

        if self.mode == "RESYNC" and snapshot_seq <= self.latest_version:
            return self._reject_message(
                command_id,
                "RESYNC requires a newer snapshot version: "
                f"{snapshot_seq} <= {self.latest_version}",
                snapshot_seq, plan_version)

        if (
            self.pending_snapshot_version is not None
            and snapshot_seq < self.pending_snapshot_version
        ):
            return self._reject_message(
                command_id,
                f"Plan version {snapshot_seq} is older than pending snapshot "
                f"{self.pending_snapshot_version}",
                snapshot_seq, plan_version)

        if snapshot_seq < self.latest_version:
            return self._reject_message(
                command_id,
                f"Old version {snapshot_seq} < {self.latest_version}",
                snapshot_seq, plan_version)

        if plan_version <= self.latest_plan_version:
            return self._reject_message(
                command_id,
                f"plan_version必须严格递增：{plan_version} <= "
                f"{self.latest_plan_version}",
                snapshot_seq, plan_version)

        requested_plan, error = self._validate_plan(message["power_kw"])

        if error is not None:
            return self._reject_message(
                command_id, error, snapshot_seq, plan_version)

        execution_plan, was_clipped = self._apply_execution_limits(requested_plan)

        self.latest_version = snapshot_seq
        self.latest_plan_version = plan_version
        self._clear_pending_wait()
        self.current_plan = deepcopy(execution_plan)

        status = "ACCEPTED_CLIPPED" if was_clipped else "ACCEPTED"

        ack = {
            "schema_version": 1,
            "run_id": message["run_id"],
            "command_id": command_id,
            "snapshot_seq": snapshot_seq,
            "plan_version": plan_version,
            "status": status,
            "requested_power_kw": deepcopy(requested_plan),
            "accepted_power_kw": deepcopy(execution_plan),
            "reason": "Execution limits were applied." if was_clipped else None,
            "gateway_mode": self.mode,
            "site_cap_enforced": self.enforce_site_cap,
            "source": "cloud",
            "duplicate": False,
        }

        self.command_results[cache_key] = deepcopy(ack)
        self.command_payloads[cache_key] = _digest(message)
        self.last_ack = ack

        logger.info(
            f"接收云端计划(V{snapshot_seq}, plan_version={plan_version})，"
            f"实际执行计划: {execution_plan}"
        )

        self._record("cloud_plan_accepted", {
            "snapshot_version": snapshot_seq,
            "plan_version": plan_version,
            "command_id": command_id,
            "requested_plan": deepcopy(requested_plan),
            "applied_plan": deepcopy(execution_plan),
            "status": status,
        }, sim_time=message.get("valid_from_sim"))

        self._finish_resync_if_needed()
        ack["gateway_mode"] = self.mode

        return ack

    def _reject_message(self, command_id, reason, snapshot_seq,
                        plan_version):
        """统一构造拒绝回执；拒绝不入命令缓存，允许同一ID随后改正重试。"""
        ack = {
            "schema_version": 1,
            "run_id": self.run_id,
            "command_id": command_id,
            "snapshot_seq": snapshot_seq,
            "plan_version": plan_version,
            "status": "REJECTED",
            "requested_power_kw": {},
            "accepted_power_kw": {},
            "reason": reason,
            "gateway_mode": self.mode,
            # 与受理回执保持同一套字段，避免C按不同结构解析两种回执。
            "site_cap_enforced": self.enforce_site_cap,
            "source": "gateway",
            "duplicate": False,
        }

        logger.warning(f"拒绝云端计划: {reason}")

        self._record("cloud_plan_rejected", {
            "snapshot_version": snapshot_seq,
            "plan_version": plan_version,
            "command_id": command_id,
            "reason": reason,
        })

        self.last_ack = ack
        return ack

    # ------------------------------------------------------------ 兼容入口（B/C联调）

    def receive_cloud_plan(
        self,
        plan,
        snapshot_version,
        command_id=None,
    ):
        cache_key = (
            None
            if command_id is None
            else str(command_id)
        )

        if (
            cache_key is not None
            and cache_key in self.command_results
        ):
            logger.info(
                f"收到重复命令({cache_key})，"
                "返回首次执行回执。"
            )
            return deepcopy(
                self.command_results[cache_key]
            )

        if self.mode == "FALLBACK":
            logger.warning(
                f"收到云端计划(V{snapshot_version})，"
                "但当前处于断网模式，拒绝执行。"
            )
            return {
                "status": "REJECTED",
                "reason": (
                    "Gateway is in FALLBACK mode"
                ),
            }

        if (
            self.mode == "RESYNC"
            and snapshot_version <= self.latest_version
        ):
            reason = (
                "RESYNC requires a newer snapshot "
                f"version: {snapshot_version} "
                f"<= {self.latest_version}"
            )
            logger.warning(reason)
            return {
                "status": "REJECTED",
                "reason": reason,
            }

        if (
            self.pending_snapshot_version is not None
            and snapshot_version
            < self.pending_snapshot_version
        ):
            reason = (
                f"Plan version {snapshot_version} "
                "is older than pending snapshot "
                f"{self.pending_snapshot_version}"
            )
            logger.warning(reason)
            return {
                "status": "REJECTED",
                "reason": reason,
            }

        if snapshot_version < self.latest_version:
            logger.warning(
                f"收到过期计划(V{snapshot_version})，"
                f"当前版本为V{self.latest_version}，"
                "已丢弃。"
            )
            return {
                "status": "REJECTED",
                "reason": (
                    f"Old version {snapshot_version} "
                    f"< {self.latest_version}"
                ),
            }

        validated_plan, error = self._validate_plan(
            plan
        )

        if error is not None:
            logger.warning(
                f"拒绝无效云端计划: {error}"
            )
            self._record("cloud_plan_rejected", {
                "snapshot_version": snapshot_version,
                "command_id": command_id,
                "requested_plan": deepcopy(plan),
                "reason": error,
            })
            return {
                "status": "REJECTED",
                "reason": error,
            }

        execution_plan, was_clipped = (
            self._apply_execution_limits(
                validated_plan
            )
        )

        self.latest_version = snapshot_version
        self._clear_pending_wait()
        self.current_plan = deepcopy(
            execution_plan
        )

        logger.info(
            f"接收云端计划(V{snapshot_version})，"
            f"实际执行计划: {execution_plan}"
        )

        if was_clipped:
            result = {
                "status": "ACCEPTED_CLIPPED",
                "plan": execution_plan,
                "msg": (
                    "Execution limits were applied."
                ),
            }
        else:
            result = {
                "status": "ACCEPTED",
                "plan": execution_plan,
            }

        self._record("cloud_plan_accepted", {
            "snapshot_version": snapshot_version,
            "command_id": command_id,
            "requested_plan": deepcopy(validated_plan),
            "applied_plan": deepcopy(execution_plan),
            "status": result["status"],
        })

        self._finish_resync_if_needed()

        return self._remember_successful_command(
            command_id,
            result,
        )

    # ---------------------------------------------------------- 断云本地接管

    def get_local_schedule(self, snapshot):
        if self.mode != "FALLBACK":
            return None

        plan = schedule_edf(snapshot)

        validated_plan, error = self._validate_plan(
            plan
        )

        if error is not None:
            logger.error(
                "[边缘自治] EDF返回无效计划: "
                f"{error}"
            )
            return None

        execution_plan, _ = (
            self._apply_execution_limits(
                validated_plan
            )
        )

        self.current_plan = deepcopy(
            execution_plan
        )

        logger.info(
            "[边缘自治] 本地 EDF "
            f"调度计算结果: {execution_plan}"
        )

        self._record("local_schedule", {
            "strategy": "restricted_edf",
            "applied_plan": deepcopy(execution_plan),
            "capacity_kw": self.capacity_kw,
        })

        return execution_plan
