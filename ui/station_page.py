"""P2 站级拓扑：从“车位”看谁在哪个桩、什么状态、充了多少。

3D 场景与 2D 车位网格由同一个自研组件承载，信息与交互完全一致；缺三维模型时自动切到 2D。
"""
from __future__ import annotations

from collections import Counter

import streamlit as st

from ui import kit
from ui.feed import is_active, read_live, vehicle_aliases, vehicle_history
from ui.kit import STATE_COLORS, STATE_LABELS
from ui.overview_view import banners
from ui.station_model import station_vehicles
from ui.station_view import render_station

TITLE = "站级拓扑"


def legend(rows):
    """状态图例 + 计数：四種状态的颜色语义全站固定。"""
    counts = Counter(row["status"] for row in rows)
    chips = "".join(
        f'<span><i style="background:{STATE_COLORS[state]}"></i>{STATE_LABELS[state]}<b class="mono">{counts[state]}</b></span>'
        for state in ("CHARGING", "QUEUED", "WAITING", "TARGET_MET"))
    return f'<div class="ev-chips">{chips}</div>'


def render(ctx):
    kit.page(TITLE, "物业视角：哪个车位有车、什么状态、充了多少。点击车位或从列表选车查看详情。")

    @st.fragment(run_every=ctx.refresh)
    def live():
        data = read_live(ctx.api, st.session_state.get("live"), now=kit.wall_now())
        st.session_state.live = data
        banners(data)
        state = data.state
        if state is None:
            render_station({}, {}, {}, {}, stale=True, key="station_scene")
            return
        run_id, active = state["run_id"], is_active(state)
        snapshot, report = state["snapshot"] or {}, state["execution"] or {}
        current = report.get("vehicles", snapshot.get("vehicles", []))
        aliases = vehicle_aliases(run_id, [*data.series, report], current)
        history = vehicle_history(ctx.api, run_id, active) or {}
        changes = {aliases[sid]: moment for sid, moment in history.get("last_change", {}).items() if sid in aliases}
        head, switch = st.columns([5, 2])
        head.markdown(legend(station_vehicles(report, snapshot, aliases)) if snapshot or report
                      else '<div class="ev-chips"><span>开始运行后，图例会显示各状态的在站车辆数</span></div>',
                      unsafe_allow_html=True)
        charging_only = switch.toggle("只看在充车辆", key="station_charging_only")
        try:
            render_station(state, report, snapshot, aliases, stale=data.api_down or not state["edge_online"],
                           charging_only=charging_only, last_change=changes, key="station_scene")
        except (KeyError, TypeError, ValueError):
            st.error("车辆数据字段与仿真接口不匹配，请检查设备报告版本。")
            return
        st.caption("3D 场景可拖动旋转、俯视、缩放和复位，也可切到 2D 车位网格，两者信息与交互一致；"
                   "车位与进出动画为示意，充电数值来自设备报告。")

    live()
    kit.footer()
