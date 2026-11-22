"""Streamlit presents the FastAPI state and forwards operations through HTTP."""
import sys
from uuid import uuid4

import requests
import streamlit as st

from src.common.config import load_config
from src.common.entrypoint import check_only_main
from src.experiments.records import power_figure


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
            state = get("/state")
            run_id = state["run_id"]
            series = get("/series", run_id=run_id) if run_id else []
            logs = get("/events", run_id=run_id) if run_id else {}
            st.session_state.cached = (state, series, logs)
            api_down = False
        except requests.RequestException:
            api_down = True
            st.warning("云端 API 连接中断，数据可能陈旧。")
            if "cached" not in st.session_state:
                return
            state, series, logs = st.session_state.cached
            run_id = state["run_id"]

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
        label = "人工三车" if state["data_mode"] == "fixture" else "真实回放"
        st.caption(f"{label} · {run_id or '等待运行'} · {report.get('sim_time_utc', snapshot.get('sim_time_utc', '—'))}"
                   f" · {state['mode'] or '—'}")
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

        left, right = st.columns(2)
        power = report.get("site_power_kw")
        left.metric("实际总功率 (kW)", f"{power:g}" if power is not None else "—")
        right.metric("站点容量 (kW)", f"{capacity:g}")
        if series:
            st.plotly_chart(power_figure(series), width="stretch")
        st.subheader("车辆")
        st.dataframe([{"会话": v["session_id"], "插口": v["station_id"], "状态": v["state"],
                       "实际功率 (kW)": v.get("actual_power_kw"), "目标 (kWh)": v["target_energy_kwh"],
                       "已交付 (kWh)": round(v["delivered_energy_kwh"], 4)}
                      for v in report.get("vehicles", snapshot.get("vehicles", []))],
                     hide_index=True, width="stretch")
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
            rows = [row for row in latest["runs"] if row["capacity_ratio"] is not None and not row["scenario"]]
            st.dataframe([{"策略": row["strategy"], "容量 (kW)": row["capacity_kw"],
                           "满足率": row["metrics"].get("service_ratio"),
                           "峰值 (kW)": row["metrics"].get("peak_kw")} for row in rows],
                         hide_index=True, width="stretch")

    dashboard()


if __name__ == "__main__":
    if "--check-config" in sys.argv:
        check_only_main("检查 Streamlit 的统一配置")
    else:
        render_page()
