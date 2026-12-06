"""FastAPI, MQTT validation and single-owner persistence for C."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
import json
import logging
import math
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

import cvxpy as cp
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from src.cloud.messages import Ack, Control, ControlAck, ControlRequest, Event, Execution, Heartbeat, ID, Session
from src.cloud.mqtt import Bus
from src.cloud.scheduling import build_plan, scheduler
from src.cloud.store import Store, TABLE_VIEWS
from src.common.config import config_summary, load_config
from src.algorithms import RESTRICTED_STRATEGIES
from src.algorithms import schedule as solve_plan
from src.common.schemas import PublicSnapshot, PublicVehicle, utc_time
from src.data.synthetic import read_manifest
from src.experiments.records import archive, make_bundle
from ui.components_b import load_metrics
from src.experiments.online_metrics import formal_runtime_metrics

logger = logging.getLogger(__name__)
RECORDS = ("snapshot", "execution", "command", "ack", "event", "session", "solver")

SCENARIO_STRATEGIES = tuple(name for name in RESTRICTED_STRATEGIES)
SCENARIO_STATES = ("WAITING", "QUEUED", "CHARGING", "TARGET_MET")


class ScenarioVehicleIn(BaseModel):
    """自由仿真的单个会话：只要后端求解所需的公开字段。"""
    session_id: ID
    remaining_kwh: float = Field(ge=0)
    steps_left: int = Field(ge=0)
    max_power_kw: float = Field(gt=0)
    state: Literal["WAITING", "QUEUED", "CHARGING", "TARGET_MET"] = "QUEUED"


class ScenarioPlanRequest(BaseModel):
    """自由仿真的求解请求：容量 + 策略 + 当前在站会话。"""
    capacity_kw: float = Field(ge=0)
    strategy: str
    step_seconds: int = Field(default=60, ge=10, le=3600)
    vehicles: list[ScenarioVehicleIn] = Field(default_factory=list)


def scenario_snapshot(request: ScenarioPlanRequest, now: str) -> PublicSnapshot | None:
    """把请求投影成一份公开快照；没有可调度会话时返回 None。"""
    vehicles = []
    for index, item in enumerate(request.vehicles):
        if item.state in ("WAITING", "TARGET_MET") or item.remaining_kwh <= 0:
            continue
        depart = datetime.fromtimestamp(
            datetime.fromisoformat(now.replace("Z", "+00:00")).timestamp()
            + max(1, item.steps_left) * request.step_seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        vehicles.append(PublicVehicle(
            session_id=item.session_id, station_id=f"P{index + 1:02d}",
            connection_time_utc=now, target_energy_kwh=item.remaining_kwh,
            delivered_energy_kwh=0.0, requested_departure_utc=depart,
            max_power_kw=item.max_power_kw,
            state="QUEUED" if item.state == "CHARGING" else item.state))
    if not vehicles:
        return None
    return PublicSnapshot(run_id="scenario", snapshot_seq=1, sim_time_utc=now,
                          capacity_kw=request.capacity_kw,
                          control_period_seconds=request.step_seconds,
                          vehicles=tuple(vehicles))


def clip_scenario_plan(request: ScenarioPlanRequest, plan: dict[str, float]) -> dict[str, float]:
    """按容量、单车上限、剩余缺口裁剪；只保留可调度会话。"""
    limits = {item.session_id: item for item in request.vehicles}
    remaining_capacity = max(0.0, float(request.capacity_kw))
    clipped: dict[str, float] = {}
    for session_id, item in limits.items():
        if item.state in ("WAITING", "TARGET_MET") or item.remaining_kwh <= 0:
            continue
        wanted = max(0.0, float(plan.get(session_id, 0.0)))
        power = min(wanted, item.max_power_kw, remaining_capacity)
        remaining_capacity -= power
        if power <= 0.0:
            continue          # 容量已分配完的车不进入计划，前端按 0 处理
        clipped[session_id] = round(power, 6)
    return clipped


def solve_scenario_plan(request: ScenarioPlanRequest, *, solver=solve_plan) -> dict:
    """无状态求解：不写库、不落事件、不产生 run；求解失败降级为 EDF 并标注。"""
    if request.strategy not in SCENARIO_STRATEGIES:
        raise ValueError(f"strategy 必须是 {SCENARIO_STRATEGIES} 之一")
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    snapshot = scenario_snapshot(request, now)
    if snapshot is None:
        return {"plan": {}, "used_fallback": False}
    try:
        plan = solver(request.strategy, snapshot)
        used_fallback = False
    except Exception:  # noqa: BLE001 - 求解失败必须降级而不是 500
        logger.warning("scenario plan 求解失败，降级为 EDF：%s", request.strategy)
        plan = solver("edf", snapshot)
        used_fallback = True
    return {"plan": clip_scenario_plan(request, plan or {}), "used_fallback": used_fallback}




class Cloud:
    def __init__(self, config, *, fixture=False):
        self.config = config
        self.mode = "fixture" if fixture else config["data_mode"]
        self.strategy = "fixture_share" if fixture else config["strategy"]
        self.source_provenance = {"kind": "artificial_fixture"}
        if self.mode == "real":
            manifest = json.loads(config["paths"]["manifest"].read_text(encoding="utf-8-sig"))
            self.source_provenance = {"kind": "official_historical_sessions",
                "source_url": manifest["source_url"], "source_sha256": manifest["source_sha256"],
                "source_file": manifest["source_file"],
                "source_record_count": manifest["summary"]["source_record_count"],
                "query_window_utc": manifest["summary"]["query_window_utc"]}
            receipt = config["paths"]["raw_data"].with_name(config["paths"]["raw_data"].name + ".source.json")
            if receipt.is_file():
                value = json.loads(receipt.read_text(encoding="utf-8"))
                if value.get("raw_sha256") == manifest["source_sha256"] and value.get("pagination_complete") is True:
                    self.source_provenance.update(acquisition="official_API", page_count=value["page_count"],
                        downloaded_at_utc=value["downloaded_at_utc"], pagination_complete=True)
        elif self.mode == "synthetic":
            self.source_provenance = dict(config["synthetic_source"])
        self.strategy_error = None
        try:
            self.schedule = scheduler(self.strategy)
        except (ValueError, ImportError) as exc:
            self.strategy_error = str(exc)
            self.schedule = None
        self.store = Store(config["paths"]["database"])
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cloud-sqlite")
        self.edge_heartbeat = (float("-inf"), False, None)
        self.bus = Bus(config, {"telemetry": 1, "ack": 1, "heartbeat": 0, "control_ack": 1}, self.receive)

    async def call(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.worker, fn, *args)

    async def read(self, fn):
        def read_snapshot():
            with self.store.reader() as store:
                return fn(store)
        return await asyncio.to_thread(read_snapshot)

    def receive(self, topic, payload):
        if topic == "heartbeat":
            self.handle(topic, payload)
        else:
            self.worker.submit(self.handle, topic, payload)

    def handle(self, topic, payload):
        try:
            if topic == "heartbeat":
                heartbeat = Heartbeat.model_validate(payload)
                if heartbeat.role == "edge":
                    self.edge_heartbeat = (monotonic(), "run_id" in payload, heartbeat.run_id)
                return
            if topic == "control_ack":
                self.store.confirm(ControlAck.model_validate(payload).model_dump())
                return
            history = False
            journal_seq = None
            if "kind" in payload:
                if set(payload) - {"kind", "payload", "history", "journal_seq"} or type(payload.get("history", False)) is not bool:
                    raise ValueError("Unexpected telemetry envelope")
                kind = payload["kind"]
                history = payload.get("history", False)
                journal_seq = payload.get("journal_seq")
                if journal_seq is not None and (type(journal_seq) is not int or journal_seq <= 0):
                    raise ValueError("journal_seq must be a positive integer")
                payload = payload["payload"]
            else:
                kind = "ack" if topic == "ack" else "execution" if "execution_seq" in payload else "snapshot"
            if (topic == "ack") != (kind == "ack"):
                raise ValueError("Message kind does not match its MQTT topic")
            snap = None
            if kind == "execution":
                report = Execution.model_validate(payload)
                self.store.put(kind, report.execution_seq, report.execution_seq, report.model_dump(), self.mode)
            elif kind == "event":
                event = Event.model_validate(payload)
                self.store.put(kind, event.event_seq, event.event_seq, event.model_dump(), self.mode)
            elif kind == "session":
                settled = Session.model_validate(payload)
                self.store.put(kind, settled.session.session_id, settled.session_seq,
                               settled.model_dump(), self.mode)
            elif kind == "ack":
                ack = Ack.model_validate(payload)
                self.store.put(kind, ack.command_id, ack.snapshot_seq, ack.model_dump(), self.mode)
            elif kind == "snapshot":
                snap = PublicSnapshot.from_dict(payload)
                self.store.put(kind, snap.snapshot_seq, snap.snapshot_seq, snap.to_dict(), self.mode)
            else:
                raise ValueError("Unknown telemetry kind")
            if self.mode in {"real", "synthetic"}:
                self.store.put("provenance", "source", 0,
                               dict(self.source_provenance, run_id=payload["run_id"]), self.mode)
            if journal_seq is not None:
                run_id = payload["run_id"]
                through = self.store.journal_record(run_id, journal_seq)
                self.bus.publish("sync", {"run_id": run_id, "through_seq": through})
            if snap is not None and not history:
                self.dispatch(snap)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            logger.warning("Rejected %s message: %s", topic, exc)
        except Exception:
            logger.exception("Failed processing MQTT %s", topic)

    def dispatch(self, snapshot):
        latest = self.store.latest(snapshot.run_id, "snapshot")
        if latest["snapshot_seq"] != snapshot.snapshot_seq:
            return
        event = self.store.latest(snapshot.run_id, "event")
        if event and (event["event_type"] in {"paused", "finished"} or event["mode"] == "FALLBACK"):
            return
        saved = self.store.command(snapshot.run_id, snapshot.snapshot_seq)
        if saved is None and self.schedule is not None:
            plan = build_plan(snapshot, self.schedule)
            saved = plan.to_dict()
            metadata = getattr(self.schedule, "last_metadata", None)
            if metadata is not None:
                self.store.put("solver", plan.snapshot_seq, plan.snapshot_seq,
                               dict(metadata, run_id=plan.run_id, snapshot_seq=plan.snapshot_seq,
                                    sim_time_utc=snapshot.sim_time_utc), self.mode)
            self.store.put("command", plan.snapshot_seq, plan.snapshot_seq, saved, self.mode)
        if saved is not None:
            self.bus.publish("command", saved, qos=self.config["mqtt"]["command_qos"])

    def edge_online(self):
        stale_after = max(5.0, 2 * self.config["reply_timeout_wall_seconds"])
        return self.bus.ready and monotonic() - self.edge_heartbeat[0] < stale_after

    def state(self, run_id, *, store=None):
        store = self.store if store is None else store
        _, edge_run_known, edge_run_id = self.edge_heartbeat
        run_id = run_id or edge_run_id or store.latest_run()
        snapshot = store.latest(run_id, "snapshot")
        report = store.latest(run_id, "execution")
        event = store.latest(run_id, "event")
        online = self.edge_online()
        return {"run_id": run_id, "data_mode": store.run(run_id) or self.mode,
                "edge_online": online, "stale": not online, "status": store.run_status(run_id),
                "edge_run_known": edge_run_known, "edge_run_id": edge_run_id,
                "mode": event["mode"] if event else None, "snapshot": snapshot, "execution": report,
                "journal_through_seq": store.progress(run_id)}

    def request(self, action, request):
        if action != "start" and request.run_id is None:
            raise ValueError("run_id is required")
        if action == "capacity" and request.capacity_kw is None:
            raise ValueError("capacity_kw is required")
        if action == "cloud-link" and request.duration_sim_seconds is None:
            raise ValueError("duration_sim_seconds is required")
        saved = self.store.control_request(request.request_id)
        run_id = request.run_id or (saved[0]["run_id"] if saved else uuid4().hex)
        payload = Control(**request.model_dump(exclude={"run_id"}), run_id=run_id, action=action).model_dump()
        result = self.store.control(payload)
        if result is not None:
            return dict(result, status="confirmed" if result["accepted"] else "rejected")
        if not self.bus.publish("control", payload, qos=self.config["mqtt"]["command_qos"]):
            raise ConnectionError("Broker is unavailable")
        return {"request_id": request.request_id, "run_id": run_id, "status": "pending"}

    def records(self, run_id, *, store=None, kinds=RECORDS):
        store = self.store if store is None else store
        mode = store.run(run_id)
        if mode is None:
            raise LookupError(run_id)
        records = {kind: store.read(run_id, kind) for kind in kinds}
        records["_journal"] = store.journal_status(run_id)
        records["_provenance"] = store.latest(run_id, "provenance") or {}
        return mode, records


async def heartbeat(cloud):
    while True:
        cloud.bus.publish("heartbeat", {"role": "cloud", "wall_time": datetime.now(UTC).isoformat()}, qos=0)
        await asyncio.sleep(1)


def runtime_metrics(mode, records, energy_tolerance_kwh=0.1):
    reports = records["execution"]
    latest = max(reports, key=lambda row: row["execution_seq"], default=None)
    anchor = utc_time(latest["sim_time_utc"]) if latest else None
    current = {row["session_id"]: row for row in latest["vehicles"]} if latest else {}
    closed_packets = [row for row in records.get("session", [])
                      if anchor is not None and
                      utc_time(row["session"]["actual_disconnect_observed_utc"]) <= anchor]
    closed = {row["session"]["session_id"]: row["session"] for row in closed_packets}
    seen = {vehicle["session_id"]
            for kind in ("snapshot", "execution") for row in records.get(kind, [])
            if anchor is not None and utc_time(row["sim_time_utc"]) <= anchor
            for vehicle in row["vehicles"]}
    missing = seen - current.keys() - closed.keys()
    overlap = current.keys() & closed.keys()
    sequences = {row["session_seq"] for row in closed_packets}
    complete_sessions = not sequences or sequences == set(range(1, max(sequences) + 1))
    journal_complete = records.get("_journal", {}).get("complete", False)
    # 累计值直接取A的设备状态与最终结算，绝不再次积分功率，也不读原始历史电量。
    delivered = math.fsum([row["delivered_energy_kwh"] for row in closed.values()]
                          + [row["delivered_energy_kwh"] for sid, row in current.items() if sid not in closed])
    return {"data_mode": mode, "peak_kw": max((row["site_power_kw"] for row in reports), default=None),
            "execution_count": len(reports), "formal_metrics": formal_runtime_metrics(
                records, energy_tolerance_kwh=energy_tolerance_kwh),
            "delivered_energy_kwh": delivered,
            "energy_is_exact": latest is not None and not missing and not overlap
                               and complete_sessions and journal_complete,
            "closed_session_count": len(closed), "active_session_count": len(current.keys() - closed.keys()),
            "unsettled_session_count": len(missing), "journal_complete": journal_complete,
            "energy_as_of_sim_time_utc": latest["sim_time_utc"] if latest else None}


def create_app(config=None, *, fixture=False):
    @asynccontextmanager
    async def lifespan(app):
        cloud = Cloud(config or load_config(), fixture=fixture)
        app.state.cloud = cloud
        await cloud.call(cloud.store.open)
        cloud.bus.start()
        task = asyncio.create_task(heartbeat(cloud))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            cloud.bus.close()
            await cloud.call(cloud.store.close)
            cloud.worker.shutdown()

    app = FastAPI(title="园区充电调度云端", lifespan=lifespan)

    @app.get("/health")
    async def health():
        cloud = app.state.cloud
        return {"broker": cloud.bus.ready, "edge": cloud.edge_online(), "database": True,
                "solver": cloud.config["solver"], "solver_available": cloud.config["solver"] in cp.installed_solvers(),
                "strategy": cloud.strategy, "strategy_available": cloud.schedule is not None,
                "strategy_error": cloud.strategy_error, "data_mode": cloud.mode,
                "data_source": cloud.source_provenance}

    @app.get("/state")
    async def state(run_id: ID | None = None):
        cloud = app.state.cloud
        return await cloud.read(lambda store: cloud.state(run_id, store=store))

    @app.get("/database/tables/{table}")
    async def database_table(table: str, run_id: ID | None = None, kind: str | None = None,
                             page: Annotated[int, Query(ge=1)] = 1,
                             limit: Annotated[int, Query(ge=1, le=100)] = 25):
        if table not in TABLE_VIEWS:
            raise HTTPException(status_code=404, detail="Unknown table")
        if kind is not None and (table != "records" or kind not in RECORDS):
            raise HTTPException(status_code=422, detail="Unknown record kind")
        return await app.state.cloud.read(
            lambda store: store.table_page(table, run_id=run_id, kind=kind, page=page, limit=limit)
        )

    @app.get("/series")
    async def series(run_id: ID, compact: bool = False):
        cloud = app.state.cloud
        if compact:
            return await cloud.read(lambda store: store.power_series(run_id))
        return await cloud.read(lambda store: store.read(run_id, "execution"))

    @app.get("/events")
    async def events(run_id: ID, limit: Annotated[int | None, Query(ge=1, le=1000)] = None):
        cloud = app.state.cloud
        def logs(store):
            if store.run(run_id) is None:
                raise HTTPException(404, "Unknown run")
            return {field: store.read(run_id, kind, limit=limit)
                    for field, kind in (("events", "event"), ("acks", "ack"), ("commands", "command"))}
        return await cloud.read(logs)

    @app.get("/metrics")
    async def metrics(run_id: ID):
        cloud = app.state.cloud
        mode, data = await fetch_records(cloud, run_id, kinds=("snapshot", "execution", "session", "solver", "ack"))
        return await asyncio.to_thread(runtime_metrics, mode, data, cloud.config["energy_tolerance_kwh"])

    @app.post("/scenario/plan")
    async def scenario_plan(request: ScenarioPlanRequest):
        """自由仿真专用：给定会话与容量，返回每车 kW；纯函数，不触碰数据库。"""
        try:
            return await asyncio.to_thread(solve_scenario_plan, request)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - 求解器异常转 503，避免前端误判成缺数据
            logger.exception("scenario plan 失败")
            raise HTTPException(503, "求解器不可用，请稍后重试") from exc

    @app.get("/batch/latest")
    async def batch():
        cloud = app.state.cloud
        def read():
            for path in sorted(cloud.config["paths"]["runs_dir"].glob("batch_*_summary.json"), reverse=True):
                summary = json.loads(path.read_text(encoding="utf-8"))
                if summary["data_mode"] == cloud.mode:
                    if cloud.mode == "synthetic" and (summary.get("source") or {}).get("events_sha256") != cloud.source_provenance["events_sha256"]:
                        continue
                    for run in summary.get("runs", []):
                        directory = (path.parent / run["run_id"]).resolve()
                        if directory.parent != path.parent.resolve():
                            continue
                        try:
                            run["metrics"] = load_metrics(directory)
                        except FileNotFoundError:
                            pass
                    return summary
            return {"data_mode": cloud.mode, "runs": []}
        return await asyncio.to_thread(read)

    @app.get("/runs/{run_id}/export")
    async def export(run_id: ID):
        cloud = app.state.cloud
        mode, data = await fetch_records(cloud, run_id)
        cfg = dict(cloud.config, strategy=cloud.strategy)
        if data["snapshot"]:
            first = data["snapshot"][0]
            cfg.update(capacity_kw=first["capacity_kw"], control_period_seconds=first["control_period_seconds"])
        if mode == "fixture":
            case = cfg["project_root"] / "data/fixtures/three_cars_case.json"
            fixture_settings = json.loads(case.read_text(encoding="utf-8-sig"))["model"]
            cfg.update({key: value for key, value in fixture_settings.items() if key != "capacity_kw"})
        content = await asyncio.to_thread(
            lambda: archive(make_bundle(cfg, run_id, mode, data, provenance=data.get("_provenance"),
                                         metrics=runtime_metrics(mode, data, cloud.config["energy_tolerance_kwh"])))
        )
        return Response(content, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{run_id.replace(":", "_")}.zip"'})

    async def submit(action, request):
        cloud = app.state.cloud
        try:
            result = await cloud.call(cloud.request, action, request)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ConnectionError as exc:
            raise HTTPException(503, str(exc)) from exc
        return JSONResponse(result, status_code=202 if result["status"] == "pending" else 200)

    @app.post("/runs/start")
    async def start(request: ControlRequest):
        return await submit("start", request)

    @app.post("/runs/pause")
    async def pause(request: ControlRequest, resume: bool = False):
        return await submit("resume" if resume else "pause", request)

    @app.post("/runs/finish")
    async def finish(request: ControlRequest):
        return await submit("finish", request)

    @app.post("/site/capacity")
    async def capacity(request: ControlRequest):
        return await submit("capacity", request)

    @app.post("/site/cloud-link")
    async def link(request: ControlRequest):
        return await submit("cloud-link", request)

    return app


async def fetch_records(cloud, run_id, *, kinds=RECORDS):
    try:
        return await cloud.read(lambda store: cloud.records(run_id, store=store, kinds=kinds))
    except LookupError as exc:
        raise HTTPException(404, "Unknown run") from exc


app = create_app()


def main():
    parser = argparse.ArgumentParser(description="启动或检查 C 云端")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--check-config", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fixture", action="store_true", help="使用明确标记的三车验收策略")
    modes.add_argument("--synthetic-input", type=Path, help="模拟数据目录；云端仅加载来源清单")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.check_config:
        print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
        return
    import uvicorn

    if args.synthetic_input is not None:
        try:
            source = read_manifest(args.synthetic_input)
            config = dict(config, data_mode="synthetic", synthetic_source=source,
                          site_id="synthetic_park", seed=source["seed"],
                          paths=dict(config["paths"], database=config["paths"]["runs_dir"] / "c-synthetic.sqlite3"))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            parser.error(str(exc))
    uvicorn.run(create_app(config, fixture=args.fixture), host=config["api"]["host"], port=config["api"]["port"])


if __name__ == "__main__":
    main()
