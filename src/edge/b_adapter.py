"""将B的正式网关接入A唯一引擎；不启动第二MQTT节点或仿真时钟。"""
from copy import deepcopy
from datetime import timedelta

from src.algorithms.adapter import to_algorithm_view
from src.common.control import PowerPlan
from src.common.schemas import PublicSnapshot, utc_time
from src.edge.event_log import EdgeEventRecorder
from src.edge.gateway import ACCEPTED_STATUSES, EdgeGateway


class BGatewayAdapter:
    """云命令与断云EDF共用B裁判，只有本类向A提交采用后的计划。

    B的完整ACK写b_gateway_<run_id>.jsonl，线上ACK投影为C现有字段。
    C不能在调用本适配器前用自己的命令缓存代替B的幂等/内容校验。
    """

    is_gateway_adapter = True

    def __init__(self, config):
        self.config = config
        self.gateway = None
        self.recorder = None
        self.run_id = None
        self._wire_acks = {}

    @property
    def mode(self):
        return self.gateway.mode if self.gateway is not None else "CLOUD"

    def start(self, model):
        snapshot = model.snapshot()
        self.run_id = snapshot.run_id
        self._wire_acks = {}
        self.recorder = EdgeEventRecorder(
            self.config["paths"]["edge_log_dir"] / f"b_gateway_{self.run_id}.jsonl", self.run_id)
        self.gateway = EdgeGateway(
            capacity_kw=snapshot.capacity_kw,
            reply_timeout_wall_seconds=self.config["reply_timeout_wall_seconds"],
            event_recorder=self.recorder, run_id=self.run_id, enforce_site_cap=True)
        self.sync(model)

    def sync(self, model):
        snapshot = model.snapshot()
        if self.gateway is None or self.run_id != snapshot.run_id:
            self.start(model)
            return snapshot
        # 只投影公开快照；B从不接触引擎私有队列或下一事件时刻。
        snapshot = PublicSnapshot.from_dict(snapshot.to_dict())
        self.gateway.update_local_state(to_algorithm_view(snapshot))
        self.gateway.current_plan = {
            row["session_id"]: row["actual_power_kw"] for row in model.execution_report()["vehicles"]}
        return snapshot

    def begin_wait(self, model, wall_time):
        snapshot = self.sync(model)
        self.gateway.begin_cloud_wait(snapshot.snapshot_seq, wall_time=wall_time)

    def check_timeout(self, wall_time):
        return self.gateway.check_cloud_timeout(wall_time=wall_time)

    def disconnect(self, reason="cloud_link_lost"):
        self.gateway.disconnect_cloud(reason=reason)

    def reconnect(self):
        if self.gateway.mode == "FALLBACK":
            self.gateway.reconnect_cloud()

    def pause(self, model):
        self.sync(model)
        self.gateway._clear_pending_wait()

    def _wire(self, model, plan, raw):
        accepted = raw["status"] in ACCEPTED_STATUSES | {"LOCAL_ACCEPTED"}
        return {"run_id": plan.run_id, "command_id": plan.command_id,
                "snapshot_seq": plan.snapshot_seq, "sim_time_utc": model.sim_time_utc,
                "accepted": accepted,
                "reason": raw["status"] + (": " + str(raw["reason"]) if raw.get("reason") else ""),
                "actual_power_kw": dict(raw["accepted_power_kw"]) if accepted else {}}

    def _record_ack(self, model, raw):
        self.recorder.append("gateway_ack", deepcopy(raw), sim_time=model.sim_time_utc)

    def _reject(self, model, plan, reason):
        # B公开入口不持有A仿真时钟；在烧掉版本/幂等缓存前补齐当前执行上下文。
        raw = self.gateway._reject_message(plan.command_id, reason, plan.snapshot_seq, plan.plan_version)
        self._record_ack(model, raw)
        return {"ack": self._wire(model, plan, raw), "report": None, "duplicate": False}

    def receive_cloud(self, model, plan, *, active, expected_snapshot):
        snapshot = self.sync(model)
        gateway = self.gateway
        # 先让正式B判定已受理ID的重传/异内容；重传只返回首次ACK，绝不再提交A。
        if plan.command_id in gateway.command_results:
            raw = gateway.receive_public_plan(plan.to_dict())
            self._record_ack(model, raw)
            if raw.get("duplicate"):
                return {"ack": deepcopy(self._wire_acks[plan.command_id]),
                        "report": None, "duplicate": True}
            return {"ack": self._wire(model, plan, raw), "report": None, "duplicate": False}
        if not active:
            return self._reject(model, plan, "设备已暂停或结束，拒绝新计划")
        if plan.run_id != snapshot.run_id or plan.snapshot_seq != snapshot.snapshot_seq:
            return self._reject(model, plan, "计划与A当前运行或公开快照不匹配")
        if plan.snapshot_seq != expected_snapshot:
            return self._reject(model, plan, "当前没有等待此快照的云计划")
        now = utc_time(model.sim_time_utc)
        if not utc_time(plan.valid_from_sim) <= now < utc_time(plan.expires_at_sim):
            return self._reject(model, plan, "计划在当前仿真时刻尚未生效或已过期")
        previous = {name: deepcopy(getattr(gateway, name)) for name in (
            "latest_version", "latest_plan_version", "pending_snapshot_version", "reply_deadline",
            "current_plan", "mode")}
        raw = gateway.receive_public_plan(plan.to_dict())
        if raw["status"] not in ACCEPTED_STATUSES:
            self._record_ack(model, raw)
            return {"ack": self._wire(model, plan, raw), "report": None, "duplicate": False}
        current = {vehicle.session_id for vehicle in snapshot.vehicles}
        adopted = PowerPlan.from_dict(dict(plan.to_dict(), power_kw={
            sid: power for sid, power in raw["accepted_power_kw"].items() if sid in current}))
        try:
            report = model.apply_validated_plan(adopted)
        except ValueError as exc:
            # A拒绝具有原子性：撤销B预受理，不能缓存一条设备从未执行的成功ACK。
            for name, value in previous.items():
                setattr(gateway, name, value)
            gateway.command_results.pop(plan.command_id, None)
            gateway.command_payloads.pop(plan.command_id, None)
            return self._reject(model, plan, "A设备拒绝采用计划：" + str(exc))
        raw = dict(raw, accepted_power_kw={row["session_id"]: row["actual_power_kw"]
                                          for row in report["vehicles"]})
        gateway.command_results[plan.command_id] = deepcopy(raw)
        gateway.last_ack = deepcopy(raw)
        self._record_ack(model, raw)
        wire = self._wire(model, plan, raw)
        self._wire_acks[plan.command_id] = deepcopy(wire)
        return {"ack": wire, "report": report, "duplicate": False}

    def fallback(self, model):
        snapshot = self.sync(model)
        if self.gateway.mode != "FALLBACK":
            self.gateway.disconnect_cloud(reason="local_edf_takeover")
        powers = self.gateway.get_local_schedule(to_algorithm_view(snapshot))
        if powers is None:
            raise ValueError("正式B网关没有生成可执行的本地EDF计划")
        # C云计划默认使用snapshot_seq；本地也共用同一run的递增版本，恢复不可倒退。
        version = max(snapshot.snapshot_seq, self.gateway.latest_plan_version + 1)
        plan = PowerPlan(
            run_id=snapshot.run_id, command_id=f"{snapshot.run_id}:local:{version}",
            snapshot_seq=snapshot.snapshot_seq, plan_version=version,
            valid_from_sim=snapshot.sim_time_utc,
            expires_at_sim=(utc_time(snapshot.sim_time_utc)
                            + timedelta(seconds=snapshot.control_period_seconds)).isoformat(),
            power_kw={sid: powers.get(sid, 0.0) for sid in (v.session_id for v in snapshot.vehicles)})
        report = model.apply_validated_plan(plan)
        self.gateway.latest_version = max(self.gateway.latest_version, snapshot.snapshot_seq)
        self.gateway.latest_plan_version = version
        raw = {"schema_version": 1, "run_id": snapshot.run_id, "command_id": plan.command_id,
               "snapshot_seq": snapshot.snapshot_seq, "plan_version": version,
               "status": "LOCAL_ACCEPTED", "requested_power_kw": dict(powers),
               "accepted_power_kw": {row["session_id"]: row["actual_power_kw"] for row in report["vehicles"]},
               "reason": "cloud unavailable; B gateway restricted EDF", "gateway_mode": self.mode,
               "source": "edge_fallback", "duplicate": False}
        self.gateway.last_ack = deepcopy(raw)
        self._record_ack(model, raw)
        return {"ack": self._wire(model, plan, raw), "report": report, "duplicate": False}

    def __call__(self, model, plan):
        result = self.receive_cloud(model, plan, active=True, expected_snapshot=model.snapshot().snapshot_seq)
        if result["report"] is None:
            raise ValueError(result["ack"]["reason"])
        return result["report"]
