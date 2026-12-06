"""P4 运行记录：把某一次运行变成可回看的报告。

运行清单直接读云端 SQLite 的 runs 表（/database/tables/runs），每条运行的详情按需读取；
已结束的运行详情不会再变，读过一次就缓存在会话里，不自动刷新。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests
import streamlit as st

from ui import kit
from ui.feed import chart_series, events, mode_bands
from ui.kit import DATA_MODES, STATUS_LABELS, STRATEGIES
from ui.overview_view import summary_tiles

TITLE = "运行记录"
PAGE_SIZE = 12


def describe_run(api, run_id):
    """一次运行的状态、起止仿真时间和指标；指标接口不认识该运行时返回 None。"""
    state = api.get("/state", run_id=run_id)
    series = api.get("/series", run_id=run_id, compact=True)
    try:
        metrics = api.get("/metrics", run_id=run_id)
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code != 404:
            raise
        metrics = None
    return {"state": state, "series": series, "metrics": metrics}


def load_details(api, rows, known):
    """并发补齐缺少的运行详情；读不到的运行先跳过，不阻塞整页。"""
    missing = [row["run_id"] for row in rows if row["run_id"] not in known]
    if not missing:
        return known

    def safe(run_id):
        try:
            return run_id, describe_run(api, run_id)
        except requests.RequestException:
            return run_id, None

    with ThreadPoolExecutor(max_workers=6, thread_name_prefix="run-details") as pool:
        for run_id, detail in pool.map(safe, missing):
            if detail is not None:
                known[run_id] = detail
    return known


def list_frame(rows, known, current, strategy):
    """运行列表；策略只有当前运行能从 /health 确认，其余如实写“未记录”。"""
    table = []
    for row in rows:
        detail = known.get(row["run_id"])
        if not detail:
            continue
        state, series = detail["state"], detail["series"]
        formal = (detail["metrics"] or {}).get("formal_metrics") or {}
        table.append({
            "运行 ID": kit.short(row["run_id"]),
            "数据模式": DATA_MODES.get(row["data_mode"], row["data_mode"]),
            "策略": strategy if row["run_id"] == current else "未记录",
            "容量 kW": (state.get("snapshot") or {}).get("capacity_kw"),
            "起始（仿真）": kit.clock(series[0]["sim_time_utc"]) if series else kit.MISSING,
            "结束（仿真）": kit.clock(series[-1]["sim_time_utc"]) if series else kit.MISSING,
            "满足率 %": formal.get("satisfaction_percent") if formal.get("status") == "available" else None,
            "状态": STATUS_LABELS.get(state.get("status"), "未运行"),
        })
    return pd.DataFrame(table)


COLUMNS = {
    "容量 kW": st.column_config.NumberColumn(format="%.1f"),
    "满足率 %": st.column_config.NumberColumn(format="%.1f"),
    "起始（仿真）": st.column_config.TextColumn(help="首个执行报告的仿真时间（UTC）"),
    "结束（仿真）": st.column_config.TextColumn(help="最后一个执行报告的仿真时间（UTC）"),
}


def render(ctx):
    kit.page(TITLE, "把某一次运行变成可回看的报告。历史运行不自动刷新，点「重读」才重新取数。")
    if st.button("重读", icon=":material/refresh:", help="丢弃缓存，重新读取运行清单和详情"):
        st.session_state.run_details = {}
        st.session_state.live = None
    try:
        table = ctx.api.get("/database/tables/runs", limit=PAGE_SIZE)
        current = ctx.api.get("/state").get("run_id")
        strategy = STRATEGIES.get(ctx.api.get("/health").get("strategy"), ("未记录",))[0]
    except requests.RequestException:
        kit.note("bad", "云端 API 不可达，暂时读不到运行清单。")
        return
    rows = table["rows"]
    if not rows:
        kit.note("info", "还没有任何运行。在「运行配置」或「总览大屏」点击「开始运行」后，这里会出现第一条记录。")
        return
    known = load_details(ctx.api, rows, st.session_state.setdefault("run_details", {}))
    frame = list_frame(rows, known, current, strategy)
    if frame.empty:
        kit.note("warn", "运行清单暂时读不到详情（云端正在落库）。稍后点「重读」。")
        return
    shown = [row["run_id"] for row in rows if row["run_id"] in known]
    default = shown.index(current) if current in shown else 0
    st.session_state.setdefault("run_list", {"selection": {"rows": [default], "columns": []}})
    picked = st.dataframe(frame, hide_index=True, width="stretch", column_config=COLUMNS,
                          on_select="rerun", selection_mode="single-row", key="run_list")
    selected = (picked.selection if hasattr(picked, "selection") else {}).get("rows") or []
    run_id = shown[selected[0]] if selected and selected[0] < len(shown) else shown[default]

    detail = known.get(run_id) or {}
    state, series, data = detail.get("state", {}), detail.get("series", []), detail.get("metrics") or {}
    st.markdown(kit.panel_title(f"运行详情 · {kit.short(run_id)}",
                                f"创建于 {next(row['created_at'][:19] for row in rows if row['run_id'] == run_id)}（实时）"
                                f" · {DATA_MODES.get(state.get('data_mode'), '')} · {STATUS_LABELS.get(state.get('status'), '未运行')}"),
                unsafe_allow_html=True)
    if not series:
        kit.note("info", "该运行还没有执行报告：等待首批数据。")
        return
    summary_tiles(data, (state.get("snapshot") or {}).get("capacity_kw"))
    points, _ = chart_series(series)
    logs = events(ctx.api, run_id, False)
    kit.component("powerchart", "chart.js", "powerchart.js")(key="run_chart", data={
        "title": "该次运行的站级功率", "series": {**points, "bands": mode_bands(logs, points["t"][-1]), "marks": [], "empty": ""}})
    if run_id:
        st.link_button("导出该次运行的运行包", f"{ctx.api.base}/runs/{run_id}/export", icon=":material/download:")
    kit.footer()
