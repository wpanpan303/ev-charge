"""P7 运行配置：低频但必须安全的操作区。每个写动作都是显式按钮，旁边写明后果。

调度策略只读展示：策略由 config/base.yaml 的 strategy 字段决定，云端重启后才生效，
后端目前没有“换策略重启”接口，所以这里不提供该按钮，也不假装能切。
"""
from __future__ import annotations

import streamlit as st

from ui import controls, kit
from ui.feed import read_live
from ui.kit import DATA_MODES, STATUS_LABELS, STRATEGIES
from ui.overview_view import banners, data_mode_note

TITLE = "运行配置"


def render(ctx):
    kit.page(TITLE, "低频但必须安全的操作区：每个按钮旁都注明后果；刷新页面本身不发任何写请求。")

    @st.fragment(run_every=ctx.refresh)
    def live():
        if st.session_state.get("pending") and not st.session_state.pop("control_sent_on_click", False):
            controls.poll(ctx.api)
        data = read_live(ctx.api, st.session_state.get("live"), now=kit.wall_now())
        st.session_state.live = data
        banners(data)
        state = data.state
        if state is None:
            kit.note("info", "尚未取得运行状态。云端 API 启动后，这里会出现控制按钮。")
            return
        data_mode_note(state)
        controls.show_feedback()
        run_id, running = state["run_id"], controls.is_running(state)
        disabled = controls.blocked(state, data.api_down)
        report, snapshot = state["execution"] or {}, state["snapshot"] or {}
        capacity = report.get("capacity_kw", snapshot.get("capacity_kw"))
        strategy = data.health.get("strategy", ctx.config["strategy"])
        name, tendency = STRATEGIES.get(strategy, (strategy, ""))

        playback, power, outage, policy = st.columns(4)
        with playback.container(border=True):
            st.markdown(kit.panel_title("回放控制", "仿真时钟"), unsafe_allow_html=True)
            start, hold, stop = st.columns(3)
            start.button("开始", type="primary", key="config_start", disabled=disabled or running,
                         on_click=controls.send, args=(ctx.api, "/runs/start", "开始运行"), help=controls.CONSEQUENCE["start"])
            if state["status"] == "paused":
                hold.button("继续", key="config_resume", disabled=disabled, on_click=controls.send,
                            args=(ctx.api, "/runs/pause?resume=true", "继续运行", run_id), help=controls.CONSEQUENCE["resume"])
            else:
                hold.button("暂停", key="config_pause", disabled=disabled or not running, on_click=controls.send,
                            args=(ctx.api, "/runs/pause", "暂停", run_id), help=controls.CONSEQUENCE["pause"])
            stop.button("结束", key="config_finish", disabled=disabled or not running, on_click=controls.send,
                        args=(ctx.api, "/runs/finish", "结束", run_id), help=controls.CONSEQUENCE["finish"])
            st.caption("开始：从首个事件推进 · 暂停：停止当前供电 · 结束：重置仿真时钟，本次运行不可再继续")

        def submit_capacity():
            # 表单提交回调里读取输入值；读不到就不发，避免把 None 当成容量发出去。
            value = st.session_state.get(capacity_key)
            if value is None:
                st.session_state.result = (False, "调整容量未生效 · 未读取到容量输入，请重新输入后再提交。")
                return
            controls.send(ctx.api, "/site/capacity", "调整容量", run_id, capacity_kw=float(value))

        def submit_outage():
            value = st.session_state.get(outage_key)
            if value is None:
                st.session_state.result = (False, "注入断云未生效 · 未读取到时长输入，请重新输入后再提交。")
                return
            controls.send(ctx.api, "/site/cloud-link", "注入断云", run_id, duration_sim_seconds=int(value))

        capacity_key, outage_key = f"capacity_kw_{run_id}", f"outage_duration_{run_id}"
        with power.container(border=True):
            st.markdown(kit.panel_title("容量调整", "站点功率上限"), unsafe_allow_html=True)
            with st.form("capacity"):
                st.number_input("容量 (kW)", min_value=0.0, value=float(capacity or 0.0), step=1.0, key=capacity_key)
                st.form_submit_button("调整容量", disabled=disabled or not running, on_click=submit_capacity,
                                      help=controls.CONSEQUENCE["capacity"])
            st.caption(f"下个决策点生效；当前容量 {kit.kw(capacity)} kW")

        with outage.container(border=True):
            st.markdown(kit.panel_title("断云注入", "模拟云端链路中断"), unsafe_allow_html=True)
            with st.form("cloud_link"):
                st.number_input("持续时长（仿真秒）", min_value=1, max_value=86400, value=600, step=60, key=outage_key)
                st.form_submit_button("注入断云", disabled=disabled or not running, on_click=submit_outage,
                                      help=controls.CONSEQUENCE["cloud-link"])
            st.caption("期间由边缘本地 EDF 接管；恢复后进入 RESYNC，补传断云期间的记录")

        with policy.container(border=True):
            st.markdown(kit.panel_title("调度策略", "只读"), unsafe_allow_html=True)
            st.markdown(f'<div class="ev-strategy"><b>{name}</b><span>{tendency}</span></div>', unsafe_allow_html=True)
            st.caption(f"求解器 {data.health.get('solver', ctx.config['solver'])} · 策略由 config/base.yaml 的 strategy 字段决定，"
                       "修改后重启服务生效；后端暂未提供换策略重启接口。")

        st.markdown(kit.panel_title("当前生效"), unsafe_allow_html=True)
        left, middle, right = st.columns(3)
        left.metric("站点容量", kit.kw(capacity), "kW")
        middle.metric("运行状态", STATUS_LABELS.get(state["status"], "未运行"),
                      DATA_MODES.get(state.get("data_mode"), ""), delta_color="off")
        right.metric("在站车辆", str(len(report.get("vehicles", snapshot.get("vehicles", [])))) if snapshot or report
                     else kit.MISSING, "辆", delta_color="off")

    live()
    kit.footer()
