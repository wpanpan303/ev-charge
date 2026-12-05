"""Live per-vehicle power from the latest device execution report."""

import streamlit as st

from ui.station_model import station_vehicles


def render_power(report, snapshot, aliases):
    st.subheader("实时功率分配")
    source = report or snapshot
    if not source:
        st.info("等待仿真开始。车辆连接后，可在这里查看各车的功率分配。")
        return

    st.caption(f"仿真时间 {source['sim_time_utc']}")
    rows = station_vehicles(report, snapshot, aliases)
    total = report.get("site_power_kw")
    capacity = source["capacity_kw"]
    drawing_power = [row for row in rows if (row["actual_power_kw"] or 0) > 0]
    with st.container(key="dashboard_metrics"):
        actual_card, capacity_card, charging_card = st.columns(3)
        actual_card.metric("站点实际总功率 (kW)", f"{total:g}" if total is not None else "—")
        capacity_card.metric("站点功率上限 (kW)", f"{capacity:g}")
        charging_card.metric("当前供电车辆", str(len(drawing_power)) if report else "—")

    if not report:
        st.info("等待设备执行报告，实际功率将在收到报告后显示。")
    if not rows:
        st.info("当前没有连接车辆。")
        return
    charging_only = st.toggle("仅显示正在供电的车辆", disabled=not report, key="power_charging_only")
    visible = drawing_power if charging_only and report else rows
    if not visible:
        st.info("当前没有车辆在取电。")
        return

    allocation = []
    for row in sorted(visible, key=lambda item: -(item["actual_power_kw"] or 0)):
        power = row["actual_power_kw"]
        allocation.append({
            "车辆": row["vehicle"], "状态": row["state"],
            "实际功率 (kW)": power, "单车上限 (kW)": row["max_power_kw"],
            "实际功率占比": None if power is None or not total else 100 * power / total,
        })
    st.dataframe(allocation, hide_index=True, width="stretch", column_config={
        "实际功率 (kW)": st.column_config.NumberColumn(format="%.3f"),
        "单车上限 (kW)": st.column_config.NumberColumn(format="%.3f"),
        "实际功率占比": st.column_config.ProgressColumn(
            format="%.1f%%", min_value=0, max_value=100,
            help="该车的实际功率占站点实际总功率的比例。站点未供电时留空。",
        ),
    })
