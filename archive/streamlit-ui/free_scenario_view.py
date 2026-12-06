"""Streamlit page for adding and operating vehicles in a free scenario."""

from datetime import datetime, timezone
from math import fsum
from time import monotonic
from zoneinfo import ZoneInfo

import streamlit as st

from ui import kit
from ui.free_scenario import FreeScenario, STRATEGIES
from ui.station_model import STATION_BAY_COUNT, station_model
from ui.station_view import station_component


LOCAL_ZONE = ZoneInfo("Asia/Shanghai")


def local_time(instant):
    return instant.astimezone(LOCAL_ZONE).strftime("%m-%d %H:%M")


def render_free_scenario(config):
    kit.page("场景编辑（自由仿真）", "演示工具：从空站添加车辆、设定目标，不依赖历史数据。场景只保存在当前浏览器会话中。")
    if "free_scenario" not in st.session_state:
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        st.session_state.free_scenario = FreeScenario(now, config["capacity_kw"], config["efficiency"])
    scenario = st.session_state.free_scenario

    add_column, settings_column = st.columns([3, 2])
    with add_column.form("free_add"):
        st.markdown("**添加车辆**")
        arrival_column, stay_column = st.columns(2)
        arrival = arrival_column.number_input("几分钟后到达（0 为立即进站）", 0, 1440, 0)
        stay = stay_column.number_input("预计停留（分钟）", 1, 1440, 90)
        target_column, power_column = st.columns(2)
        target = target_column.number_input("目标电量（kWh）", min_value=0.1, max_value=300.0, value=6.0, step=0.5)
        default_power = float(config["max_vehicle_power_kw"])
        limit = power_column.number_input("单车功率上限（kW）", min_value=0.01, max_value=max(350.0, default_power),
                                          value=default_power, step=0.5)
        if st.form_submit_button("添加车辆", type="primary"):
            vehicle = scenario.add(arrival, stay, target, limit)
            st.success(f"{vehicle.name} · {vehicle.state(scenario.now)}")
    with settings_column.form("free_settings"):
        st.markdown("**站点设置**")
        capacity = st.number_input("站点总容量（kW）", min_value=0.0,
                                   max_value=max(5000.0, float(config["capacity_kw"])),
                                   value=float(scenario.capacity), step=1.0)
        strategy = st.selectbox("调度策略", tuple(STRATEGIES), format_func=STRATEGIES.get,
                                index=list(STRATEGIES).index(scenario.strategy))
        if st.form_submit_button("应用设置"):
            scenario.configure(capacity, strategy)

    @st.fragment(run_every=1 if st.session_state.get("free_playing") else None)
    def live_scene():
        playing = st.session_state.get("free_playing", False)
        now = monotonic()
        if playing and now >= st.session_state.free_next_tick:
            scenario.advance()
            st.session_state.free_next_tick = now + 1

        play, step, clock = st.columns([1, 1, 2])
        if play.button("暂停仿真" if playing else "开始仿真", key="free_play", type="primary"):
            st.session_state.free_playing = not playing
            st.session_state.free_next_tick = monotonic() + 1
            st.rerun(scope="app")
        if step.button("推进 1 分钟", key="free_step", disabled=playing):
            scenario.advance()
        clock.caption(f"仿真时间 {local_time(scenario.now)}（仿真 · 北京时间） · 策略：{STRATEGIES[scenario.strategy]}")

        present = [vehicle for vehicle in scenario.vehicles if vehicle.bay is not None]
        waiting = [vehicle for vehicle in scenario.vehicles if vehicle.state(scenario.now) == "场外排队"]
        occupancy, queue, power = st.columns(3)
        occupancy.metric("充电车位占用", f"{len(present)} / {STATION_BAY_COUNT}")
        queue.metric("场外排队", len(waiting))
        power.metric("实际输出 / 站点容量（kW）", f"{fsum(v.power for v in present):.3f} / {scenario.capacity:g}")

        rows = []
        for vehicle in present:
            status = "TARGET_MET" if vehicle.delivered >= vehicle.target else "CHARGING" if vehicle.power else "QUEUED"
            rows.append({"vehicle": vehicle.name, "state": vehicle.state(scenario.now), "status": status,
                         "actual_power_kw": vehicle.power, "delivered_energy_kwh": vehicle.delivered,
                         "target_energy_kwh": vehicle.target, "target_completion_percent": 100 * vehicle.delivered / vehicle.target,
                         "bay": vehicle.bay, "departure": vehicle.departure.isoformat()})
        try:
            model = station_model()
        except (ImportError, OSError, RuntimeError):
            model = None
        station_component()(key="free_scenario_station", data={
            "run": scenario.id, "vehicles": rows, "model": model, "bay_count": STATION_BAY_COUNT,
            "feed": "自由仿真", "time": local_time(scenario.now), "zone": LOCAL_ZONE.key,
            "overlay": "" if model else "", "charging_only": False,
            "empty": "添加车辆后可在这里查看在位车辆。",
        })

        if scenario.vehicles:
            st.markdown("**车辆与排队记录**")
            st.dataframe([{
                "车辆": vehicle.name, "状态": vehicle.state(scenario.now),
                "车位": f"P{vehicle.bay + 1:02d}" if vehicle.bay is not None else "—",
                "到达": local_time(vehicle.arrival), "预计离站": local_time(vehicle.departure),
                "实际功率（kW）": round(vehicle.power, 6),
                "已交付（kWh）": round(vehicle.delivered, 4), "目标（kWh）": vehicle.target,
                "实际离站": local_time(vehicle.left_at) if vehicle.left_at else "—",
            } for vehicle in scenario.vehicles], hide_index=True, width="stretch")
        current = [vehicle.name for vehicle in present + waiting]
        selected = st.selectbox("提前离站", current, index=None, placeholder="选择在位或排队车辆", key="free_departure")
        if st.button("让所选车辆离站", key="free_leave", disabled=selected is None):
            scenario.leave(next(vehicle for vehicle in scenario.vehicles if vehicle.name == selected))
            st.rerun()

    live_scene()
    kit.footer()
