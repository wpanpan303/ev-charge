"""站级拓扑：3D 车位场景与 2D 车位网格是同一个自研组件的两种视图，信息与交互完全一致。

缺三维模型时组件自动切到 2D 网格：页面不弹报错，只在底部用一行小字说明。
"""

import streamlit as st

from ui import kit
from ui.station_model import STATION_BAY_COUNT, allocate_bays, station_model, station_vehicles


def station_component():
    return kit.component("station", "station.js")


def scene_data(run_id, rows, model, feed, time, empty, *, charging_only=False):
    return {
        "run": run_id, "vehicles": rows, "model": model, "feed": feed, "bay_count": STATION_BAY_COUNT,
        "time": f"{time}（仿真）" if time else "", "overlay": "", "empty": empty,
        "charging_only": charging_only,
    }


def render_station(state, report, snapshot, aliases, *, stale, charging_only=False, last_change=None,
                   key="charging_station_scene"):
    run_id = state.get("run_id")
    previous_run, previous_bays, *_ = st.session_state.get("station_bays", (None, {}))
    rows = station_vehicles(report, snapshot, aliases)
    bays = allocate_bays(previous_bays if previous_run == run_id else {}, [row["vehicle"] for row in rows])
    st.session_state.station_bays = (run_id, bays)
    for row in rows:
        row["bay"] = bays.get(row["vehicle"])
        moment = (last_change or {}).get(row["vehicle"])
        row["last_change"] = kit.clock(moment, seconds=True) if moment is not None else None

    time = (report or snapshot).get("sim_time_utc")
    status = state.get("status")
    if stale:
        feed = "连接中断 · 最近记录" if time else "等待服务连接"
    elif status == "paused":
        feed = "已暂停"
    elif status == "finished":
        feed = "运行已结束"
    elif report:
        feed = "设备执行报告"
    elif snapshot:
        feed = "等待设备执行报告"
    else:
        feed = "等待开始运行"

    empty = "当前没有在站车辆。" if time else "开始运行后，已连接车辆会出现在这里。"
    if stale and not time:
        empty = "服务连接恢复后，可在此查看车辆信息。"
    station_component()(key=key, data=scene_data(
        run_id, rows, station_model(), feed, kit.clock(time, seconds=True), empty, charging_only=charging_only))
    if len(rows) > len(bays):
        st.info(f"另有 {len(rows) - len(bays)} 辆车可在「功率分配」中查看。")
