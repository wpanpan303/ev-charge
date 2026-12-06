"""P3 功率分配：从“车辆”看分配结果——每辆车分到多少功率，为什么是这个数。"""
from __future__ import annotations

import html

import streamlit as st

from ui import kit
from ui.feed import is_active, read_live, vehicle_aliases, vehicle_history
from ui.kit import STATE_COLORS, STRATEGIES
from ui.overview_view import banners
from ui.station_model import station_vehicles

TITLE = "功率分配"
SORTS = {"实际功率": ("power_value", True), "剩余需求": ("remaining_value", True), "离站时间": ("departure_value", False)}


def sort_rows(table, key):
    """排序字段为空的行排在最后。"""
    field, descending = SORTS[key]
    return sorted(table, key=lambda row: (row[field] is None, -row[field] if descending else row[field]))


def explain(row, *, strategy, capacity, present, now):
    """只用已经发生的事实解释分配：状态、剩余电量、距离站时间、按上限充满需要多久。"""
    status, power, limit = row["status"], row["actual_power_kw"] or 0.0, row["max_power_kw"] or 0.0
    target, delivered = row["target_energy_kwh"], row["delivered_energy_kwh"]
    remaining = max(0.0, target - delivered) if target is not None and delivered is not None else None
    hours_left = (kit.epoch(row["departure"]) - now) / 3600 if row.get("departure") and now is not None else None
    needed = remaining / limit if remaining is not None and limit > 0 else None
    lp = strategy in {"rolling_lp", "auto"}
    if status == "WAITING":
        text = "车辆尚未申报目标电量与离站时间，调度器不会给它分配功率。"
    elif status == "TARGET_MET":
        text = "本次目标已达成，已停止供电，离站前不再占用站点功率。"
    elif power > 0 and lp:
        text = ("两阶段 LP 按离站时间与剩余电量整体优化。这辆车距离站还有 "
                f"{kit.num(hours_left, 1)} 小时，按上限 {limit:.1f} kW 充满剩余 {kit.kwh(remaining)} kWh "
                f"需 {kit.num(needed, 1)} 小时，本时段分到 {power:.1f} kW。")
    elif power > 0 and strategy == "edf":
        text = f"EDF 按离站先后分配：这辆车距离站 {kit.num(hours_left, 1)} 小时，本时段分到 {power:.1f} kW。"
    elif power > 0 and strategy == "equal_share":
        share = capacity / present if present else 0
        text = f"均分：站点容量 {capacity:g} kW 在 {present} 辆在站车辆间平均分配（{share:.2f} kW/辆），再受单车上限 {limit:.1f} kW 约束。"
    elif power > 0:
        text = f"本时段分到 {power:.1f} kW，不超过单车上限 {limit:.1f} kW。"
    elif lp and status == "QUEUED":
        text = "时间宽裕，LP 把这辆车的充电推迟到后面的时段，本时段功率为 0，属正常调度结果。"
    elif status == "QUEUED":
        text = "车辆在位等待供电：可能是站点容量已被其他车辆占满，或容量被调到 0。"
    else:
        text = "本时段未分配功率。"
    facts = [("实际功率", f"{power:.2f} kW"), ("剩余需求", kit.kwh(remaining) + " kWh"),
             ("距离站", f"{hours_left:.1f} h" if hours_left is not None else kit.MISSING),
             ("按上限充满需", f"{needed:.1f} h" if needed is not None else kit.MISSING)]
    return text, facts


def table_rows(rows, traces, *, strategy, capacity, total, present, now):
    """traces：匿名车辆号 → [(Unix 秒, kW)]，来自完整执行报告。占比按站点实际总功率计算，站点未供电时留空。"""
    table = []
    for row in rows:
        power, total_limit = row["actual_power_kw"], row["max_power_kw"]
        target, delivered = row["target_energy_kwh"], row["delivered_energy_kwh"]
        remaining = max(0.0, target - delivered) if target is not None and delivered is not None else None
        text, facts = explain(row, strategy=strategy, capacity=capacity, present=present, now=now)
        points = traces.get(row["vehicle"], [])
        share = 100 * power / total if power is not None and total else None
        table.append({
            "id": row["vehicle"], "vehicle": row["vehicle"], "state": row["state"], "color": STATE_COLORS[row["status"]],
            "power": kit.num(power, 1), "limit": kit.num(total_limit, 1), "limitValue": total_limit,
            "share": share or 0, "share_text": f"{share:.1f}%" if share is not None else kit.MISSING,
            "remaining": kit.kwh(remaining), "remaining_value": remaining, "power_value": power,
            "departure": kit.clock(row["departure"]), "departure_value": kit.epoch(row["departure"]),
            "history": [[point[0], point[1]] for point in points],
            "range": [kit.clock(points[0][0]), kit.clock(points[-1][0])] if points else ["", ""],
            "why": html.escape(text), "facts": [(html.escape(name), html.escape(value)) for name, value in facts],
        })
    return table


def render(ctx):
    kit.page(TITLE, "从车辆看分配结果：每辆车分到多少功率、为什么是这个数。点行展开该车的功率历史。")

    @st.fragment(run_every=ctx.refresh)
    def live():
        data = read_live(ctx.api, st.session_state.get("live"), now=kit.wall_now())
        st.session_state.live = data
        banners(data)
        state = data.state or {}
        report, snapshot = state.get("execution") or {}, state.get("snapshot") or {}
        total = report.get("site_power_kw")
        capacity = report.get("capacity_kw", snapshot.get("capacity_kw"))
        columns = st.columns(3)
        columns[0].metric("站点实际总功率", kit.kw(total), "kW")
        columns[1].metric("站点功率上限", kit.kw(capacity), "kW")
        columns[2].metric("当前供电车辆", str(sum(1 for row in report.get("vehicles", []) if (row.get("actual_power_kw") or 0) > 0))
                          if report else kit.MISSING, "辆")
        if not (snapshot or report):
            kit.note("info", "等待开始运行。车辆连接后，可在这里查看各车的功率分配。")
            return
        strategy = data.health.get("strategy", ctx.config["strategy"])
        name, tendency = STRATEGIES.get(strategy, (strategy, ""))
        kit.note("info", f"当前策略：{name} —— {tendency}。")
        run_id, active = state["run_id"], is_active(state)
        current = report.get("vehicles", snapshot.get("vehicles", []))
        aliases = vehicle_aliases(run_id, [*data.series, report], current)
        rows = station_vehicles(report, snapshot, aliases)
        if not rows:
            kit.note("info", "当前没有连接车辆。")
            return
        history = vehicle_history(ctx.api, run_id, active) or {}
        traces = {aliases[sid]: points for sid, points in history.get("history", {}).items() if sid in aliases}
        table = table_rows(rows, traces, strategy=strategy, capacity=capacity, total=total, present=len(rows),
                           now=kit.epoch(report.get("sim_time_utc")))
        sort, switch = st.columns([3, 2])
        order = sort.segmented_control("排序", list(SORTS), default="实际功率", label_visibility="collapsed")
        charging_only = switch.toggle("仅显示正在供电的车辆", key="power_charging_only")
        visible = [row for row in table if row["power_value"] > 0] if charging_only else table
        if not visible:
            kit.note("info", "该筛选下没有正在供电的车辆。")
        kit.component("powertable", "powertable.js")(
            key="power_table", data={"rows": sort_rows(visible, order or "实际功率"), "empty": "该筛选下没有正在供电的车辆。"})
        if (total or 0) == 0 and any(row["status"] == "QUEUED" for row in rows):
            kit.note("info", "两阶段 LP 在时间宽裕时会主动推迟充电，此时总功率为 0 属正常调度结果；"
                             "车辆仍在位，到临近离站的时段会恢复供电。" if strategy in {"rolling_lp", "auto"} else
                             "当前总功率为 0：在站车辆都在等待供电，请结合上方策略说明与容量设置理解。")

    live()
    kit.footer()
