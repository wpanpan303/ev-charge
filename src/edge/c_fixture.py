"""C's local MQTT acceptance peer, driven by A's actual SimulationEngine."""
import argparse
from datetime import UTC, datetime, timedelta
import json
import logging
from pathlib import Path
from queue import Empty, Queue
from time import monotonic

from src.cloud.messages import Control
from src.cloud.mqtt import Bus
from src.cloud.scheduling import build_plan, scheduler
from src.common.config import load_config
from src.common.control import PowerPlan
from src.common.schemas import utc_time
from src.data.normalize import normalize, strict_loads
from src.edge.engine import SimulationEngine


def fixture_engine(config, run_id, *, capacity=None, enforce=True, scenario=None):
    folder = config["project_root"] / "data/fixtures"
    case = strict_loads((folder / "three_cars_case.json").read_text(encoding="utf-8-sig"))
    raw = strict_loads((folder / case["sessions_file"]).read_text(encoding="utf-8-sig"))
    events = normalize(raw)["events"]
    start = min(utc_time(event["effective_at"]) for event in events)
    scenario = scenario or {}
    moment = (start + timedelta(seconds=scenario.get("at_seconds", 0))).isoformat()
    limits = [(moment, scenario["capacity_kw"])] if "capacity_kw" in scenario else []
    if "target_kwh" in scenario:
        original = next(event for event in events if event["session_id"] == scenario["session_id"]
                        and event["event_type"] == "USER_UPDATE")
        events.append(dict(original, event_id=original["event_id"] + ":fixture-update", effective_at=moment,
                           payload=dict(original["payload"], original_modified_at=moment,
                                        target_energy_kwh=scenario["target_kwh"])))
    assumptions = dict(case["model"], enforce_site_cap=enforce)
    if capacity is not None:
        assumptions["capacity_kw"] = capacity
    engine = SimulationEngine(events, run_id=run_id, capacity_events=limits, **assumptions)
    end = max(utc_time(event["effective_at"]) for event in events)
    return engine, end


class FixturePeer:
    def __init__(self, config, step_wall_seconds=1.2, *, engine_factory=fixture_engine,
                 local_schedule=None, plan_executor=None,
                 start_detail="A 三车设备模型，C 验收消息发布器",
                 finish_detail="三车已经完成离站回放", fallback_detail="本地验收 EDF 接管"):
        self.config = config
        self.step_wall_seconds = step_wall_seconds
        self.engine_factory = engine_factory
        # 所有云计划和本地降级计划经过同一个执行接点，供正式B网关注入。
        # plan_executor(model, PowerPlan)必须返回模型当前ExecutionReport。
        self.plan_executor = plan_executor
        self.start_detail, self.finish_detail, self.fallback_detail = start_detail, finish_detail, fallback_detail
        self.inbox = Queue()
        self.bus = Bus(config, {"command": 1, "control": 1, "sync": 1, "heartbeat": 0},
                       lambda name, message: self.inbox.put((name, message)))
        self.model = None
        self.status = "finished"
        self.mode = "CLOUD"
        self.run_id = None
        self.heart = 0.0
        self.next_tick = 0.0
        self.pending = None
        self.cut = None
        self.event_seq = 0
        self.session_seq = 0
        self.completed_published = set()
        self.controls = {}
        self.acks = {}
        self.journal_seq = 0
        self.journal = {}
        self.next_history = 0.0
        self.local_edf = scheduler("fixture_edf") if local_schedule is None else local_schedule

    def execute_plan(self, plan):
        if self.plan_executor is not None:
            return self.plan_executor(self.model, plan)
        return self.model.apply_validated_plan(plan)

    def record(self, name, payload):
        self.journal_seq += 1
        if name == "ack":
            payload = {"kind": "ack", "payload": payload}
        payload = dict(payload, journal_seq=self.journal_seq)
        path = self.config["paths"]["edge_log_dir"] / f"run_{self.run_id}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps({"topic": name, "message": payload}, ensure_ascii=False) + "\n")
        self.journal.setdefault(self.run_id, {})[self.journal_seq] = (name, payload)
        if self.cut is None:
            self.bus.publish(name, payload)

    def report(self):
        # 拔枪时最后一个积分区间已在A模型内结算；只能发布模型已封存的会话。
        # 先发送结算再发送移除车辆后的execution，复用持久journal补传和去重。
        for completed in self.model.completed_sessions():
            sid = completed["session_id"]
            if sid in self.completed_published:
                continue
            self.session_seq += 1
            self.record("telemetry", {"kind": "session", "payload": {
                "run_id": self.run_id, "session_seq": self.session_seq,
                "sim_time_utc": self.model.sim_time_utc,
                "session": {key: completed[key] for key in (
                    "session_id", "station_id", "target_energy_kwh", "delivered_energy_kwh",
                    "actual_disconnect_observed_utc", "state")},
            }})
            self.completed_published.add(sid)
        self.record("telemetry", {"kind": "execution", "payload": self.model.execution_report()})

    def event(self, kind, detail):
        self.event_seq += 1
        self.record("telemetry", {"kind": "event", "payload": {
            "run_id": self.run_id, "event_seq": self.event_seq, "sim_time_utc": self.model.sim_time_utc,
            "event_type": kind, "mode": self.mode, "detail": detail,
        }})

    def start(self, run_id):
        if self.status != "finished":
            raise ValueError("An active run already exists")
        if (self.config["paths"]["edge_log_dir"] / f"run_{run_id}.jsonl").exists():
            raise ValueError("Run already exists")
        self.model, self.end = self.engine_factory(self.config, run_id)
        self.model.start()
        if getattr(self.plan_executor, "is_gateway_adapter", False):
            self.plan_executor.start(self.model)
        self.run_id, self.status, self.mode = run_id, "started", "CLOUD"
        self.pending = self.cut = None
        self.event_seq = 0
        self.session_seq = 0
        self.completed_published = set()
        self.journal_seq = 0
        self.next_tick = monotonic()
        self.event("started", self.start_detail)
        self.report()

    def active_control(self, control):
        if control.run_id != self.run_id or self.status == "finished":
            raise ValueError("No matching active run")
        if control.action == "pause":
            self.status = "paused"
            self.pending = None
            self.model.clear_plan()
            if getattr(self.plan_executor, "is_gateway_adapter", False):
                self.plan_executor.pause(self.model)
            self.event("paused", "仿真暂停")
            self.report()
        elif control.action == "resume":
            self.status = "resumed"
            self.pending = None
            self.next_tick = monotonic()
            self.event("resumed", "仿真继续")
        elif control.action == "finish":
            self.status = "finished"
            self.pending = self.cut = None
            self.model.clear_plan()
            if getattr(self.plan_executor, "is_gateway_adapter", False):
                self.plan_executor.pause(self.model)
            self.event("finished", "运行结束")
            self.report()
        elif control.action == "capacity":
            if control.capacity_kw is None:
                raise ValueError("Capacity is required")
            self.model.set_capacity(control.capacity_kw)
            if getattr(self.plan_executor, "is_gateway_adapter", False):
                self.plan_executor.pause(self.model)
            self.pending = None
            self.next_tick = monotonic()
            self.event("capacity", f"边缘已调整站点容量为 {control.capacity_kw:g} kW")
            self.report()
        elif control.action == "cloud-link":
            if control.duration_sim_seconds is None or self.cut is not None:
                raise ValueError("Invalid or active cloud-link cut")
            self.cut = utc_time(self.model.sim_time_utc) + timedelta(seconds=control.duration_sim_seconds)
            self.mode = "FALLBACK"
            self.pending = None
            self.model.clear_plan()
            if getattr(self.plan_executor, "is_gateway_adapter", False):
                self.plan_executor.sync(self.model)
                self.plan_executor.disconnect("simulated_cloud_link_cut")
            self.next_tick = monotonic()
            self.event("mode", "模拟云链路断开，" + self.fallback_detail)

    def control(self, control):
        if control.request_id not in self.controls:
            try:
                if control.action == "start":
                    self.start(control.run_id)
                else:
                    self.active_control(control)
                accepted, reason = True, "confirmed"
            except ValueError as exc:
                accepted, reason = False, str(exc)
            self.controls[control.request_id] = {
                "run_id": control.run_id, "request_id": control.request_id,
                "accepted": accepted, "reason": reason,
            }
        self.bus.publish("control_ack", self.controls[control.request_id])

    def command(self, plan):
        if getattr(self.plan_executor, "is_gateway_adapter", False):
            return self.gateway_command(plan)
        if self.model is None or self.cut is not None or plan.run_id != self.run_id:
            return
        previous = self.acks.get((plan.run_id, plan.command_id))
        if previous:
            if previous[0] == plan:
                self.bus.publish("ack", previous[1])
            return
        accepted, actual = False, {}
        try:
            if self.status in {"paused", "finished"} or plan.snapshot_seq != self.pending:
                raise ValueError("Inactive or stale snapshot")
            report = self.execute_plan(plan)
            accepted = True
            actual = {v["session_id"]: v["actual_power_kw"] for v in report["vehicles"]}
            reason = "accepted"
            self.report()
        except ValueError as exc:
            reason = str(exc)
        ack = {"run_id": plan.run_id, "command_id": plan.command_id, "snapshot_seq": plan.snapshot_seq,
               "sim_time_utc": self.model.sim_time_utc, "accepted": accepted,
               "reason": reason, "actual_power_kw": actual}
        self.acks[(plan.run_id, plan.command_id)] = plan, ack
        self.record("ack", ack)
        if accepted:
            if self.mode != "CLOUD":
                self.mode = "CLOUD"
                self.event("mode", "新快照对应计划已执行，恢复云调度")
            self.pending = None
            if self.status != "paused":
                self.next_tick = monotonic() + self.step_wall_seconds

    def gateway_command(self, plan):
        if self.model is None:
            return
        result = self.plan_executor.receive_cloud(
            self.model, plan, active=self.status not in {"paused", "finished"} and self.cut is None,
            expected_snapshot=self.pending)
        ack = result["ack"]
        if plan.run_id != self.run_id:
            self.bus.publish("ack", ack)
            return
        if result["report"] is not None:
            self.report()
        self.record("ack", ack)
        if ack["accepted"] and not result["duplicate"]:
            if self.mode != "CLOUD":
                self.mode = "CLOUD"
                self.event("mode", "正式B网关已接受新快照计划，恢复云端调度")
            self.pending = None
            self.next_tick = monotonic() + self.step_wall_seconds

    def advance(self):
        boundary = min(self.end, utc_time(self.model.next_decision_time()))
        if self.cut:
            boundary = min(boundary, self.cut)
        self.model.advance_to(boundary)
        self.report()
        self.next_tick = monotonic()
        if boundary >= self.end:
            self.status, self.cut = "finished", None
            self.event("finished", self.finish_detail)

    def local_step(self):
        if getattr(self.plan_executor, "is_gateway_adapter", False):
            result = self.plan_executor.fallback(self.model)
            self.record("ack", result["ack"])
            self.report()
            self.next_tick = monotonic() + self.step_wall_seconds
            return
        snap = self.model.snapshot()
        self.execute_plan(build_plan(snap, self.local_edf))
        self.report()
        self.next_tick = monotonic() + self.step_wall_seconds

    def flush_history(self, now):
        if self.cut is not None or not self.bus.ready or now < self.next_history:
            return
        for records in self.journal.values():
            for topic, message in tuple(records.values())[:100]:
                if not self.bus.publish(topic, dict(message, history=True)):
                    break
        self.next_history = now + 1

    def tick(self, now):
        if self.cut is None and now >= self.heart:
            self.bus.publish("heartbeat", {
                "role": "edge", "wall_time": datetime.now(UTC).isoformat(),
                "run_id": self.run_id if self.status != "finished" else None,
            }, qos=0)
            self.heart = now + 1
        if self.status in {"paused", "finished"}:
            self.flush_history(now)
            return
        if self.pending is not None:
            expired = (self.plan_executor.check_timeout(now)
                       if getattr(self.plan_executor, "is_gateway_adapter", False) else now >= self.deadline)
            if expired:
                self.pending = None
                self.mode = "FALLBACK"
                self.event("mode", "等待云计划超时，" + self.fallback_detail)
                self.local_step()
            return
        if now < self.next_tick:
            return
        if self.model.execution_report()["command_id"] is not None:
            self.advance()
            return
        if self.cut is not None and utc_time(self.model.sim_time_utc) < self.cut:
            self.local_step()
            return
        if self.cut is not None or self.mode == "FALLBACK":
            self.cut = None
            if getattr(self.plan_executor, "is_gateway_adapter", False):
                self.plan_executor.reconnect()
            self.mode = "RESYNC"
            self.event("mode", "重新同步当前快照")
        snap = self.model.snapshot()
        self.record("telemetry", {"kind": "snapshot", "payload": snap.to_dict()})
        self.pending = snap.snapshot_seq
        if getattr(self.plan_executor, "is_gateway_adapter", False):
            self.plan_executor.begin_wait(self.model, now)
        self.deadline = now + self.config["reply_timeout_wall_seconds"]
        self.flush_history(now)

    def run(self):
        self.bus.start()
        try:
            while True:
                self.tick(monotonic())
                try:
                    topic, payload = self.inbox.get(timeout=0.05)
                    if topic == "control":
                        self.control(Control.model_validate(payload))
                    if topic == "command":
                        self.command(PowerPlan.from_dict(payload))
                    if topic == "sync":
                        records = self.journal.get(payload["run_id"], {})
                        through = payload["through_seq"]
                        if type(through) is int and through >= 0:
                            for seq in tuple(records):
                                if seq <= through:
                                    del records[seq]
                except Empty:
                    continue
                except (ValueError, KeyError, TypeError) as exc:
                    logging.getLogger(__name__).warning("Rejected acceptance peer message: %s", exc)
        finally:
            self.bus.close()


def main():
    parser = argparse.ArgumentParser(description="运行 C 的三车 MQTT 验收发布器")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--step-wall", type=float, default=1.2)
    args = parser.parse_args()
    if not 0 < args.step_wall <= 60:
        parser.error("--step-wall must be between 0 and 60")
    try:
        FixturePeer(load_config(args.config), args.step_wall).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
