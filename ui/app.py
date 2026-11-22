"""Streamlit presents the FastAPI state and forwards operations through HTTP."""
import math
import sys
from uuid import uuid4

import requests
import streamlit as st

from src.common.config import load_config
from src.common.entrypoint import check_only_main
from src.experiments.records import power_figure
from ui.a_components import vehicle_rows
from ui import components_b


def render_page():
    config = load_config()
    api = f"http://{config['api']['host']}:{config['api']['port']}"
    st.set_page_config(page_title="园区充电调度", layout="wide")
    st.title("园区充电调度")

    def get(path, **params):
        response = requests.get(api + path, params=params, timeout=2)
        response.raise_for_status()
        return response.json()

    def send(path, label, run_id=None, **options):
        st.session_state.pending = (path, label, {"run_id": run_id, "request_id": uuid4().hex, **options})
        st.session_state.result = None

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
            st.session_state.result = (result["accepted"], f"{label} · {result['reason']}")
        except (requests.ConnectionError, requests.Timeout):
            return
        except requests.RequestException as exc:
            st.session_state.result = (False, f"{label} · {exc}")
        st.session_state.pending = None

    @st.fragment(run_every=config["dashboard"]["refresh_wall_seconds"])
    def dashboard():
        try:
            health = get("/health")
            state = get("/state")
            run_id = state["run_id"]
            series = get("/series", run_id=run_id) if run_id else []
            logs = get("/events", run_id=run_id) if run_id else {}
            st.session_state.cached = (state, series, logs)
            st.session_state.cached_health = health
            api_down = False
        except requests.RequestException:
            api_down = True
            st.warning("云端 API 连接中断，数据可能陈旧。")
            if "cached" not in st.session_state:
                return
            state, series, logs = st.session_state.cached
            health = st.session_state.get("cached_health", {})
            run_id = state["run_id"]

        metrics = {}
        if run_id and not api_down:
            try:
                metrics = get("/metrics", run_id=run_id)
            except requests.RequestException:
                # 指标接口暂不可用时留空，不用功率积分或旧缓存补一个看似精确的值。
                pass
        if not api_down:
            poll_control()
        pending = st.session_state.get("pending")
        if pending:
            st.info(f"等待边缘确认 · {pending[1]}")
            if st.button("停止等待"):
                st.session_state.pending = None
        if result := st.session_state.get("result"):
            (st.success if result[0] else st.error)(result[1])
        if not state["edge_online"]:
            st.warning("边缘心跳中断，当前数据可能陈旧。")

        disabled = bool(api_down or pending or not state["edge_online"])
        status = state["status"]
        active = bool(run_id and status != "finished"
                      and (not state["edge_run_known"] or state["edge_run_id"] == run_id))
        controls = st.columns(4)
        controls[0].button("开始运行", on_click=send, args=("/runs/start", "开始"), disabled=disabled or active)
        if status == "paused":
            controls[1].button("继续", on_click=send, args=("/runs/pause?resume=true", "继续", run_id),
                               disabled=disabled)
        else:
            controls[1].button("暂停", on_click=send, args=("/runs/pause", "暂停", run_id),
                               disabled=disabled or not active)
        controls[2].button("结束", on_click=send, args=("/runs/finish", "结束", run_id),
                           disabled=disabled or not active)
        if run_id and not api_down:
            controls[3].link_button("导出运行包", f"{api}/runs/{run_id}/export")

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
            return
        capacity = report.get("capacity_kw", snapshot.get("capacity_kw", 0))
        with st.expander("运行配置"):
            left, right = st.columns(2)
            with left.form("capacity"):
                desired = st.number_input("容量 (kW)", min_value=0.0, value=float(capacity))
                if st.form_submit_button("调整容量", disabled=disabled or not active):
                    send("/site/capacity", "调容", run_id, capacity_kw=desired)
            with right.form("link"):
                duration = st.number_input("模拟断云（仿真秒）", min_value=1, max_value=86400, value=600)
                if st.form_submit_button("注入断云", disabled=disabled or not active):
                    send("/site/cloud-link", "断云", run_id, duration_sim_seconds=duration)

        # 只用已发生报告分配本次run稳定的匿名标签，不在UI侧推算总电量。
        observed = {}
        reports = [row for row in [*series, report] if row and row.get("run_id") == run_id]
        for recorded in sorted(reports, key=lambda row: row["execution_seq"]):
            for vehicle in recorded.get("vehicles", []):
                observed[vehicle["session_id"]] = vehicle
        alias_groups = st.session_state.setdefault("a_vehicle_aliases_by_run", {})
        aliases = alias_groups.setdefault(run_id, {})
        for session_id in observed:
            if session_id not in aliases:
                aliases[session_id] = f"vehicle{len(aliases) + 1:03d}"
        current_vehicles = report.get("vehicles", snapshot.get("vehicles", []))
        for vehicle in current_vehicles:
            if vehicle["session_id"] not in aliases:
                aliases[vehicle["session_id"]] = f"vehicle{len(aliases) + 1:03d}"
        cards = st.columns(4)
        power = report.get("site_power_kw")
        cards[0].metric("实际总功率 (kW)", f"{power:g}" if power is not None else "—")
        cards[1].metric("站点容量 (kW)", f"{capacity:g}")
        cards[2].metric("当前连接车辆", len(current_vehicles))
        delivered = metrics.get("delivered_energy_kwh")
        exact = (metrics.get("energy_is_exact") is True and not isinstance(delivered, bool)
                 and isinstance(delivered, (int, float)) and math.isfinite(delivered) and delivered >= 0)
        cards[3].metric("累计模型交付 (kWh)", f"{delivered:.3f}" if exact else "—")
        if exact:
            closed = metrics.get("closed_session_count", 0)
            st.caption(f"累计值由云端指标接口提供，含已结算离站的{closed}个会话和当前车辆实际执行记录；"
                       "车辆离站不会从总量扣除。这是模型交付电量，不是电池SOC。")
        else:
            st.caption("累计交付量正在等待完整的设备执行/离站结算记录或指标接口恢复；"
                       "页面不重积分功率、不读取历史最终电量、不填造累计值。")
        formal = metrics.get("formal_metrics", {})
        if isinstance(formal, dict) and formal.get("status") == "available":
            with st.expander("B正式指标 · 已结算会话"):
                st.caption("当前仅统计已经收到离站结算的会话；运行尚未结束时，这些值不代表完整日期实验结论。")
                values = st.columns(3)
                for column, title, key, suffix in (
                    (values[0], "需求电量满足率", "satisfaction_percent", "%"),
                    (values[1], "车辆完成率", "completion_percent", "%"),
                    (values[2], "未满足电量", "total_unmet_kwh", " kWh"),
                ):
                    value = formal.get(key)
                    column.metric(title, f"{value:.2f}{suffix}" if isinstance(value, (int, float)) else "—")
        if series:
            st.plotly_chart(power_figure(series), width="stretch")
        st.subheader("车辆")
        if report:
            try:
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
                st.dataframe(logs.get(field, [])[-25:][::-1], hide_index=True, width="stretch")

        with st.expander("批量策略对比"):
            if api_down:
                return
            try:
                latest = get("/batch/latest")
            except requests.RequestException:
                st.info("批量结果暂时无法读取。")
                return
            rows = [row for row in latest.get("runs", []) if row.get("capacity_ratio") is not None and not row.get("scenario")]
            if data_mode == "real":
                # 真实模式只展示正式B策略，人工fixture结果不能混进真实对比表。
                rows = [row for row in rows if row.get("strategy") in {"equal_share", "edf", "rolling_lp", "asap", "asap_reference"}]
            if not rows:
                st.info("当前数据模式尚无可展示的批量策略比较结果。完成正式批量运行后，此处自动读取API结果。")
                return
            st.caption("三种受限策略使用同一设备模型；ASAP仅为无站级容量限制的独立参考。数值来自本次数据模式的批量产物。")
            comparison = [dict(row["metrics"], run_id=row["run_id"],
                               strategy=row["strategy"], capacity_kw=row["capacity_kw"])
                          for row in rows]
            components_b.render_comparison_chart(comparison, st=st)
            st.dataframe([{"策略": strategy_names.get(row["strategy"], row["strategy"]), "容量 (kW)": row["capacity_kw"],
                           "需求满足率 (%)": row["metrics"].get("satisfaction_percent"),
                           "车辆完成率 (%)": row["metrics"].get("completion_percent"),
                           "未满足电量 (kWh)": row["metrics"].get("total_unmet_kwh"),
                           "峰值 (kW)": row["metrics"].get("peak_power_kw", row["metrics"].get("peak_kw")),
                           "削峰比例 (%)": row["metrics"].get("peak_reduction_percent")} for row in rows],
                         hide_index=True, width="stretch")

    dashboard()


if __name__ == "__main__":
    if "--check-config" in sys.argv:
        check_only_main("检查 Streamlit 的统一配置")
    else:
        render_page()
