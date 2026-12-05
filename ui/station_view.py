"""Mount the live scene with public, anonymized telemetry."""

from pathlib import Path

import streamlit as st

from ui.station_model import STATION_BAY_COUNT, allocate_bays, station_model, station_vehicles


@st.cache_resource
def station_component():
    folder = Path(__file__).parent
    assets = {suffix: (folder / f"station.{suffix}").read_text(encoding="utf-8")
              for suffix in ("html", "css", "js")}
    return st.components.v2.component("ev_charge_station", **assets)


def render_station(state, report, snapshot, aliases, *, stale):
    run_id = state.get("run_id")
    previous_run, previous_bays, *_ = st.session_state.get("station_bays", (None, {}))
    rows = station_vehicles(report, snapshot, aliases)
    bays = allocate_bays(previous_bays if previous_run == run_id else {}, [row["vehicle"] for row in rows])
    st.session_state.station_bays = (run_id, bays)
    for row in rows:
        row["bay"] = bays.get(row["vehicle"])

    try:
        model = station_model()
    except (ImportError, OSError, RuntimeError) as exc:
        model = None
        st.warning(f"三维模型暂不可用，仍可查看车辆数据。请检查 PyBullet 环境。{exc}")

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
    st.subheader("充电站仿真")
    station_component()(key="charging_station_scene", data={
        "run": run_id, "vehicles": rows, "model": model, "feed": feed, "bay_count": STATION_BAY_COUNT,
        "time": f"{time}（仿真时间）" if time else "",
        "overlay": "模型暂不可用" if model is None else "", "empty": empty,
    })
    if len(rows) > len(bays):
        st.info(f"另有 {len(rows) - len(bays)} 辆车可在车辆列表和「功率分配」中查看。")
    st.caption("PyBullet 场景 · 拖动旋转视角，点击车辆或从列表选择。车位与进出动画为示意，充电数值来自设备报告。")
