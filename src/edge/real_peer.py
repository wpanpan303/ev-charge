"""历史会话与模拟场景的 MQTT 回放，共用设备引擎及正式调度链路。"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
import math
from pathlib import Path

from src.cloud.scheduling import build_plan, scheduler
from src.common.config import config_summary, load_config
from src.common.schemas import PublicSnapshot, PublicVehicle, utc_time
from src.data.synthetic import read_events, read_manifest
from src.edge.c_fixture import FixturePeer
from src.edge.check_model import _real_events
from src.edge.engine import SimulationEngine
from src.edge.b_adapter import BGatewayAdapter


FORMAL_STRATEGIES = {"equal_share", "edf", "rolling_lp"}


def real_engine(config, run_id):
    """每次新run重新核验真实来源；末尾真实拔枪后才结束，不按查询终点截断。"""
    if config["data_mode"] != "real":
        raise ValueError("真实运行端要求data_mode=real，不自动切换人工数据")
    if not config["enforce_site_cap"]:
        raise ValueError("在线真实运行端必须启用站级限额；ASAP参考只能单独离线运行")
    events, _ = _real_events(config)
    return _engine_for_events(config, run_id, events)


def _engine_for_events(config, run_id, events):
    assumptions = {key: config[key] for key in (
        "capacity_kw", "max_vehicle_power_kw", "control_period_seconds", "efficiency", "enforce_site_cap")}
    engine = SimulationEngine(events, run_id=run_id, **assumptions)
    end = max(utc_time(event["effective_at"]) for event in events)
    return engine, end


def _formal_policy(config, name):
    if name not in FORMAL_STRATEGIES:
        raise ValueError("回放只接受正式B策略")
    # 只交给算法一个公开的单车探针，用于识别不可导入/占位/求解失败；
    # 该探针不进入真实引擎、数据库或实验结果，不读取真实私有事件。
    moment = utc_time("2000-01-01T00:00:00Z")
    probe = PublicSnapshot(
        run_id="real_preflight_only", snapshot_seq=1, sim_time_utc=moment.isoformat(),
        capacity_kw=config["capacity_kw"], control_period_seconds=config["control_period_seconds"],
        vehicles=(PublicVehicle(
            session_id="preflight_vehicle", station_id="preflight_station", connection_time_utc=moment.isoformat(),
            target_energy_kwh=1.0, delivered_energy_kwh=0.0,
            requested_departure_utc=(moment + timedelta(hours=1)).isoformat(),
            max_power_kw=config["max_vehicle_power_kw"], state="QUEUED"),))
    try:
        policy = scheduler(name)
        plan = build_plan(probe, policy)
        if (any(value > config["max_vehicle_power_kw"] for value in plan.power_kw.values())
                or math.fsum(plan.power_kw.values()) > config["capacity_kw"] + 1e-9):
            raise ValueError("正式策略公开探针输出越限")
    except (ImportError, AttributeError, NotImplementedError, RuntimeError, TypeError, ValueError, OverflowError) as exc:
        raise RuntimeError(f"正式B策略{name}尚不可运行") from exc
    return policy


def check_formal_replay(config):
    if not config["enforce_site_cap"] or config["strategy"] not in FORMAL_STRATEGIES:
        raise ValueError("在线回放须启用站级限额并使用正式调度策略")
    if config["strategy"] == "rolling_lp" and config["solver"] != "CLARABEL":
        raise ValueError("滚动LP要求求解器配置为CLARABEL")


def preflight_real(config):
    """启动broker前可调用的只读检查：真实来源和正式B算法；不连接MQTT。"""
    if config["data_mode"] != "real" or not config["enforce_site_cap"]:
        raise ValueError("真实演示必须使用real数据模式并启用站级限额")
    if config["strategy"] not in FORMAL_STRATEGIES:
        raise ValueError("真实演示必须明确选择正式B策略")
    events, manifest = _real_events(config)
    for name in dict.fromkeys((config["strategy"], "edf")):
        _formal_policy(config, name)
    return {"status": "passed", "data_mode": "real", "strategy": config["strategy"],
            "fallback_strategy": "edf", "event_count": len(events),
            "source_sha256": manifest["source_sha256"],
            "session_count": manifest["summary"]["accepted_session_count"],
            "conclusion": "真实历史会话来源已校验；使用正式B算法驱动A仿真模型"}


class RealPeer(FixturePeer):
    """复用控制、遥测、唯一时钟和日志；只替换真实引擎工厂与正式策略。

    plan_executor(model, PowerPlan)->ExecutionReport是正式B网关的单一执行接点，
    云计划和本地EDF降级计划均通过它；未注入时仅有A设备自身防御检查，
    不能据此宣称已经完成B的网关裁剪/ACK/恢复验收。
    """

    def __init__(self, config, step_wall_seconds=1.2, *, plan_executor=None, local_schedule=None,
                 synthetic_input=None):
        if synthetic_input is None:
            self.source_summary = preflight_real(config)
            engine_factory = real_engine
            start_detail = "ACN真实历史会话回放（仿真）；正式B策略驱动A设备模型"
            finish_detail = "真实会话已按末尾事件完成回放"
        else:
            check_formal_replay(config)
            source = read_manifest(synthetic_input)
            events = read_events(synthetic_input, source)
            for name in dict.fromkeys((config["strategy"], "edf")):
                _formal_policy(config, name)

            def engine_factory(settings, run_id):
                return _engine_for_events(settings, run_id, events)

            self.source_summary = dict(source, status="passed")
            start_detail = f"模拟数据回放 · {source['profile_label']} · 随机种子 {source['seed']}"
            finish_detail = "模拟会话已全部离站"
        formal_edf = scheduler("edf") if local_schedule is None else local_schedule
        if plan_executor is None:
            plan_executor = BGatewayAdapter(config)
        super().__init__(
            config, step_wall_seconds, engine_factory=engine_factory,
            local_schedule=formal_edf, plan_executor=plan_executor,
            start_detail=start_detail, finish_detail=finish_detail,
            fallback_detail="正式B受限EDF接管")


def main(argv=None):
    parser = argparse.ArgumentParser(description="历史会话和模拟场景的MQTT运行端")
    parser.add_argument("--config", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--real", action="store_true", help="运行来源校验后的真实历史事件")
    mode.add_argument("--synthetic-input", type=Path, help="已生成的模拟事件目录")
    mode.add_argument("--check-config", action="store_true")
    parser.add_argument("--step-wall", type=float, default=1.2)
    args = parser.parse_args(argv)
    if not math.isfinite(args.step_wall) or not 0 < args.step_wall <= 60:
        parser.error("--step-wall必须在0与60秒之间")
    try:
        config = load_config(args.config)
        if args.check_config:
            print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
            return 0
        peer = RealPeer(config, args.step_wall, synthetic_input=args.synthetic_input)
        print(json.dumps(peer.source_summary, ensure_ascii=True), flush=True)
        peer.run()
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"回放运行端启动失败：{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
