"""Streamlit presents the FastAPI state and forwards operations through HTTP."""
import math
import sys
from dataclasses import dataclass, replace
from time import monotonic
from uuid import uuid4

import requests
import streamlit as st

from src.common.config import load_config
from src.common.entrypoint import check_only_main
from src.experiments.records import exported_power_svg
from ui.a_components import vehicle_rows
from ui import components_b
from ui.database_view import render_database
from ui.free_scenario_view import render_free_scenario
from ui.power_view import render_power
from ui.station_view import render_station


@dataclass(frozen=True)
class DashboardData:
    state: dict | None
    health: dict
    series: list
    logs: dict
    metrics: dict
    batch: dict | None
    api_down: bool = False


def render_page():
    config = load_config()
    api = f"http://{config['api']['host']}:{config['api']['port']}"
    st.set_page_config(page_title="园区充电调度", layout="wide", initial_sidebar_state="expanded")
    st.html("""
        <style>
        .st-key-dashboard_header {
            padding: 1.15rem 1.45rem;
            border: 1px solid #35596b;
            border-radius: 17px;
            background: linear-gradient(115deg, #10283b 5%, #12374b 62%, #15535b);
        }
        .st-key-dashboard_header h1 { color: #eef6f8; font-size: clamp(1.65rem, 3.7vw, 2.65rem); }
        .st-key-dashboard_metrics [data-testid="stMetric"] {
            padding: .75rem 1rem;
            border: 1px solid var(--st-border-color, #879cac66);
            border-radius: 12px;
        }
        </style>
    """)
    with st.container(key="dashboard_header"):
        st.title("园区充电调度")

    def get(path, **params):
        response = requests.get(api + path, params=params, timeout=2)
        response.raise_for_status()
        return response.json()

    def send(path, label, run_id=None, **options):
        st.session_state.pending = (path, label, {"run_id": run_id, "request_id": uuid4().hex, **options})
        st.session_state.result = None
        st.session_state.control_feedback_path = path
        st.session_state.control_sent_on_click = True
        poll_control()

    def submit_capacity(run_id, input_key):
        send("/site/capacity", "调整容量", run_id, capacity_kw=st.session_state[input_key])

    def submit_outage(run_id, input_key):
        send("/site/cloud-link", "注入断云", run_id, duration_sim_seconds=st.session_state[input_key])

    def cancel_wait():
        st.session_state.pending = None

    def poll_control():
        pending = st.session_state.get("pending")
        if not pending:
            return
        path, label, body = pending
        try:
            response = requests.post(api + path, json=body, timeout=2)
            if response.status_code in {202, 503}:
                return
            response.raise_for_status()
            result = response.json()
            message = f"{label} · {result['reason']}"
            if result["accepted"]:
                if path == "/site/capacity":
                    message = f"边缘已将站点容量调整为 {body['capacity_kw']:g} kW。"
                elif path == "/site/cloud-link":
                    message = f"边缘已确认断云，持续 {body['duration_sim_seconds']} 仿真秒。"
            st.session_state.result = (result["accepted"], message)
        except (requests.ConnectionError, requests.Timeout):
            return
        except requests.RequestException as exc:
            st.session_state.result = (False, f"{label} · {exc}")
        st.session_state.pending = None

    def show_control_feedback():
        if pending := st.session_state.get("pending"):
            st.info(f"等待边缘确认 · {pending[1]}")
            st.button("停止等待", on_click=cancel_wait)
        if result := st.session_state.get("result"):
            (st.success if result[0] else st.error)(result[1])

    def show_batch_comparison(data_mode, latest):
        with st.expander("电量满足率 · 策略对比", expanded=True):
            if latest is None:
                st.info("批量结果暂时无法读取。")
                return
            if latest.get("data_mode") != data_mode:
                return
            rows = []
            for run in latest.get("runs", []):
                if run.get("capacity_ratio") is None or run.get("scenario"):
                    continue
                if data_mode == "real" and run.get("strategy") not in {"equal_share", "edf", "rolling_lp"}:
                    continue
                metrics = run["metrics"]
                satisfaction = metrics.get("satisfaction_percent")
                if satisfaction is None and metrics.get("service_ratio") is not None:
                    satisfaction = metrics["service_ratio"] * 100
                rows.append(dict(metrics, run_id=run["run_id"], strategy=run["strategy"],
                                 capacity_kw=run["capacity_kw"], satisfaction_percent=satisfaction))
            if rows:
                components_b.render_comparison_chart(rows, st=st)
                st.caption("真实历史样本" if data_mode == "real" else "人工三车样例")
            else:
                st.info("当前数据模式尚无可比较的批量结果。")

    def read_dashboard(previous, *, detailed):
        try:
            health = get("/health")
            state = get("/state")
            state.pop("journal_through_seq", None)
        except requests.RequestException:
            failures = st.session_state.get("dashboard_status_failures", 0) + 1
            st.session_state.dashboard_status_failures = failures
            if previous is None or previous.state is None:
                return DashboardData(None, {}, [], {}, {}, None, api_down=True)
            if failures < 2:
                return previous
            return replace(previous, metrics={}, api_down=True)
        st.session_state.dashboard_status_failures = 0

        run_id = state["run_id"]
        same_run = previous is not None and previous.state is not None and previous.state["run_id"] == run_id
        series = previous.series if same_run else []
        if run_id:
            try:
                series = get("/series", run_id=run_id, compact="true")
            except requests.RequestException:
                pass
        if not detailed:
            return DashboardData(state, health, series, {}, {}, None)

        logs = previous.logs if same_run else {}
        metrics = {}
        if run_id:
            try:
                logs = {key: rows[-25:] for key, rows in get("/events", run_id=run_id, limit=25).items()}
            except requests.RequestException:
                pass
            try:
                metrics = get("/metrics", run_id=run_id)
            except requests.RequestException:
                # 指标接口暂不可用时留空，不用功率积分或旧缓存补一个看似精确的值。
                pass
        same_mode = previous is not None and previous.state is not None and previous.state.get("data_mode") == state.get("data_mode")
        batch = previous.batch if same_mode else None
        if not same_mode or monotonic() >= st.session_state.get("dashboard_batch_due", 0):
            try:
                batch = get("/batch/latest")
            except requests.RequestException:
                pass
            st.session_state.dashboard_batch_due = monotonic() + 5
        return DashboardData(state, health, series, logs, metrics, batch)

    @st.fragment(run_every=config["dashboard"]["refresh_wall_seconds"])
    def refresh_dashboard(cache_key, *, detailed):
        # The timer owns no visible elements, so unchanged polls leave the page in place.
        sent_on_click = st.session_state.pop("control_sent_on_click", False)
        repaint_key = f"{cache_key}_repaint_pending"
        if st.session_state.pop(repaint_key, False):
            return
        previous = st.session_state.get(cache_key)
        control_before = (st.session_state.get("pending"), st.session_state.get("result"))
        if not sent_on_click and previous is not None and not previous.api_down:
            poll_control()
        control_after = (st.session_state.get("pending"), st.session_state.get("result"))
        data = read_dashboard(previous, detailed=detailed)
        if data != previous or control_after != control_before:
            st.session_state[cache_key] = data
            if previous is not None:
                st.session_state[repaint_key] = True
                st.rerun()

    def show_service_status(data):
        if data.api_down:
            st.warning("云端 API 连接中断，数据可能陈旧。")
        if data.state and not data.state["edge_online"]:
            st.warning("边缘心跳中断，当前数据可能陈旧。")

    def run_controls(state, *, api_down, export=False):
        run_id = state["run_id"]
        pending = st.session_state.get("pending")
        disabled = bool(api_down or pending or not state["edge_online"])
        status = state["status"]
        active = bool(run_id and status != "finished"
                      and (not state["edge_run_known"] or state["edge_run_id"] == run_id))
        controls = st.columns(4 if export else 3)
        controls[0].button("开始运行", type="primary", on_click=send, args=("/runs/start", "开始"),
                           disabled=disabled or active)
        if status == "paused":
            controls[1].button("继续", on_click=send, args=("/runs/pause?resume=true", "继续", run_id),
                               disabled=disabled)
        else:
            controls[1].button("暂停", on_click=send, args=("/runs/pause", "暂停", run_id),
                               disabled=disabled or not active)
        controls[2].button("结束", on_click=send, args=("/runs/finish", "结束", run_id),
                           disabled=disabled or not active)
        if export and run_id and not api_down:
            controls[3].link_button("导出运行包", f"{api}/runs/{run_id}/export")
        return disabled, active

    def vehicle_aliases(run_id, reports, current_vehicles):
        # 只用已发生报告分配本次运行的稳定匿名标签。
        alias_groups = st.session_state.setdefault("a_vehicle_aliases_by_run", {})
        aliases = alias_groups.setdefault(run_id, {})
        ordered = sorted((row for row in reports if row and row.get("run_id") == run_id),
                         key=lambda row: row["execution_seq"])
        for vehicles in [*(row.get("vehicles", []) for row in ordered), current_vehicles]:
            for vehicle in vehicles:
                session_id = vehicle["session_id"]
                if session_id not in aliases:
                    aliases[session_id] = f"vehicle{len(aliases) + 1:03d}"
        return aliases

    def simulation(data):
        show_service_status(data)
        if data.state is None:
            render_station({}, {}, {}, {}, stale=True)
            return
        state = data.state
        show_control_feedback()
        run_controls(state, api_down=data.api_down)
        label = {"real": "ACN-Data 真实历史会话回放", "fixture": "人工三车验收"}.get(
            state.get("data_mode"), "数据模式待确认")
        st.caption(label)
        snapshot, report = state["snapshot"] or {}, state["execution"] or {}
        current_vehicles = report.get("vehicles", snapshot.get("vehicles", []))
        try:
            aliases = vehicle_aliases(state["run_id"], [*data.series, report], current_vehicles)
            render_station(state, report, snapshot, aliases, stale=data.api_down or not state["edge_online"])
        except (KeyError, TypeError, ValueError):
            st.error("车辆数据字段与仿真接口不匹配，请检查设备报告版本。")

    def dashboard(data):
        st.subheader("运行看板")
        state, health, series, logs, metrics = data.state, data.health, data.series, data.logs, data.metrics
        api_down = data.api_down
        show_service_status(data)
        if state is None:
            return
        run_id, status = state["run_id"], state["status"]
        config_feedback = st.session_state.get("control_feedback_path") in {"/site/capacity", "/site/cloud-link"}
        if not config_feedback:
            show_control_feedback()
        disabled, active = run_controls(state, api_down=api_down, export=True)
        snapshot = state["snapshot"] or {}
        report = state["execution"] or {}
        data_mode = state.get("data_mode")
        if data_mode == "real":
            label = "真实历史会话回放（real）"
            st.success("真实历史会话 · ACN-Data数据驱动仿真；当前车辆和交付电量来自本次设备执行，不是实时实桩连接。")
        elif data_mode == "fixture":
            label = "人工三车验收（fixture）"
            st.info("人工三车验收 · 用于核对控制链路和电量，不能作为真实站点的实验结论。")
        else:
            label = "数据模式待确认"
            st.warning("云端尚未确认数据模式，请勿将当前状态作为真实数据演示。")
        strategy = health.get("strategy", config["strategy"])
        strategy_names = {"rolling_lp": "滚动线性规划（rolling_lp）", "edf": "最早离站优先（EDF）",
                          "equal_share": "动态均分（equal_share）", "fixture_share": "人工验收均分（fixture_share）",
                          "fixture_edf": "人工验收EDF（fixture_edf）"}
        st.caption(f"当前云端策略：{strategy_names.get(strategy, strategy)} · 求解器：{health.get('solver', config['solver'])}")
        source = health.get("data_source", {})
        if state["data_mode"] == "real" and source.get("acquisition") == "official_API":
            st.caption(f"数据来源：Caltech ACN-Data 官方API · {source.get('source_record_count', '—')}个真实历史会话 · "
                       f"{source.get('page_count', '—')}页完整下载 · 来源哈希 {source.get('source_sha256', '')[:12]}")
        if health.get("strategy_available") is False:
            st.error("正式调度策略尚不可用，请检查B模块；页面不会把人工策略替换为真实结果。")
        mode = state.get("mode")
        mode_notes = {"CLOUD": "云端调度：边缘按云端下发且通过校验的计划执行。",
                      "FALLBACK": "边缘接管：云链路不可用，由本地受限策略继续执行。",
                      "RESYNC": "恢复同步：先上报当前状态，再补传已发生的历史记录。"}
        st.caption("最近上报的运行模式：" + (f"{mode} · {mode_notes[mode]}" if mode in mode_notes else "等待运行状态"))
        st.caption(f"{label} · {run_id or '等待运行'} · {report.get('sim_time_utc', snapshot.get('sim_time_utc', '—'))}"
                   f" · {mode or '—'}")
        if not (snapshot or report):
            if not api_down:
                show_batch_comparison(data_mode, data.batch)
            return
        capacity = report.get("capacity_kw", snapshot.get("capacity_kw", 0))
        current_vehicles = report.get("vehicles", snapshot.get("vehicles", []))
        delivered = metrics.get("delivered_energy_kwh")
        exact = (metrics.get("energy_is_exact") is True and not isinstance(delivered, bool)
                 and isinstance(delivered, (int, float)) and math.isfinite(delivered) and delivered >= 0)
        with st.container(key="dashboard_metrics"):
            cards = st.columns(4)
            power = report.get("site_power_kw")
            cards[0].metric("实际总功率 (kW)", f"{power:g}" if power is not None else "—")
            cards[1].metric("站点容量 (kW)", f"{capacity:g}")
            cards[2].metric("当前连接车辆", len(current_vehicles))
            cards[3].metric("累计模型交付 (kWh)", f"{delivered:.3f}" if exact else "—")
        if exact:
            closed = metrics.get("closed_session_count", 0)
            st.caption(f"累计值由云端指标接口提供，含已结算离站的{closed}个会话和当前车辆实际执行记录；"
                       "车辆离站不会从总量扣除。这是模型交付电量，不是电池SOC。")
        else:
            st.caption("累计交付量正在等待完整的设备执行/离站结算记录或指标接口恢复；"
                       "页面不重积分功率、不读取历史最终电量、不填造累计值。")
        with st.container(border=True, key="run_configuration"):
            st.subheader("运行配置")
            left, right = st.columns(2)
            capacity_key = f"capacity_kw_{run_id}"
            duration_key = f"outage_duration_{run_id}"
            with left.form("capacity"):
                st.number_input("容量 (kW)", min_value=0.0, value=float(capacity), key=capacity_key)
                st.form_submit_button("调整容量", disabled=disabled or not active,
                                      on_click=submit_capacity, args=(run_id, capacity_key))
            with right.form("link"):
                st.number_input("模拟断云（仿真秒）", min_value=1, max_value=86400, value=600, key=duration_key)
                st.form_submit_button("注入断云", disabled=disabled or not active,
                                      on_click=submit_outage, args=(run_id, duration_key))
            if config_feedback:
                show_control_feedback()
            if status == "paused":
                st.caption("回放暂停时，断云时长在继续运行后按仿真时钟推进。")
        formal = metrics.get("formal_metrics", {})
        if isinstance(formal, dict) and formal.get("status") == "available" and metrics.get("closed_session_count"):
            st.subheader("B 指标 · 已离站会话")
            meta = {"strategy": strategy, "data_mode": data_mode}
            capacities = {row["capacity_kw"] for row in series}
            if len(capacities) <= 1:
                meta["capacity_kw"] = capacity
            if series:
                meta["window"] = {"window_start_utc": series[0]["sim_time_utc"], "run_end_utc": series[-1]["sim_time_utc"]}
            components_b.render_satisfaction_cards(formal, meta, st=st)
            if len(capacities) > 1:
                st.caption(f"运行期间容量范围 {min(capacities):g}–{max(capacities):g} kW")
        if not api_down:
            show_batch_comparison(data_mode, data.batch)
        if series:
            st.image(exported_power_svg([], series, strategy=strategy, mode=label), width="stretch")
        st.subheader("车辆")
        if report:
            try:
                aliases = vehicle_aliases(run_id, [*series, report], current_vehicles)
                rows = vehicle_rows(report, aliases=aliases)
                st.dataframe([{"匿名车辆": row["vehicle"], "状态": row["state"],
                               "实际功率 (kW)": row["actual_power_kw"], "目标 (kWh)": row["target_energy_kwh"],
                               "已交付 (kWh)": round(row["delivered_energy_kwh"], 4),
                               "本次目标完成 (%)": None if row["target_completion_percent"] is None
                               else round(row["target_completion_percent"], 1)} for row in rows],
                             hide_index=True, width="stretch")
            except (KeyError, TypeError, ValueError):
                st.error("执行报告字段不符合A组件约定，已停止显示车辆表，请检查三方消息版本。")
        else:
            st.info("已收到公开需求，正在等待设备实际执行报告；当前不填造实际功率。")
        events, acks, commands = st.tabs(["事件", "执行回执", "计划"])
        for tab, field in ((events, "events"), (acks, "acks"), (commands, "commands")):
            with tab:
                st.dataframe(logs.get(field, [])[::-1], hide_index=True, width="stretch")

    def simulation_page():
        refresh_dashboard("simulation_data", detailed=False)
        simulation(st.session_state.simulation_data)

    def power_page():
        refresh_dashboard("simulation_data", detailed=False)
        data = st.session_state.simulation_data
        show_service_status(data)
        state = data.state or {}
        report, snapshot = state.get("execution") or {}, state.get("snapshot") or {}
        current_vehicles = (report or snapshot).get("vehicles", [])
        try:
            aliases = vehicle_aliases(state.get("run_id"), [*data.series, report], current_vehicles)
            render_power(report, snapshot, aliases)
        except (KeyError, TypeError, ValueError):
            st.error("车辆数据字段与功率分配接口不匹配，请检查设备报告版本。")

    def dashboard_page():
        refresh_dashboard("dashboard_data", detailed=True)
        dashboard(st.session_state.dashboard_data)

    def database_page():
        try:
            current_run = get("/state").get("run_id")
        except requests.RequestException:
            current_run = None
        render_database(get, current_run)

    def free_scenario_page():
        render_free_scenario(config)

    page = st.navigation([
        st.Page(simulation_page, title="充电站仿真", default=True),
        st.Page(free_scenario_page, title="自由仿真", url_path="free-simulation"),
        st.Page(power_page, title="功率分配", url_path="power"),
        st.Page(dashboard_page, title="运行看板", url_path="dashboard"),
        st.Page(database_page, title="数据记录", url_path="database"),
    ])
    page.run()


if __name__ == "__main__":
    if "--check-config" in sys.argv:
        check_only_main("检查 Streamlit 的统一配置")
    else:
        render_page()
