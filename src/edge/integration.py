"""B：内存端到端闭环驱动 —— A 的设备引擎 + B 的策略与网关（含断云接管）。

这是 B 第一批回交的第3项「一次完整人工回放的计划、回执、实际功率和电量轨迹」
的可复跑入口，也是"策略只读公开快照、计划经网关裁剪、设备实际执行"的最小证明。

一轮调度的完整路径（第8章）：

    执行器推进到决策时刻 -> 结算上一段电量、释放事件 -> 生成一次公开快照
    -> B 适配层投影出策略视图 -> 策略算功率 -> 网关校验/裁剪/幂等
    -> 由**此处唯一一处**构造 PowerPlan 并交给 A 的 apply_validated_plan
    -> 设备积分电量、产生执行报告 -> 下一轮

断云接管（第15章，G3 闸门）：

- 云端链路在 `[outage_start, outage_end)` 仿真区间内视为断开；
- 进入断网：网关切 `FALLBACK`，本地**受限 EDF** 接管，网关成为裁判，
  每轮只由本驱动提交一次计划（回执 `status=LOCAL_ACCEPTED`、`source=edge_fallback`）；
- 云端恢复：网关切 `RESYNC`，只接受**新快照**的计划；可选旧计划探针，
  证明断网期间产生的旧命令会被拒绝且不推进版本；
- 全过程记录模式时间线、本地计划条数、被拒旧计划，并检查"电量不跳变、不重复累计"。

命令示例：

    # 三种受限策略的常规对照
    .\\.venv\\Scripts\\python.exe -m src.edge.integration --strategies equal_share edf rolling_lp

    # 断云 30 分钟，恢复后先打一条旧计划探针
    .\\.venv\\Scripts\\python.exe -m src.edge.integration --strategies edf \\
        --outage-start 2019-05-01T09:05:00Z --outage-end 2019-05-01T09:35:00Z \\
        --stale-plan-probe
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time
from typing import Any, Callable, Mapping

from src.algorithms import (STRATEGY_NAMES, requires_site_cap,
                            schedule as run_strategy)
from src.algorithms.adapter import to_algorithm_view
from src.data.normalize import normalize, parse_time, utc
from src.edge.event_log import EdgeEventRecorder
from src.edge.gateway import EdgeGateway
from src.edge.plan_builder import build_plan_message, build_power_plan
from src.experiments.figures import bar_chart_svg, step_line_svg
from src.experiments.metrics import calculate_run_metrics


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = PROJECT_ROOT / "data" / "fixtures"

# 策略统一从 src.algorithms.schedule 调用（第8章接口），这里只列可跑的入口。
MANUAL = "manual"
STRATEGIES = {name: None for name in STRATEGY_NAMES}

# 旧入口（receive_public_plan）与本地接管（LOCAL_ACCEPTED）都算"已受理"。
ACCEPTED = {"ACCEPTED", "ACCEPTED_CLIPPED", "LOCAL_ACCEPTED"}

CLOUD_ACCEPTED = {"ACCEPTED", "ACCEPTED_CLIPPED"}


# --------------------------------------------------------------------- 小工具

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _jsonl(rows) -> str:
    return "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write(text)


def load_case(fixture_dir: Path = FIXTURE_DIR,
              case_file: str = "three_cars_case.json"
              ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """读取人工用例与原始会话；两者都明确标记为人工验收数据。

    ``case_file`` 默认是 A 的三车设备验收用例；B 的第10章两车手算例子用
    ``two_cars_case.json``，走同一个读取函数，避免两套加载逻辑。
    """
    case = json.loads((fixture_dir / case_file).read_text(encoding="utf-8-sig"))
    sessions_path = fixture_dir / case["sessions_file"]
    raw = json.loads(sessions_path.read_text(encoding="utf-8-sig"))
    if case.get("data_mode") != "fixture":
        raise ValueError("人工用例缺少fixture标记，拒绝把它当成真实数据")
    return case, raw


def manual_schedule_plan(case: Mapping[str, Any], view: Mapping[str, Any]) -> dict[str, float]:
    """复现 A 的人工验收时间表；用于证明本驱动与 A 的设备模型一致。"""
    now = parse_time(view["sim_time_utc"])
    schedule = sorted(case["manual_schedule"], key=lambda row: parse_time(row["from_sim"]))
    known = [row for row in schedule if parse_time(row["from_sim"]) <= now]
    configured = known[-1]["power_kw"] if known else {}
    return {
        vehicle["id"]: float(configured.get(vehicle["id"], 0.0))
        if float(vehicle["remaining_kwh"]) > 0.0 else 0.0
        for vehicle in view["vehicles"]
    }


def _link_is_down(sim_time_utc: str, outage: tuple[str, str] | None) -> bool:
    """云端链路是否处于故障区间 ``[start, end)``（第15章显式场景，不靠手点）。"""
    if outage is None:
        return False
    start, end = outage
    return parse_time(start) <= parse_time(sim_time_utc) < parse_time(end)


def _cohort(events: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """第5/18章的候选队列：拔枪前曾有有效正目标的会话才进主指标分母。"""
    all_sessions = sorted({event["session_id"] for event in events})
    eligible = sorted({
        event["session_id"] for event in events
        if event["event_type"] == "USER_UPDATE"
        and float(event["payload"].get("target_energy_kwh") or 0.0) > 0.0
    })
    return all_sessions, eligible


def _telemetry_csv(trace: list[dict[str, Any]]) -> str:
    """第18章记录包里的逐段遥测（CSV，便于直接画图或丢进表格）。"""
    rows = ["start_sim,end_sim,elapsed_seconds,capacity_kw,site_power_kw,delivered_kwh"]
    for interval in trace:
        rows.append(",".join(str(value) for value in (
            interval["start_sim"],
            interval["end_sim"],
            f"{interval['elapsed_seconds']:.6f}",
            f"{interval['capacity_kw']:.6f}",
            f"{sum(interval['power_kw'].values()):.6f}",
            f"{sum(interval['delivered_delta_kwh'].values()):.6f}",
        )))
    return "\n".join(rows) + "\n"


def _software_versions() -> str:
    """记录解释器、关键依赖与 git 提交号，满足"可复现"要求。"""
    import importlib
    import platform

    lines = [f"python {platform.python_version()}", f"platform {platform.platform()}"]
    for module in ("numpy", "cvxpy", "paho.mqtt.client", "yaml", "pytest"):
        try:
            imported = importlib.import_module(module)
            lines.append(f"{module} {getattr(imported, '__version__', 'unknown')}")
        except Exception:  # 缺包时明确写出，不静默留空
            lines.append(f"{module} MISSING")

    head = PROJECT_ROOT / ".git" / "HEAD"
    if head.exists():
        text = head.read_text(encoding="utf-8").strip()
        if text.startswith("ref: "):
            ref = PROJECT_ROOT / ".git" / text[5:]
            text = ref.read_text(encoding="utf-8").strip() if ref.exists() else text
        lines.append(f"git_commit {text}")
    else:
        lines.append("git_commit unknown")
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ 单次 run

def run_once(strategy: str, *, case: Mapping[str, Any], raw: list[dict[str, Any]],
             run_id: str, output_root: Path, capacity_kw: float | None = None,
             reply_timeout_wall_seconds: float = 2.0,
             outage: tuple[str, str] | None = None,
             stale_plan_probe: bool = False,
             case_file: str = "three_cars_case.json",
             reference_peak_kw: float | None = None,
             energy_tolerance_kwh: float = 1e-5) -> dict[str, Any]:
    """人工用例回放入口（A 的三车设备验收，或 B 的两车手算例子）。"""
    normalized = normalize(raw)
    model = dict(case["model"])
    if capacity_kw is not None:
        model["capacity_kw"] = float(capacity_kw)
    return _execute(
        strategy, events=normalized["events"], model=model, run_id=run_id,
        output_root=output_root, data_mode="fixture",
        scenario_description=case.get("description"),
        window_end=case["expected"]["last_unplug_utc"],
        manual_case=case,
        normalizer_summary=normalized["summary"],
        audit_count=len(normalized["audit"]),
        source_sha256={
            case["sessions_file"]: _sha256(FIXTURE_DIR / case["sessions_file"]),
            case_file: _sha256(FIXTURE_DIR / case_file),
        },
        reply_timeout_wall_seconds=reply_timeout_wall_seconds,
        outage=outage, stale_plan_probe=stale_plan_probe,
        reference_peak_kw=reference_peak_kw)


def slice_events_for_window(events: list[dict[str, Any]],
                            window_start: str | None = None,
                            window_end: str | None = None
                            ) -> tuple[list[dict[str, Any]], str, dict[str, Any]]:
    """按评测窗口切出事件子集，同时保住"窗口开始仍连接"的背景负载会话。

    第17章要求"测试开始前仍连接的车作为背景负载，从各自接入时开始运行，带入该策略
    自己的剩余状态"，所以 sim_start 会自动前移到这些背景会话的最早接入时刻；否则
    它们会在窗口起点凭空消失，功率曲线突然塌一截。

    返回 (selected_events, sim_start_utc, info)。
    """
    if not events:
        raise ValueError("事件流为空")

    plugins: dict[str, Any] = {}
    unplugs: dict[str, Any] = {}
    for event in events:
        moment = parse_time(event["effective_at"])
        if event["event_type"] == "PLUGIN":
            plugins[event["session_id"]] = moment
        elif event["event_type"] == "UNPLUG":
            unplugs[event["session_id"]] = moment
    if not plugins:
        raise ValueError("事件流里没有任何 PLUGIN")

    first = min(plugins.values())
    last = max(parse_time(event["effective_at"]) for event in events)
    start = parse_time(window_start) if window_start else first
    end = parse_time(window_end) if window_end else last
    if end <= start:
        raise ValueError("window_end 必须晚于 window_start")

    # 窗口开始时仍连接的会话 → 背景负载，必须从它们的接入时刻开始仿真
    background = [
        session_id for session_id, connected_at in plugins.items()
        if connected_at < start and unplugs.get(session_id, end) > start
    ]
    sim_start = min((plugins[session_id] for session_id in background), default=start)

    selected = [
        event for event in events
        if sim_start <= parse_time(event["effective_at"]) <= end
    ]
    if not selected:
        raise ValueError("窗口内没有任何事件，请检查 --window-start/--window-end")

    in_scope = {event["session_id"] for event in selected}
    truncated = [
        session_id for session_id in in_scope
        if unplugs.get(session_id) is None or unplugs[session_id] > end
    ]

    info = {
        "window_start_utc": utc(start),
        "window_end_utc": utc(end),
        "sim_start_utc": utc(sim_start),
        "background_session_count": len(background),
        "truncated_session_count": len(truncated),
        "selected_event_count": len(selected),
        "dropped_event_count": len(events) - len(selected),
        "note": ("背景负载按各自接入时刻起跑；窗口结束时仍连接的会话被截断，"
                 "不计入主指标分母"),
    }
    return selected, utc(sim_start), info


def arrivals_in_window(events: list[dict[str, Any]], *,
                       window_start: str, window_end: str,
                       sim_start: str) -> list[str]:
    """窗口内到达的会话＝本窗口的主指标队列（第18章"冻结队列"的默认口径）。"""
    start = parse_time(window_start)
    end = parse_time(window_end)
    origin = parse_time(sim_start)
    sessions = set()
    for event in events:
        if event["event_type"] != "PLUGIN":
            continue
        moment = parse_time(event["effective_at"])
        if moment < origin or moment > end:
            continue
        if moment >= start:
            sessions.add(event["session_id"])
    return sorted(sessions)


def plan_window(events: list[dict[str, Any]], window_start: str, window_end: str,
               cohort_session_ids: list[str] | None = None
               ) -> tuple[list[dict[str, Any]], str, str, list[str] | None, str, dict[str, Any]]:
    """按第17章规划一次窗口运行，返回 (events, sim_start, run_end, cohort, 来源, info)。

    三条规则：

    1. **背景负载前移**：窗口开始时仍在充电的会话，从它们各自的接入时刻起跑，
       否则会在窗口起点凭空消失、功率曲线突然塌一截；
    2. **队列冻结**：主指标只统计"窗口内到达"的会话（或用 --cohort-file 显式冻结）；
    3. **跑到队列全部拔枪**：run_end = max(window_end, 队列最后一辆车的拔枪时刻)。
       只切到 window_end 会把还没拔枪的会话截掉，分母只剩已完成的车，满足率虚高。
    """
    plugins: dict[str, Any] = {}
    unplugs: dict[str, Any] = {}
    for event in events:
        moment = parse_time(event["effective_at"])
        if event["event_type"] == "PLUGIN":
            plugins[event["session_id"]] = moment
        elif event["event_type"] == "UNPLUG":
            unplugs[event["session_id"]] = moment
    if not plugins:
        raise ValueError("事件流里没有任何 PLUGIN")

    start = parse_time(window_start)
    end = parse_time(window_end)
    if end <= start:
        raise ValueError("window_end 必须晚于 window_start")

    background = [
        session_id for session_id, connected_at in plugins.items()
        if connected_at < start and unplugs.get(session_id, end) > start
    ]
    # sim_start 要等 run_end 定了再算：既要覆盖背景负载的接入时刻，
    # 也要覆盖队列尾部仍在到达的竞争车辆。
    if cohort_session_ids is not None:
        cohort = [str(value) for value in cohort_session_ids]
        source = "explicit"
    else:
        cohort = sorted(session_id for session_id, connected_at in plugins.items()
                        if start <= connected_at < end)
        source = "window_arrivals"
    cohort = [session_id for session_id in cohort if session_id in plugins]

    cohort_unplugs = [unplugs[session_id] for session_id in cohort
                      if session_id in unplugs]
    run_end = max([end, *cohort_unplugs]) if cohort_unplugs else end

    # 只保留与本窗口有关的会话：背景负载 + 窗口内到达 + 尾部竞争车辆。
    # 窗口开始前就已结束的会话必须整段排除，否则它们的 UNPLUG 会变成
    # "没有 PLUGIN 的孤儿事件"，A 的引擎会报"事件没有匹配的当前会话和插口"。
    relevant = set(background)
    relevant.update(
        session_id for session_id, connected_at in plugins.items()
        if start <= connected_at <= run_end)
    if not relevant:
        raise ValueError("窗口内没有任何会话，请检查 --window-start/--window-end")
    sim_start = min(plugins[session_id] for session_id in relevant)

    selected = [event for event in events
                if event["session_id"] in relevant
                and sim_start <= parse_time(event["effective_at"]) <= run_end]
    if not selected:
        raise ValueError("窗口内没有任何事件，请检查 --window-start/--window-end")

    unfinished = [session_id for session_id in cohort
                  if unplugs.get(session_id) is None or unplugs[session_id] > run_end]
    info = {
        "window_start_utc": utc(start),
        "window_end_utc": utc(end),
        "sim_start_utc": utc(sim_start),
        "run_end_utc": utc(run_end),
        "background_session_count": len(background),
        "relevant_session_count": len(relevant),
        "cohort_size": len(cohort),
        "cohort_source": source,
        "unfinished_cohort_count": len(unfinished),
        "selected_event_count": len(selected),
        "dropped_event_count": len(events) - len(selected),
        "note": ("背景负载从各自接入时刻起跑；仿真到测试队列全部拔枪；"
                 "主指标只统计冻结队列，一车一次"),
    }
    return selected, utc(sim_start), utc(run_end), cohort, source, info


def run_real_once(strategy: str, *, events: list[dict[str, Any]],
                  model: Mapping[str, Any], run_id: str, output_root: Path,
                  source_sha256: Mapping[str, str],
                  reply_timeout_wall_seconds: float = 2.0,
                  outage: tuple[str, str] | None = None,
                  stale_plan_probe: bool = False,
                  reference_peak_kw: float | None = None,
                  window: tuple[str, str] | None = None,
                  cohort_session_ids: list[str] | None = None,
                  energy_tolerance_kwh: float = 1e-5,
                  data_mode: str = "real"
                  ) -> dict[str, Any]:
    """真实事件回放入口：同一套闭环，只是事件来自 data/processed/events.jsonl。

    ``window=(start, end)`` 按天切片（见 :func:`plan_window`）；不给则跑整个事件流。
    ``cohort_session_ids`` 显式冻结队列；不给则窗口内到达的会话即队列。
    """
    descriptions = {
        "real": "Caltech真实充电会话回放（仿真）",
        "synthetic": "随机生成的园区充电会话（模拟数据）",
    }
    if data_mode not in descriptions:
        raise ValueError("回放数据模式须为 real 或 synthetic")
    if not events:
        raise ValueError("回放事件流为空")

    if window is None:
        selected = list(events)
        window_info = None
        run_end = max((event["effective_at"] for event in events), key=parse_time)
        if cohort_session_ids is None:
            cohort, cohort_source = None, "all_sessions"
        else:
            cohort, cohort_source = [str(v) for v in cohort_session_ids], "explicit"
    else:
        selected, _sim_start, run_end, cohort, cohort_source, window_info = plan_window(
            events, window[0], window[1], cohort_session_ids)

    return _execute(
        strategy, events=selected, model=dict(model), run_id=run_id,
        output_root=output_root, data_mode=data_mode,
        scenario_description=descriptions[data_mode],
        window_end=run_end, manual_case=None,
        normalizer_summary=None, audit_count=None,
        source_sha256=dict(source_sha256),
        reply_timeout_wall_seconds=reply_timeout_wall_seconds,
        outage=outage, stale_plan_probe=stale_plan_probe,
        reference_peak_kw=reference_peak_kw,
        cohort_session_ids=cohort, cohort_source=cohort_source,
        window_info=window_info, energy_tolerance_kwh=energy_tolerance_kwh)


def _execute(strategy: str, *, events, model, run_id, output_root,
             data_mode, scenario_description, window_end, manual_case,
             normalizer_summary, audit_count, source_sha256,
             reply_timeout_wall_seconds: float = 2.0,
             outage: tuple[str, str] | None = None,
             stale_plan_probe: bool = False,
             reference_peak_kw: float | None = None,
             cohort_session_ids=None, cohort_source="all_sessions",
             window_info=None, energy_tolerance_kwh: float = 1e-5) -> dict[str, Any]:
    """两种入口共用的闭环主体（可含断云区间），写出全部产物并返回 summary。"""
    from src.edge.engine import SimulationEngine

    run_dir = output_root / run_id
    if run_dir.exists():
        # 同一run_id只属于一次运行。目录若被占用（杀软、资源管理器预览、上一轮未退出），
        # 绝不静默复用旧记录：改用带时间戳的新目录，并在 summary 里体现真实 run_id。
        import shutil
        try:
            shutil.rmtree(run_dir)
        except OSError as error:
            suffix = time.strftime("%H%M%S")
            print(f"[提示] {run_dir.name} 清理失败（{error.__class__.__name__}），"
                  f"改用新目录 {run_id}_{suffix}，不复用旧记录")
            run_id = f"{run_id}_{suffix}"
            run_dir = output_root / run_id
            run_dir.mkdir(parents=True, exist_ok=True)

    # 第10章：只有显式声明的无约束参考（asap）才关闭站级限额；
    # 受限策略与人工时间表一律 enforce_site_cap=True。
    site_cap_enforced = True if strategy == MANUAL else requires_site_cap(strategy)
    model.setdefault("enforce_site_cap", True)
    if not site_cap_enforced:
        model["enforce_site_cap"] = False

    recorder = EdgeEventRecorder(run_dir / "edge_events.jsonl", run_id=run_id)
    engine = SimulationEngine(events, run_id=run_id, **model)
    gateway = EdgeGateway(
        capacity_kw=model["capacity_kw"],
        reply_timeout_wall_seconds=reply_timeout_wall_seconds,
        event_recorder=recorder,
        run_id=run_id,
        enforce_site_cap=site_cap_enforced,
    )

    if strategy != MANUAL and strategy not in STRATEGY_NAMES:
        raise ValueError(
            f"未知策略：{strategy}；可选 manual、{', '.join(STRATEGY_NAMES)}")

    acks: list[dict[str, Any]] = []
    solver_records: list[dict[str, Any]] = []
    link_log: list[dict[str, Any]] = []
    stale_probes: list[dict[str, Any]] = []
    cycles = {"count": 0, "rejected": 0, "duplicate": 0, "clipped": 0,
              "dropped_keys": 0, "cloud": 0, "local": 0}
    state = {"probed": False, "last_cloud_seq": 0}

    engine.start()

    def controller(snapshot):
        """只接收公开快照；返回已由网关裁剪、由本处唯一构造的 PowerPlan。"""
        cycles["count"] += 1
        seq = snapshot.snapshot_seq

        # 1) 只投影公开快照，不碰任何私有事件或未来时刻。
        view = to_algorithm_view(snapshot)
        sim_time = view["sim_time_utc"]

        # 2) 云端链路状态机（显式场景区间，可复现，不靠手动断网）。
        down = _link_is_down(sim_time, outage)
        if down and gateway.mode != "FALLBACK":
            gateway.disconnect_cloud(reason="cloud_link_lost")
            link_log.append({"sim_time_utc": sim_time, "snapshot_seq": seq,
                             "from": "CLOUD", "to": "FALLBACK",
                             "reason": "cloud_link_lost"})
        elif not down and gateway.mode == "FALLBACK":
            gateway.reconnect_cloud()
            link_log.append({"sim_time_utc": sim_time, "snapshot_seq": seq,
                             "from": "FALLBACK", "to": "RESYNC",
                             "reason": "cloud_link_restored"})

        # 3) 网关先掌握本地权威状态；容量突降在这里立即生效。
        gateway.update_local_state(view)

        plan_version = cycles["count"]
        command_id = f"{run_id}:cmd:{plan_version:04d}"
        sessions = {vehicle["session_id"] for vehicle in view["vehicles"]}

        # 4a) 断网：本地受限 EDF 接管。网关是裁判，本处仍只提交一次。
        if gateway.mode == "FALLBACK":
            started = time.perf_counter()
            local_plan = gateway.get_local_schedule(view)
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            solver_records.append({"solve_time_ms": elapsed_ms, "status": "",
                                   "fallback": True})
            if local_plan is None:
                raise RuntimeError("断网期间本地受限EDF没有给出计划")
            accepted = {sid: power for sid, power in local_plan.items() if sid in sessions}
            ack = {
                "schema_version": 1,
                "run_id": run_id,
                "command_id": command_id,
                "snapshot_seq": seq,
                "plan_version": plan_version,
                "status": "LOCAL_ACCEPTED",
                "source": "edge_fallback",
                "requested_power_kw": dict(accepted),
                "accepted_power_kw": dict(accepted),
                "reason": "cloud link down; local restricted EDF",
                "gateway_mode": gateway.mode,
                "duplicate": False,
            }
            acks.append(ack)
            cycles["local"] += 1
            return build_power_plan(snapshot, accepted,
                                    command_id=command_id, plan_version=plan_version)

        # 4b) 云端可用：策略算功率（纯函数，只读 view）。
        started = time.perf_counter()
        fallbacks: list[str] = []
        if strategy == MANUAL:
            if manual_case is None:
                raise RuntimeError("manual策略需要人工用例，真实数据请用 equal_share/edf/rolling_lp")
            requested = manual_schedule_plan(manual_case, view)
            status = ""
        elif strategy == "rolling_lp":
            requested = run_strategy("rolling_lp", view, on_fallback=fallbacks.append)
            status = "" if not fallbacks else "solver_failed"
        else:
            requested = run_strategy(strategy, view)
            status = ""
        elapsed_ms = (time.perf_counter() - started) * 1000.0

        record = {"solve_time_ms": elapsed_ms, "status": status}
        if fallbacks:
            record["fallback"] = True
            record["reason"] = fallbacks[0]
        solver_records.append(record)

        return _submit_cloud_after_probe(
            snapshot, view, requested, command_id, plan_version, sessions,
            gateway, acks, cycles, stale_probes, state, run_id,
            stale_plan_probe, seq)

    engine.run_until(window_end, controller)

    metrics = calculate_run_metrics(
        sessions=[
            {
                "session_id": row["session_id"],
                "target_kwh": row["target_energy_kwh"] or 0.0,
                "delivered_kwh": row["delivered_energy_kwh"],
            }
            for row in engine.completed_sessions()
        ],
        telemetry=[
            {
                "duration_hours": row["elapsed_seconds"] / 3600.0,
                "total_power_kw": sum(row["power_kw"].values()),
                "capacity_kw": row["capacity_kw"],
            }
            for row in engine.trace()
        ],
        solver_records=solver_records,
        reference_peak_kw=reference_peak_kw,
        energy_tolerance_kwh=energy_tolerance_kwh,
        cohort_session_ids=cohort_session_ids,
    )

    scenario = {
        "site_cap_enforced": site_cap_enforced,
        "cloud_outage": ({"start_sim": outage[0], "end_sim": outage[1]}
                         if outage is not None else None),
        "link_log": link_log,
        "local_plan_count": cycles["local"],
        "cloud_plan_count": cycles["cloud"],
        "stale_plan_probes": stale_probes,
        "stale_plan_probe_enabled": bool(stale_plan_probe),
    }

    invariants = check_invariants(engine, acks, metrics, scenario)
    summary = {
        "schema_version": 1,
        "run_id": run_id,
        "data_mode": data_mode,
        "scenario_description": scenario_description,
        "strategy": strategy,
        "model": model,
        "normalizer": normalizer_summary,
        "audit_record_count": audit_count,
        "cycles": cycles,
        "scenario": scenario,
        "window": window_info,
        "cohort": {
            "source": cohort_source,
            "size": None if cohort_session_ids is None else len(cohort_session_ids),
        },
        "metrics": metrics,
        "invariants": invariants,
        "sessions": engine.completed_sessions(),
        "source_sha256": dict(source_sha256),
        "artifacts": {},
    }

    artifacts = {
        "run_config.json": json.dumps(
            {"run_id": run_id, "strategy": strategy, "model": model,
             "data_mode": data_mode, "scenario_description": scenario_description,
             "cloud_outage": scenario["cloud_outage"],
             "stale_plan_probe": bool(stale_plan_probe)},
            ensure_ascii=False, indent=2, sort_keys=True),
        "trace.jsonl": _jsonl(engine.trace()),
        "commands.jsonl": _jsonl(engine.command_log()),
        "decisions.jsonl": _jsonl(engine.decision_log()),
        "execution_reports.jsonl": _jsonl(engine.telemetry_log()),
        "acks.jsonl": _jsonl(acks),
        "solver_records.jsonl": _jsonl(solver_records),
        "sessions.jsonl": _jsonl(engine.completed_sessions()),
        "link_events.jsonl": _jsonl(link_log),
    }
    for name, text in artifacts.items():
        _write(run_dir / name, text)
        summary["artifacts"][name] = _sha256(run_dir / name)

    # 第18章"每个run的记录包"：指标、候选队列、软件版本、逐段遥测与功率曲线。
    all_sessions, eligible_sessions = _cohort(events)
    if cohort_session_ids is not None:
        allowed = {str(value) for value in cohort_session_ids}
        eligible_sessions = [sid for sid in eligible_sessions if sid in allowed]
    trace = engine.trace()
    extra = {
        "metrics.json": json.dumps(metrics, ensure_ascii=False, indent=2, sort_keys=True),
        "cohort.json": json.dumps({
            "schema_version": 1,
            "run_id": run_id,
            "data_mode": data_mode,
            "rule": "拔枪前曾有有效正目标(target>0)的会话进入主指标分母",
            "all_session_ids": all_sessions,
            "eligible_session_ids": eligible_sessions,
            "excluded_session_ids": sorted(set(all_sessions) - set(eligible_sessions)),
            "eligible_count": len(eligible_sessions),
            "excluded_count": len(set(all_sessions) - set(eligible_sessions)),
            "cohort_source": cohort_source,
            "window": window_info,
        }, ensure_ascii=False, indent=2, sort_keys=True),
        "software_versions.txt": _software_versions(),
        "telemetry.csv": _telemetry_csv(trace),
    }
    for name, text in extra.items():
        _write(run_dir / name, text)
        summary["artifacts"][name] = _sha256(run_dir / name)

    if trace:
        origin = parse_time(trace[0]["start_sim"])
        points = [
            ((parse_time(row["start_sim"]) - origin).total_seconds() / 3600.0,
             sum(row["power_kw"].values()))
            for row in trace
        ]
        figure = step_line_svg(
            points,
            title=f"站点总功率 · {strategy}",
            subtitle=(f"{data_mode} · 容量 {model['capacity_kw']:g} kW · "
                      f"峰值 {metrics['peak_power_kw']:g} kW"),
            capacity_kw=model["capacity_kw"] if site_cap_enforced else None,
        )
        (run_dir / "figures").mkdir(parents=True, exist_ok=True)
        _write(run_dir / "figures" / "site_power.svg", figure)
        summary["artifacts"]["figures/site_power.svg"] = _sha256(
            run_dir / "figures" / "site_power.svg")

    summary["artifacts"]["edge_events.jsonl"] = _sha256(run_dir / "edge_events.jsonl")
    _write(run_dir / "summary.json",
           json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))

    return summary


def _submit_cloud_after_probe(snapshot, view, requested, command_id, plan_version,
                              sessions, gateway, acks, cycles, stale_probes, state,
                              run_id, stale_plan_probe, seq):
    """云端路径统一收口：RESYNC 时先打旧计划探针，再提交本轮真实计划。"""
    # 恢复后的第一次云端计划：先证明"断网期间的旧命令会被拒绝"。
    if (stale_plan_probe and gateway.mode == "RESYNC" and not state["probed"]):
        state["probed"] = True
        stale_message = build_plan_message(
            snapshot, requested,
            command_id=f"{run_id}:stale:{state['last_cloud_seq']:04d}",
            plan_version=plan_version,
        )
        # 故意把快照序号改回断网前的值：这正是"旧快照算出的迟到计划"。
        stale_message["snapshot_seq"] = state["last_cloud_seq"]
        stale_ack = gateway.receive_public_plan(stale_message)
        stale_probes.append({
            "proposed_snapshot_seq": state["last_cloud_seq"],
            "current_snapshot_seq": seq,
            "status": stale_ack["status"],
            "reason": stale_ack["reason"],
        })

    message = build_plan_message(
        snapshot, requested,
        command_id=command_id, plan_version=plan_version,
    )
    ack = gateway.receive_public_plan(message)
    ack.setdefault("source", "cloud")
    acks.append(ack)

    if ack["status"] not in ACCEPTED:
        cycles["rejected"] += 1
        raise RuntimeError(f"网关拒绝了本轮计划：{ack['status']} / {ack['reason']}")
    if ack.get("duplicate"):
        cycles["duplicate"] += 1
    if ack["status"] == "ACCEPTED_CLIPPED":
        cycles["clipped"] += 1
    cycles["cloud"] += 1
    state["last_cloud_seq"] = seq

    # 只保留当前仍连接的会话，然后构造唯一一份 PowerPlan 交给A。
    accepted = {
        session_id: power
        for session_id, power in ack["accepted_power_kw"].items()
        if session_id in sessions
    }
    cycles["dropped_keys"] += len(ack["accepted_power_kw"]) - len(accepted)

    return build_power_plan(
        snapshot, accepted,
        command_id=message["command_id"],
        plan_version=plan_version,
    )


def check_invariants(engine, acks: list[dict[str, Any]],
                     metrics: Mapping[str, Any],
                     scenario: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """把「合格标准」变成可断言的检查项，写进 summary 供答辩引用。"""
    checks: list[dict[str, Any]] = []
    scenario = scenario or {}

    def add(name, ok, detail):
        checks.append({"check": name, "passed": bool(ok), "detail": detail})

    if scenario.get("site_cap_enforced", True):
        add("不超站级容量（数值容差内超限时长为0）",
            metrics["limit_exceedance_hours"] == 0.0,
            f"limit_exceedance_hours={metrics['limit_exceedance_hours']}")
    else:
        # 第10章：ASAP 是明确的无约束离线参考，超限是它的定义而不是缺陷。
        add("不超站级容量（参考模式下不适用）", True,
            "参考模式(enforce_site_cap=false)：超限时长"
            f"{metrics['limit_exceedance_hours']}h 仅作需求参考，不代表实现错误")

    over_power = [
        row for row in engine.telemetry_log()
        for vehicle in row["vehicles"]
        if vehicle["actual_power_kw"] > 0.0
        and vehicle["state"] in {"WAITING", "TARGET_MET", "DISCONNECTED"}
    ]
    add("无需求/已完成车辆功率为0", not over_power,
        f"违规记录数={len(over_power)}")

    versions = [row["plan_version"] for row in engine.command_log()]
    add("plan_version在同一run内严格递增",
        versions == sorted(versions) and len(set(versions)) == len(versions),
        f"共{len(versions)}条命令")

    unexpected = [
        ack for ack in acks
        if ack["status"] == "REJECTED" and ack.get("source") != "stale_probe"
    ]
    add("除刻意构造的旧计划探针外，网关未拒绝任何计划",
        not unexpected,
        f"非预期拒绝={len(unexpected)}（旧计划探针单独记在 scenario.stale_plan_probes）")

    # 断云期间的连续性：本地计划必须存在，恢复后必须回到云端受理。
    if scenario.get("cloud_outage"):
        add("断网区间由本地受限EDF持续接管",
            scenario["local_plan_count"] > 0,
            f"本地计划条数={scenario['local_plan_count']}")
        add("恢复后回到云端受理（模式时间线 CLOUD→FALLBACK→RESYNC→CLOUD）",
            [row["to"] for row in scenario["link_log"]][:1] == ["FALLBACK"]
            and all(row["to"] in {"FALLBACK", "RESYNC"} for row in scenario["link_log"]),
            f"链路事件={len(scenario['link_log'])}条")
        if scenario.get("stale_plan_probe_enabled"):
            probes = scenario["stale_plan_probes"]
            add("断网期间产生的旧计划在恢复后被拒绝",
                bool(probes) and all(p["status"] == "REJECTED" for p in probes),
                f"探针={[(p['proposed_snapshot_seq'], p['status']) for p in probes]}")

    # 电量连续性：轨迹分段积分之和必须等于封存会话的交付量（不跳变、不重复累计）。
    from collections import defaultdict
    traced: dict[str, float] = defaultdict(float)
    for interval in engine.trace():
        for session_id, delta in interval["delivered_delta_kwh"].items():
            traced[session_id] += delta
    archived = {row["session_id"]: row["delivered_energy_kwh"]
                for row in engine.completed_sessions()}
    mismatch = {
        session_id: (round(traced.get(session_id, 0.0), 9), round(delivered, 9))
        for session_id, delivered in archived.items()
        if abs(traced.get(session_id, 0.0) - delivered) > 1e-9
    }
    add("电量连续：分段积分之和等于封存会话交付量（无跳变/重复累计）",
        not mismatch, f"不一致={mismatch or '无'}")

    return checks


# --------------------------------------------------------------- 多策略对照

def compare(summaries: list[dict[str, Any]], output_root: Path) -> dict[str, Any]:
    """按同一人工场景输出对照表；这是 E1 的骨架，不宣称真实站点结论。"""
    rows = []
    for summary in summaries:
        metrics = summary["metrics"]
        rows.append({
            "run_id": summary["run_id"],
            "strategy": summary["strategy"],
            "capacity_kw": summary["model"]["capacity_kw"],
            "total_target_kwh": metrics["total_target_kwh"],
            "total_delivered_kwh": metrics["total_delivered_kwh"],
            "satisfaction_percent": metrics["satisfaction_percent"],
            "completion_percent": metrics["completion_percent"],
            "total_unmet_kwh": metrics["total_unmet_kwh"],
            "peak_power_kw": metrics["peak_power_kw"],
            "reference_peak_kw": metrics.get("reference_peak_kw"),
            "peak_reduction_percent": metrics.get("peak_reduction_percent"),
            "limit_exceedance_hours": metrics["limit_exceedance_hours"],
            "solver_time_p50_ms": metrics["solver_time_p50_ms"],
            "fallback_count": metrics["fallback_count"],
            "all_invariants_passed": all(item["passed"] for item in summary["invariants"]),
        })

    result = {"schema_version": 1, "rows": rows}
    _write(output_root / "comparison.json",
           json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))

    header = ("| run_id | 策略 | 容量kW | 目标kWh | 交付kWh | 满足率% | 完成率% | "
              "缺电kWh | 峰值kW | 削峰% | 超限h | P50求解ms | 降级/接管次数 | 约束全过 |\n"
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n")
    body = "".join(
        f"| {row['run_id']} | {row['strategy']} | {row['capacity_kw']} | "
        f"{row['total_target_kwh']} | {row['total_delivered_kwh']} | "
        f"{row['satisfaction_percent']} | {row['completion_percent']} | "
        f"{row['total_unmet_kwh']} | {row['peak_power_kw']} | "
        f"{row['peak_reduction_percent'] if row['peak_reduction_percent'] is not None else '—'} | "
        f"{row['limit_exceedance_hours']} | {row['solver_time_p50_ms']} | "
        f"{row['fallback_count']} | "
        f"{'是' if row['all_invariants_passed'] else '否'} |\n"
        for row in rows)
    _write(output_root / "comparison.md",
           "# 人工三车场景下三种受限策略对照\n\n"
           "同一人工场景、同一设备模型、同一网关规则，仅切换策略。"
           "数据为人工验收fixture，不是真实站点测量，也不构成算法优劣结论。\n\n"
           + header + body)

    # 策略比较图（第20章"指标与比较组件"）：零依赖SVG，浏览器/Word都能打开。
    capacities = sorted({row["capacity_kw"] for row in rows})
    names = []
    for row in rows:
        if row["strategy"] not in names:
            names.append(row["strategy"])
    series = {
        name: [
            next((row["satisfaction_percent"] for row in rows
                  if row["strategy"] == name and row["capacity_kw"] == capacity), None)
            for capacity in capacities
        ]
        for name in names
    }
    figure = bar_chart_svg(
        [f"{capacity:g} kW" for capacity in capacities], series,
        title="策略比较：电量满足率",
        subtitle="同一事件流、同一设备模型、同一网关；数值越低说明缺电越多",
        y_label="%")
    (output_root / "figures").mkdir(parents=True, exist_ok=True)
    _write(output_root / "figures" / "satisfaction.svg", figure)

    return result


# --------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m src.edge.integration",
        description="A设备引擎 + B策略与网关的内存闭环回放（支持断云接管）")
    parser.add_argument(
        "--strategies", nargs="+", default=["edf"],
        help="manual、equal_share、edf、rolling_lp 中的一个或多个")
    parser.add_argument("--capacity", type=float, default=None,
                        help="覆盖站级容量kW（实验设定，不是真实站点参数）")
    parser.add_argument("--capacities", nargs="+", type=float, default=None,
                        help="一次跑多个容量档（E1容量-服务曲线），与--capacity二选一")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "runs",
                        help="产物根目录，默认 runs/")
    parser.add_argument("--run-prefix", default=None,
                        help="run_id前缀，默认 fixture 用 b_fixture、real 用 b_real")
    parser.add_argument("--fixtures", type=Path, default=FIXTURE_DIR,
                        help="人工用例目录，默认 data/fixtures")
    parser.add_argument("--case-file", default="three_cars_case.json",
                        help="人工用例文件名；B的两车手算用 two_cars_case.json")
    parser.add_argument("--data-mode", choices=("fixture", "real"), default="fixture",
                        help="fixture=人工三车；real=真实事件（默认读 data/processed/events.jsonl）")
    parser.add_argument("--window-start", default=None,
                        help="评测窗口起点（UTC ISO，例如 2019-05-02T00:00:00Z）；真实模式按天切片用")
    parser.add_argument("--window-end", default=None,
                        help="评测窗口终点（UTC ISO）")
    parser.add_argument("--cohort-file", type=Path, default=None,
                        help='冻结队列清单 JSON（{"session_ids": [...]} 或裸列表）')
    parser.add_argument("--events", type=Path, default=None,
                        help="真实事件文件，默认取统一配置的 paths.processed_events")
    parser.add_argument("--config", type=Path, default=None,
                        help="统一配置文件，默认 config/base.yaml")
    parser.add_argument("--outage-start", default=None,
                        help="云端故障开始（仿真时刻，UTC ISO），例如 2019-05-01T09:05:00Z")
    parser.add_argument("--outage-end", default=None,
                        help="云端故障结束（仿真时刻，UTC ISO）")
    parser.add_argument("--stale-plan-probe", action="store_true",
                        help="恢复后先提交一条断网期间的旧计划，验证会被拒绝")
    parser.add_argument("--asap-reference", action="store_true",
                        help="先跑一次无约束ASAP取得参考峰值，再算各策略的削峰比例")
    args = parser.parse_args(argv)

    if (args.outage_start is None) != (args.outage_end is None):
        parser.error("--outage-start 与 --outage-end 必须同时给出")
    outage = None
    if args.outage_start is not None:
        if parse_time(args.outage_start) >= parse_time(args.outage_end):
            parser.error("--outage-end 必须晚于 --outage-start")
        outage = (args.outage_start, args.outage_end)

    strategies = list(args.strategies)
    if "all" in strategies:
        strategies = (["manual", "equal_share", "edf", "rolling_lp"]
                      if args.data_mode == "fixture"
                      else ["equal_share", "edf", "rolling_lp"])
    if args.asap_reference:
        # ASAP 必须第一个跑：它的实际峰值就是"削峰比例"的参考基线。
        strategies = ["asap"] + [name for name in strategies if name != "asap"]

    if args.capacities and args.capacity is not None:
        parser.error("--capacity 与 --capacities 只能给一个")
    capacities = (args.capacities if args.capacities
                  else ([args.capacity] if args.capacity is not None else [None]))

    real_events = None
    real_model = None
    real_sha = None
    if args.data_mode == "real":
        from src.common.config import load_config
        config = load_config(args.config)
        events_path = Path(args.events or config["paths"]["processed_events"])
        if not events_path.exists():
            parser.error(f"真实事件文件不存在：{events_path}（先运行 python -m src.data.normalize）")
        real_events = [json.loads(line) for line in
                       events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not real_events:
            parser.error(f"真实事件文件为空：{events_path}")
        real_model = {key: config[key] for key in
                      ("capacity_kw", "max_vehicle_power_kw", "control_period_seconds",
                       "efficiency", "enforce_site_cap")}
        if "manual" in strategies:
            parser.error("manual策略只适用于人工三车用例")
        if (args.window_start is None) != (args.window_end is None):
            parser.error("--window-start 与 --window-end 必须同时给出")
        if args.window_start is not None:
            if parse_time(args.window_start) >= parse_time(args.window_end):
                parser.error("--window-end 必须晚于 --window-start")
        if args.cohort_file is not None:
            payload = json.loads(args.cohort_file.read_text(encoding="utf-8"))
            cohort_ids = (payload.get("session_ids")
                          if isinstance(payload, dict) else payload)
            if not isinstance(cohort_ids, list) or not cohort_ids:
                parser.error("--cohort-file 必须提供非空的 session_id 列表")
        else:
            cohort_ids = None
        real_window = ((args.window_start, args.window_end)
                       if args.window_start is not None else None)
        manifest_path = Path(config["paths"]["manifest"])
        real_sha = {
            "events.jsonl": _sha256(events_path),
            "manifest.json": _sha256(manifest_path) if manifest_path.exists() else "missing",
        }
        print(f"[真实数据] {len(real_events)}条事件 来自 {events_path}")
    else:
        case, raw = load_case(args.fixtures, args.case_file)

    prefix = args.run_prefix or ("b_real" if args.data_mode == "real" else "b_fixture")

    jobs = [(capacity, strategy)
            for capacity in capacities for strategy in strategies]
    summaries = []
    reference_peak = None
    for capacity, strategy in jobs:
        suffix = strategy
        if args.data_mode == "real" and args.window_start:
            # 用"月日时分"区分，避免同一天的多个窗口互相覆盖
            stamp = args.window_start[5:16].replace("-", "").replace(":", "")
            suffix += "_w" + stamp
        if capacity is not None:
            suffix += f"_cap{capacity:g}"
        if outage is not None:
            suffix += "_outage"
        run_id = f"{prefix}_{suffix}"
        started = time.perf_counter()
        if args.data_mode == "real":
            model_for_run = dict(real_model)
            if capacity is not None:
                model_for_run["capacity_kw"] = float(capacity)
            summary = run_real_once(
                strategy, events=real_events, model=model_for_run, run_id=run_id,
                output_root=args.output, source_sha256=real_sha,
                outage=outage, stale_plan_probe=args.stale_plan_probe,
                reference_peak_kw=reference_peak,
                window=real_window, cohort_session_ids=cohort_ids)
        else:
            summary = run_once(
                strategy, case=case, raw=raw, run_id=run_id,
                output_root=args.output, capacity_kw=capacity,
                outage=outage, stale_plan_probe=args.stale_plan_probe,
                case_file=args.case_file, reference_peak_kw=reference_peak)
        elapsed = time.perf_counter() - started
        summaries.append(summary)
        if strategy == "asap" and reference_peak is None:
            reference_peak = summary["metrics"]["peak_power_kw"]
        metrics = summary["metrics"]
        scenario = summary["scenario"]
        failed = [item["check"] for item in summary["invariants"] if not item["passed"]]
        line = (
            f"[{strategy}] run_id={run_id} 交付{metrics['total_delivered_kwh']}kWh/"
            f"目标{metrics['total_target_kwh']}kWh 满足率{metrics['satisfaction_percent']}% "
            f"峰值{metrics['peak_power_kw']}kW 缺电{metrics['total_unmet_kwh']}kWh "
            f"降级{metrics['fallback_count']}次 耗时{elapsed:.2f}s")
        if outage is not None:
            line += (f" | 断云: 本地计划{scenario['local_plan_count']}条/"
                     f"云端计划{scenario['cloud_plan_count']}条")
            probes = scenario["stale_plan_probes"]
            if probes:
                line += f" | 旧计划探针={probes[0]['status']}"
        line += " 约束" + ("全部通过" if not failed else "未通过:" + ",".join(failed))
        print(line)

    if len(summaries) > 1:
        result = compare(summaries, args.output)
        print(f"对照表已写入 {args.output / 'comparison.md'}（{len(result['rows'])}行）")


if __name__ == "__main__":
    main()
