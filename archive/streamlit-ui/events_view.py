"""P6 异常与事件流：让被拒绝的计划、降级的时刻、断云的区间都能被追到。

类型标签固定为：计划被裁剪 / 计划被拒绝 / 回执超时 / 进入 FALLBACK / 恢复 RESYNC / 超限。
其中“回执超时”在云端只体现为一次 FALLBACK 模式事件，没有独立记录，所以时间线里不单独出现。
"""
from __future__ import annotations

import html
import json

import streamlit as st

from ui import events_model, kit
from ui.feed import chart_series, events, is_active, metrics, mode_bands, read_live

TITLE = "异常与事件"
MAX_ITEMS = 200
FOCUS_SECONDS = 300


def timeline_data(items, selected):
    rows = [{"id": item["id"], "time": kit.clock(item["t"], seconds=True),
             "tag": html.escape(item["tag"]), "tone": item["tone"], "who": html.escape(item["who"]),
             "text": html.escape(item["text"]), "result": html.escape(str(item["result"])) if item["result"] else ""}
            for item in items[:MAX_ITEMS]]
    return {"items": rows, "selected": selected}


def related(item):
    raw = item["raw"]
    fields = [("时间（仿真）", kit.clock(item["t"], seconds=True)), ("类型", item["tag"])]
    if "command_id" in raw:
        fields += [("command_id", raw["command_id"]), ("snapshot_seq", str(raw.get("snapshot_seq")))]
    if "event_seq" in raw:
        fields += [("event_seq", str(raw.get("event_seq"))), ("mode", str(raw.get("mode")))]
    if "start" in raw:
        fields += [("区间（仿真）", f"{kit.clock(raw['start'])} ~ {kit.clock(raw['end'])}")]
    return fields


def focus_window(item):
    raw = item["raw"]
    if "start" in raw:
        return raw["start"], raw["end"]
    return item["t"] - FOCUS_SECONDS, item["t"] + FOCUS_SECONDS


def render(ctx):
    kit.page(TITLE, "超限、降级、断云、拒单都能在这里追到——运维和答辩的核心证据。")
    refresh, _ = st.columns([1, 5])
    if refresh.button("刷新", icon=":material/refresh:", help="丢弃缓存，重新读取本次运行的事件与回执"):
        st.session_state.live = None
        for key in [key for key in st.session_state.get("feed_cache", {}) if key[0] in {"events", "metrics"}]:
            st.session_state.feed_cache.pop(key)
    # 分析态不自动刷新：进页面读一次，其余靠「刷新」按钮。
    data = read_live(ctx.api, None, now=kit.wall_now())
    state = data.state
    if data.api_down:
        kit.note("bad", "云端 API 不可达，暂时读不到事件。")
    if state is None or not state.get("run_id"):
        kit.note("info", "还没有运行。开始运行后，这里会按仿真时间倒序记录事件。")
        return
    run_id, active = state["run_id"], is_active(state)
    logs = events(ctx.api, run_id, active)
    formal = ((metrics(ctx.api, run_id, active) or {}).get("formal_metrics") or {})
    items = events_model.classify(logs, data.series)
    counts = events_model.counters(items, formal)
    kit.tiles([
        ("超限时长", kit.num(counts["limit_exceedance_hours"], 3), "h", "实际功率超过站点容量的累计仿真时长"),
        ("降级次数", str(counts["降级次数"]), "次", "进入 FALLBACK（边缘本地 EDF 接管）的次数"),
        ("拒单数", str(counts["拒单数"]), "次", "网关拒绝的云端计划数"),
        ("超交付量", kit.kwh(counts["overdelivered_kwh"]), "kWh", "超过本次目标电量的部分"),
    ])
    if not items:
        kit.note("info", "等待首批数据：还没有事件或回执。")
        return
    if events_model.is_quiet(items):
        kit.note("ok", "本次运行未发生超限、降级或拒单。")

    focus = st.session_state.pop("events_focus", None)
    available = [key for key in events_model.TYPES if any(item["type"] == key for item in items)]
    if focus in events_model.TYPES:
        # 从总览大屏的模式徽标跳转过来：只看该模式，并选中最近一条。
        st.session_state.events_types = [focus]
        latest = next((item for item in items if item["type"] == focus), None)
        if latest:
            st.session_state.events_timeline = {"selected": latest["id"]}
    types = st.pills("事件类型", available, format_func=lambda key: events_model.TYPES[key][0],
                     selection_mode="multi", default=[key for key in events_model.DEFAULT_TYPES if key in available],
                     key="events_types")
    shown = events_model.filter_items(items, types)
    selected = (st.session_state.get("events_timeline") or {}).get("selected")
    left, right = st.columns([3, 2])
    with left:
        st.markdown(kit.panel_title("时间线", f"按仿真时间倒序 · 最多显示 {MAX_ITEMS} 条 · 点击一条查看详情"),
                    unsafe_allow_html=True)
        empty = "本次运行未发生超限、降级或拒单。" if events_model.is_quiet(items) else "该筛选下没有事件。"
        kit.component("timeline", "timeline.js")(key="events_timeline", default={"selected": None},
                                                  on_selected_change=lambda: None,
                                                  data=timeline_data(shown, selected))
        if len(shown) > MAX_ITEMS:
            st.caption(f"共 {len(shown)} 条，仅显示最近 {MAX_ITEMS} 条；可按类型筛选。")
    with right:
        st.markdown(kit.panel_title("详情"), unsafe_allow_html=True)
        item = next((item for item in items if item["id"] == selected), None)
        if item is None:
            kit.note("info", "在左侧点一条事件，这里会显示说明、关联编号和原始消息体。")
        else:
            fields = "".join(f"<dt>{html.escape(name)}</dt><dd>{html.escape(value)}</dd>" for name, value in related(item))
            st.markdown(f'<dl class="ev-facts">{fields}</dl>', unsafe_allow_html=True)
            if item["result"]:
                kit.note("bad" if item["tone"] == "bad" else "warn" if item["tone"] == "warn" else "info",
                         f"返回原因：{item['result']}")
            raw = json.dumps(item["raw"], ensure_ascii=False, indent=1)
            st.code(raw if len(raw) <= 1500 else raw[:1500] + "\n…（已截断）", language="json")
            points, _ = chart_series(data.series)
            if points["t"]:
                start, end = focus_window(item)
                kit.component("powerchart", "chart.js", "powerchart.js")(key="event_chart", data={
                    "title": "事件在功率曲线上的位置", "series": {
                        **points, "bands": mode_bands(logs, points["t"][-1]), "marks": [],
                        "focus": [start, end], "empty": ""}})
    with st.expander("原始记录表（事件 / 执行回执 / 调度计划）"):
        tabs = st.tabs(["事件", "执行回执", "调度计划"])
        for tab, field in zip(tabs, ("events", "acks", "commands")):
            with tab:
                rows = (logs or {}).get(field, [])
                st.dataframe(rows[::-1], hide_index=True, width="stretch")
    kit.footer()
