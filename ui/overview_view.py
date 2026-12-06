"""P1 总览大屏：状态条 + 负荷表盘 + 双轴功率曲线 + 四个摘要数字。

投屏和答辩第一屏，10 秒内讲完“系统在正常跑、策略是什么、负荷多少、链路通不通”。
"""
from __future__ import annotations

import streamlit as st

from ui import controls, events_model, kit, nav
from ui.kit import DATA_MODES, MODES, STRATEGIES, MISSING
from ui.feed import (chart_series, events, is_active, metrics, mode_bands, read_live, vehicle_history)

TITLE = "总览大屏"


def status_fields(live, strategy, solver):
    """状态条的字段：三个灯分别对应 MQTT、云端 API、边缘；策略与求解器取自 /health。"""
    state = live.state or {}
    report, snapshot = state.get("execution") or {}, state.get("snapshot") or {}
    moment = report.get("sim_time_utc") or snapshot.get("sim_time_utc")
    vehicles = report.get("vehicles", snapshot.get("vehicles", []))
    return {
        "mqtt": live.health.get("broker") is True and not live.api_down,
        "cloud": not live.api_down and state.get("mode") != "FALLBACK",
        "edge": bool(state) and state.get("edge_online") is True,
        "mode": state.get("mode"),
        "fields": {
            "source": DATA_MODES.get(state.get("data_mode"), "数据模式待确认"),
            "strategy": strategy, "solver": solver,
            "vehicles": str(len(vehicles)) if moment else MISSING,
            "sim": kit.clock(moment, seconds=True),
            "wall": kit.wall_now(),
        },
    }


def banners(live):
    state = live.state or {}
    if live.api_down:
        moment = (state.get("execution") or state.get("snapshot") or {}).get("sim_time_utc")
        kit.note("bad", f"云端 API 不可达，正在读取最后一次快照：仿真时间 {kit.clock(moment, seconds=True)}（仿真），"
                        f"页面最后成功刷新 {live.fetched_at}（实时）。")
    elif state.get("edge_online") is False:
        kit.note("warn", "边缘心跳丢失，当前数据可能过期。" + (
            f" 快照仿真时间 {kit.clock((state.get('execution') or {}).get('sim_time_utc'), seconds=True)}（仿真）。"
            if (state.get("execution") or {}).get("sim_time_utc") else ""))


def data_mode_note(state):
    mode = state.get("data_mode")
    if mode == "real":
        kit.note("info", "真实历史会话回放（ACN-Data）· 车辆与交付电量来自本次设备执行，不是实时实桩连接。")
    elif mode == "fixture":
        kit.note("info", "人工三车验收样例 · 用于核对控制链路和电量，不能作为真实站点的实验结论。")
    elif state.get("run_id"):
        kit.note("warn", "云端尚未确认数据模式，请勿将当前状态作为真实数据演示。")


def load_panel(live, logs, history, state):
    """表盘与双轴曲线联动：悬浮曲线某点，表盘显示该时刻值；断云时段用背景色块标出。"""
    report, snapshot = state.get("execution") or {}, state.get("snapshot") or {}
    points, count_label = chart_series(live.series, history)
    marks = [{"t": kit.epoch(event["sim_time_utc"]), "label": "容量调整"}
             for event in (logs or {}).get("events", []) if event.get("event_type") == "capacity"]
    moment = report.get("sim_time_utc")
    charging = (history or {}).get("counts", {}).get(moment)
    power, capacity = report.get("site_power_kw"), report.get("capacity_kw", snapshot.get("capacity_kw"))
    if not live.series:
        empty = "等待首批执行报告" if state.get("run_id") else "等待开始运行"
    else:
        empty = ""
    kit.component("loadpanel", "chart.js", "loadpanel.js")(key="load_panel", data={
        "live": {"power": power if report else None, "capacity": capacity},
        "context": " · ".join(part for part in (
            f"容量 {kit.kw(capacity)} kW",
            f"{count_label} {charging}" if charging is not None else "",
            MODES[state["mode"]][0] if state.get("mode") in MODES else "") if part),
        "series": {**points, "bands": mode_bands(logs, points["t"][-1] if points["t"] else None), "marks": marks,
                   "countUnit": count_label, "empty": empty},
    })


def summary_tiles(data, capacity):
    """四个摘要数字；指标未就绪时显示“—”，不用估算值顶替。"""
    formal = data.get("formal_metrics") or {}
    ready = formal.get("status") == "available"
    delivered = data.get("delivered_energy_kwh")
    eligible = formal.get("eligible_session_count")
    completed = round(formal["completion_percent"] * eligible / 100) if ready and eligible else None
    exact = data.get("energy_is_exact") is True and not isinstance(delivered, bool)
    kit.tiles([
        ("累计交付", kit.kwh(delivered) if exact else MISSING, "kWh",
         f"已离站 {data.get('closed_session_count', 0)} 个会话结算 + 在站车辆实际执行" if exact else "等待完整的执行与结算记录"),
        ("需求满足率", kit.pct(formal.get("satisfaction_percent")) if ready else MISSING, "%",
         "min(交付, 目标) 之和 ÷ 目标之和 · 仅已离站会话"),
        ("峰值功率", kit.kw(data.get("peak_kw")), "kW", f"本次运行最高站点功率 · 当前容量 {kit.kw(capacity)} kW"),
        ("未完成车数", str(eligible - completed) if completed is not None else MISSING, "辆",
         f"已离站 {eligible} 个有效会话中仍有缺电的" if eligible is not None else "等待会话离站结算"),
    ])


def recent_events(logs, series):
    items = events_model.classify(logs, series)
    notable = [item for item in items if item["type"] in {"limit", "fallback", "rejected", "clipped", "local"}]
    if not notable:
        kit.note("ok", "本次运行未发生超限、降级或拒单。")
        return
    rows = "".join(
        f'<div class="ev-recent"><time>{kit.clock(item["t"], seconds=True)}</time>'
        f'<span class="ev-recent-tag is-{item["tone"]}">{item["tag"]}</span>'
        f'<span>{item["text"]}</span></div>' for item in notable[:4])
    st.markdown(f'<div class="ev-panel-title">最近异常与接管<small>共 {len(notable)} 条 · 完整时间线见「异常与事件」</small></div>'
                f'<div class="ev-recents">{rows}</div>', unsafe_allow_html=True)


def render(ctx):
    kit.page(TITLE, "一屏回答：系统是否正常在跑、策略是什么、负荷多少、链路通不通。")
    strategy = STRATEGIES.get(ctx.config["strategy"], (ctx.config["strategy"],))[0]

    @st.fragment(run_every=ctx.refresh)
    def live():
        if st.session_state.get("pending") and not st.session_state.pop("control_sent_on_click", False):
            controls.poll(ctx.api)
        data = read_live(ctx.api, st.session_state.get("live"), now=kit.wall_now())
        st.session_state.live = data
        if data.api_down:
            strategy_name = strategy
        else:
            strategy_name = STRATEGIES.get(data.health.get("strategy"), (data.health.get("strategy") or strategy,))[0]
        banners(data)

        def go_events():
            nav.go("events", events_focus=st.session_state["status_bar"].go_events)

        kit.component("statusbar", "statusbar.js")(
            key="status_bar", data=status_fields(data, strategy_name, data.health.get("solver", ctx.config["solver"])),
            default={"go_events": None}, on_go_events_change=go_events)
        state = data.state
        if state is None:
            kit.note("info", "尚未取得运行状态。云端 API 启动后，这里会出现开始按钮。")
            return
        data_mode_note(state)
        controls.run_controls(ctx.api, state, api_down=data.api_down, export=True, key="overview")
        controls.show_feedback()
        run_id, active = state["run_id"], is_active(state)
        logs = events(ctx.api, run_id, active)
        history = vehicle_history(ctx.api, run_id, active)
        load_panel(data, logs, history, state)
        st.write("")
        summary_tiles(metrics(ctx.api, run_id, active) or {}, (state["execution"] or state["snapshot"] or {}).get("capacity_kw"))
        if run_id:
            recent_events(logs, data.series)
        st.caption("回放控制：开始 / 暂停 / 继续 / 结束。容量调整、断云注入与策略说明见「运行配置」。")

    live()
    kit.footer()
