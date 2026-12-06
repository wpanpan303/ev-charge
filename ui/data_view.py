"""P8 数据与导出：可复现性与交付——数据来源卡、运行包导出卡、批量结果、数据记录浏览。

分析态页面：进页面读一次，不自动刷新；点「重读」才重新取数。
"""
from __future__ import annotations

import html

import requests
import streamlit as st

from ui import kit
from ui.database_view import render_database
from ui.experiments_view import METRIC_COLUMNS, capacity_groups, metrics_table
from ui.kit import DATA_MODES, STATUS_LABELS

TITLE = "数据与导出"
RECENT_RUNS = 12
ACQUISITION = {"official_API": "官方 API 分页下载", "local_file": "本地文件导入"}
KINDS = {"official_historical_sessions": "Caltech ACN-Data 官方历史会话"}


def size_text(count):
    """字节数 → 人读大小；拿不到 Content-Length 时返回 None。"""
    if not isinstance(count, (int, float)) or count <= 0:
        return None
    if count >= 1024 * 1024:
        return f"{count / 1024 / 1024:.2f} MB"
    return f"{count / 1024:.1f} KB"


def export_size(api, run_id):
    """只读响应头拿运行包大小，不把整个 ZIP 读进页面。"""
    if not run_id:
        return None
    try:
        with requests.get(f"{api.base}/runs/{run_id}/export", stream=True, timeout=10) as response:
            response.raise_for_status()
            return int(response.headers.get("Content-Length") or 0) or None
    except (requests.RequestException, ValueError):
        return None


def source_card(health):
    """数据来源卡：模式、来源、源会话数、页数、SHA256、获取方式、下载时间。"""
    mode = health.get("data_mode")
    source = health.get("data_source") or {}
    rows = []
    if mode == "fixture":
        rows.append(("数据模式", "人工三车验收（fixture）", "样例内置在代码仓库中，没有外部数据源，也不需要哈希校验。"))
    elif mode == "real" and source:
        window = source.get("query_window_utc") or {}
        digest = source.get("source_sha256") or kit.MISSING
        rows += [
            ("数据模式", "真实历史回放（real）", ""),
            ("来源", KINDS.get(source.get("kind"), source.get("kind") or kit.MISSING), source.get("source_url") or ""),
            ("源会话数", str(source.get("source_record_count", kit.MISSING)), "条真实历史充电会话"),
            ("下载页数", str(source.get("page_count", kit.MISSING)),
             "已翻完所有页" if source.get("pagination_complete") else "分页未完成"),
            ("SHA256（前 12 位）", digest[:12], digest),
            ("获取方式", ACQUISITION.get(source.get("acquisition"), source.get("acquisition") or kit.MISSING),
             source.get("source_file") or ""),
            ("查询窗口（仿真）", f"{kit.clock(window.get('start_utc'))} ~ {kit.clock(window.get('end_utc'))}"
             if window else kit.MISSING, "UTC"),
        ]
        downloaded = source.get("downloaded_at_utc")
        if downloaded:
            rows.append(("下载时间（实时）", downloaded[:19].replace("T", " "), "UTC"))
        pass
    if mode == "synthetic" and source:
        digest = source.get("events_sha256") or kit.MISSING
        rows += [
            ("数据模式", "模拟场景（synthetic）", "按固定随机种子生成，同一份配置可完全复现"),
            ("场景", source.get("profile_label") or source.get("profile") or kit.MISSING,
             source.get("profile") or ""),
            ("随机种子", str(source.get("seed", kit.MISSING)), "同种子同天数 → 事件哈希相同"),
            ("天数", str(source.get("days", kit.MISSING)), "天"),
            ("模拟会话数", str(source.get("session_count", kit.MISSING)), "每个会话含接入/申报/拔枪三个事件"),
            ("事件哈希（前 12 位）", digest[:12], digest),
            ("时区", source.get("timezone") or "Asia/Shanghai", "页面仿真时间已按该时区显示"),
        ]
    return rows


def render_source(health):
    st.markdown(kit.panel_title("数据来源", "来自云端 /health · 决定这批结果能不能被别人复现"), unsafe_allow_html=True)
    rows = source_card(health)
    if not rows:
        kit.note("warn", "云端尚未上报数据来源。请确认数据下载步骤已完成并重启云端；此前的结果不能作为真实数据演示。")
        return
    cells = "".join(
        f'<div class="{"full" if len(hint) > 40 else ""}"><small>{html.escape(label)}</small>'
        f'<b>{html.escape(value)}</b>{f"<small>{html.escape(hint)}</small>" if hint else ""}</div>'
        for label, value, hint in rows)
    st.markdown(f'<div class="ev-source">{cells}</div>', unsafe_allow_html=True)


def export_card(api, runs, current, sizes):
    """导出卡：选一次运行 → 显示运行包大小 → 一键下载 ZIP（配置 + 哈希 + 日志 + 指标）。"""
    st.markdown(kit.panel_title("运行包导出", "ZIP 内含 manifest.json、配置、来源哈希、事件日志与指标"), unsafe_allow_html=True)
    options = {row["run_id"]: row for row in runs}
    run_id = current if current in options else next(iter(options), None)
    if run_id is None:
        kit.note("info", "还没有可导出的运行。开始并结束一次运行后，这里会出现第一份运行包。")
        return
    picked = st.selectbox("选择运行", list(options), index=list(options).index(run_id), format_func=lambda rid: (
        f"{kit.short(rid)} · {options[rid]['data_mode']} · {options[rid]['created_at'][:19]}"),
        key="export_run")
    row = options[picked]
    size = sizes.get(picked)
    st.caption(f"运行包大小：{size or '正在读取…'} · 创建于 {row['created_at'][:19].replace('T', ' ')}（实时） · "
               f"{DATA_MODES.get(row['data_mode'], row['data_mode'])}")
    st.link_button("下载运行包", f"{api.base}/runs/{picked}/export", icon=":material/download:",
                   help="浏览器下载 ZIP：配置 + 数据来源哈希 + 事件/回执/计划日志 + 指标")
    return picked


def batch_card(api):
    st.markdown(kit.panel_title("批量结果", "策略 × 容量档的最新一批对照运行"), unsafe_allow_html=True)
    try:
        batch = api.get("/batch/latest")
    except requests.RequestException:
        batch = None
    groups = capacity_groups((batch or {}).get("runs")) if batch else []
    if not groups:
        kit.note("info", "尚未生成批量结果。运行 `python -m src.experiments.run --mode batch` 后此处自动出现。")
        return
    st.caption(f"批次 {batch.get('batch_id')} · 数据模式 "
               f"{DATA_MODES.get(batch.get('data_mode'), batch.get('data_mode')) or kit.MISSING} · "
               f"参考峰值 {kit.kw(batch.get('reference_peak_kw'))} kW · 对比图见「实验与对比」")
    st.dataframe(metrics_table(groups), hide_index=True, width="stretch", column_config=METRIC_COLUMNS, height=250)


def render(ctx):
    kit.page(TITLE, "可复现性与交付：这批数据从哪来、能不能校验、怎么打包带走。")
    if st.button("重读", icon=":material/refresh:", help="丢弃缓存，重新读取来源、运行清单与运行包大小"):
        st.session_state.export_sizes = {}
        st.session_state.database_page = None
    try:
        health, state = ctx.api.get("/health"), ctx.api.get("/state")
        runs = ctx.api.get("/database/tables/runs", limit=RECENT_RUNS)["rows"]
    except requests.RequestException:
        kit.note("bad", "云端 API 不可达，暂时读不到数据来源与运行清单。请确认云端已启动后点「重读」。")
        return
    current = state.get("run_id")
    left, right = st.columns([3, 2])
    with left:
        render_source(health)
        st.caption(f"当前运行 {kit.short(current) or kit.MISSING} · {STATUS_LABELS.get(state.get('status'), '未运行')} · "
                   f"边缘 {'在线' if state.get('edge_online') else '离线'}")
    with right:
        sizes = st.session_state.setdefault("export_sizes", {})
        selected = export_card(ctx.api, runs, current, sizes)
        # 只量当前展示的那一份：生成 ZIP 要读全库，逐个量一遍会拖慢首屏。
        if selected and selected not in sizes:
            with st.spinner("正在读取运行包大小…"):
                sizes[selected] = size_text(export_size(ctx.api, selected))
            st.rerun()
    batch_card(ctx.api)
    st.markdown("---")
    render_database(ctx.api.get, current, heading=False)
    kit.footer()
