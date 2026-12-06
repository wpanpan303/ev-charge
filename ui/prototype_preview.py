"""B 的前端原型（只读 API，不改 C 的 ui/app.py）。

目的：演示"成熟系统"应有的信息密度与可视化层次，供团队取舍后并入正式看板。

运行（端口 8502，避开正式看板的 8501）：

    .\\.venv\\Scripts\\python.exe -m streamlit run ui/prototype_preview.py ^
        --server.address 127.0.0.1 --server.port 8502

设计约束（依据实施方案）：
- 第14章：本页只请求 API，不创建引擎、不写数据库、不在刷新时启动后台线程；
- 第15章：断云/降级时段必须在图上可见；
- 第24章：容量服务曲线、典型日、缺电分布、断云日志四类结果都要能呈现。
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

API = "http://127.0.0.1:8000"
MODE_COLOR = {"CLOUD": "#2f855a", "FALLBACK": "#c05621", "RESYNC": "#2b6cb0"}
STRATEGY_LABEL = {"equal_share": "均分", "edf": "EDF", "rolling_lp": "两阶段 LP"}
PALETTE = {"均分": "#2b6cb0", "EDF": "#dd6b20", "两阶段 LP": "#2f855a"}


def get(path: str, timeout: float = 15.0, **params) -> object:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    url = f"{API}{path}" + (f"?{query}" if query else "")
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def parse(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def safe(path: str, default, **params):
    try:
        return get(path, **params)
    except Exception:  # noqa: BLE001 - 原型页面：取不到就降级展示
        return default


@st.cache_data(ttl=3, show_spinner=False)
def load_series(run_id: str) -> list[dict]:
    """取执行报告并按 sim_time 去重：同一时刻只保留最后一条（计划受理后）。

    同一个决策点会产生两条报告（边界清零 0 + 计划受理后 P），
    全部画上会让曲线在 0 和 P 之间反复跳，成为"梳子"。
    """
    reports = safe("/series", [], run_id=run_id) or []
    latest: dict = {}
    for report in sorted(reports, key=lambda row: row.get("execution_seq") or 0):
        moment = parse(report.get("sim_time_utc"))
        if moment is not None:
            latest[moment] = report
    return [latest[moment] for moment in sorted(latest)]


def main() -> None:
    st.set_page_config(page_title="园区充电调度 · 原型", page_icon="⚡", layout="wide")

    health = safe("/health", {}) or {}
    state = safe("/state", {}) or {}
    run_id = state.get("run_id")
    metrics = safe("/metrics", {}, run_id=run_id) if run_id else {}
    batch = safe("/batch/latest", {}) or {}
    logs = safe("/events", {}, run_id=run_id, limit=400) if run_id else {}
    series = load_series(run_id) if run_id else []

    formal = (metrics or {}).get("formal_metrics") or {}
    snapshot = state.get("snapshot") or {}
    execution = state.get("execution") or {}
    mode = state.get("mode") or "—"
    stale = bool(state.get("stale"))
    sim_now = parse(snapshot.get("sim_time_utc"))

    # ───────────────────────────── 顶部状态条 ─────────────────────────────
    left, mid, right = st.columns([1.15, 1.15, 1.15])
    lights = [("MQTT", health.get("broker")), ("云端 API", health.get("database")),
              ("边缘", health.get("edge"))]
    light_html = " ".join(
        f"<span style='display:inline-flex;align-items:center;gap:5px;margin-right:14px'>"
        f"<span style='width:9px;height:9px;border-radius:50%;background:"
        f"{'#2f855a' if ok else '#c53030'}'></span>"
        f"<span style='font-size:13px;color:#2d3748'>{name}</span></span>"
        for name, ok in lights)
    with left:
        st.markdown(light_html, unsafe_allow_html=True)
    with mid:
        st.markdown(
            f"<div style='display:flex;align-items:center;gap:8px'>"
            f"<span style='background:{MODE_COLOR.get(mode, '#4a5568')};color:#fff;"
            f"padding:2px 10px;border-radius:11px;font-size:12px;font-weight:600'>{mode}</span>"
            f"<span style='font-size:12px;color:#4a5568'>策略 {health.get('strategy', '—')}"
            f" · 求解器 {health.get('solver', '—')}</span></div>", unsafe_allow_html=True)
    with right:
        clock = sim_now.strftime("%m-%d %H:%M") if sim_now else "—"
        warn = ("<span style='color:#c05621;font-size:12px'>⚠ 数据陈旧</span>" if stale else "")
        st.markdown(
            f"<div style='text-align:right;font-size:12px;color:#4a5568'>"
            f"仿真 {clock} · 在站 {len(snapshot.get('vehicles') or [])} 辆 "
            f"{warn}</div>", unsafe_allow_html=True)

    st.divider()

    st.markdown("### 园区充电调度")
    st.caption(
        f"真实历史会话回放 · {health.get('data_source', {}).get('source_record_count', '—')} 个会话"
        f" · run {run_id or '未开始'}")

    if not run_id:
        st.info("还没有运行。到正式看板点「开始运行」。")
        render_experiment_tab(batch)
        return

    cards = st.columns(5)
    cards[0].metric("实际总功率", f"{execution.get('site_power_kw', 0):.0f} kW")
    cards[1].metric("站点容量", f"{snapshot.get('capacity_kw', 0):.0f} kW")
    cards[2].metric("在站车辆", f"{len(snapshot.get('vehicles') or [])}")
    cards[3].metric("累计交付", f"{formal.get('total_delivered_kwh', 0):.0f} kWh")
    cards[4].metric("峰值功率", f"{formal.get('peak_power_kw', 0):.0f} kW")

    only = st.query_params.get("only")
    if only == "vehicles":
        render_vehicles(series, snapshot)
        return
    if only == "experiment":
        render_experiment_tab(batch)
        return
    if only == "logs":
        render_logs(logs)
        return

    tabs = st.tabs(["📊 总览", "🚗 车辆与调度效果", "🧪 实验与对比", "📋 事件与回执"])
    with tabs[0]:
        render_overview(series, formal, logs, metrics)
    with tabs[1]:
        render_vehicles(series, snapshot)
    with tabs[2]:
        render_experiment_tab(batch)
    with tabs[3]:
        render_logs(logs)


def power_matrix(series: list[dict]):
    """把执行报告展开成 (时间轴, 会话ID, 功率矩阵)，供热力图使用。"""
    table: dict[datetime, dict[str, float]] = {}
    sessions: list[str] = []
    for report in series:
        moment = parse(report.get("sim_time_utc"))
        if moment is None:
            continue
        row = table.setdefault(moment, {})
        for vehicle in report.get("vehicles") or []:
            sid = vehicle.get("session_id")
            if not sid:
                continue
            if sid not in sessions:
                sessions.append(sid)
            row[sid] = float(vehicle.get("actual_power_kw") or 0.0)
    times = sorted(table)
    matrix = [[table[moment].get(sid, 0.0) for moment in times] for sid in sessions]
    return times, sessions, matrix


def outage_windows(logs: dict) -> list[datetime]:
    stamps = []
    for ack in (logs or {}).get("acks") or []:
        if str(ack.get("reason", "")).startswith("LOCAL_ACCEPTED"):
            moment = parse(ack.get("sim_time_utc"))
            if moment:
                stamps.append(moment)
    stamps.sort()
    return stamps


def render_overview(series: list[dict], formal: dict, logs: dict, metrics: dict | None = None) -> None:
    metrics = metrics or {}
    left, right = st.columns([2.15, 1], gap="large")

    with left:
        st.markdown("**站点实际功率**")
        if not series:
            st.info("等待第一批执行报告…")
            return
        times, powers, capacities, counts = [], [], [], []
        for report in series:
            moment = parse(report.get("sim_time_utc"))
            if moment is None:
                continue
            vehicles = report.get("vehicles") or []
            times.append(moment)
            powers.append(float(report.get("site_power_kw") or 0.0))
            capacities.append(float(report.get("capacity_kw") or 0.0))
            counts.append(sum(1 for v in vehicles if float(v.get("actual_power_kw") or 0) > 1e-9))

        hours = [(moment - times[0]).total_seconds() / 3600 for moment in times]
        figure = make_subplots(specs=[[{"secondary_y": True}]])
        figure.add_trace(go.Scatter(x=hours, y=capacities, name="站点容量", mode="lines",
                                    line={"color": "#c53030", "width": 1.5, "dash": "dash"}),
                         secondary_y=False)
        figure.add_trace(go.Scatter(x=hours, y=powers, name="实际总功率", mode="lines",
                                    line={"color": "#2b6cb0", "width": 2.2},
                                    fill="tozeroy", fillcolor="rgba(43,108,176,0.14)"),
                         secondary_y=False)
        figure.add_trace(go.Scatter(x=hours, y=counts, name="在充车辆", mode="lines",
                                    line={"color": "#2f855a", "width": 1.4, "dash": "dot"}),
                         secondary_y=True)

        local = outage_windows(logs)
        if local:
            figure.add_vrect(x0=(local[0] - times[0]).total_seconds() / 3600,
                             x1=(local[-1] - times[0]).total_seconds() / 3600,
                             fillcolor="#dd6b20", opacity=0.12, line_width=0,
                             annotation_text="本地接管", annotation_position="top left",
                             annotation_font_size=10)

        figure.update_layout(height=430, margin=dict(l=10, r=10, t=26, b=10),
                             legend={"orientation": "h", "y": 1.12, "x": 0},
                             hovermode="x unified", template="plotly_white",
                             xaxis_title="仿真时间（小时）")
        figure.update_yaxes(title_text="功率 kW", secondary_y=False)
        figure.update_yaxes(title_text="在充车辆", secondary_y=True, showgrid=False)
        st.plotly_chart(figure, width="stretch")

    with right:
        st.markdown("**B 指标 · 已离站会话**")
        st.metric("需求满足率", f"{formal.get('satisfaction_percent', 0):.1f}%")
        st.metric("完成率", f"{formal.get('completion_percent', 0):.1f}%")
        st.metric("总缺电量", f"{formal.get('total_unmet_kwh', 0):.2f} kWh")
        p90 = formal.get("p90_unmet_kwh")
        if p90 is not None:
            st.metric("P90 单车缺电", f"{p90:.2f} kWh",
                      help="90% 的车缺电不超过这个值，比均值更能反映最差体验")
        st.caption(f"队列 {formal.get('eligible_session_count', 0)} 个会话 · "
                   f"P50 求解 {formal.get('solver_time_p50_ms', 0):.0f} ms")
        st.markdown("**调度节奏**")
        st.markdown(
            f"<div style='font-size:12px;color:#4a5568;line-height:1.9'>"
            f"执行回执 <b>{metrics.get('execution_count', formal.get('execution_count', 0))}</b> 条<br>"
            f"超限时长 <b>{formal.get('limit_exceedance_hours', 0):.2f}</b> h<br>"
            f"降级次数 <b>{formal.get('fallback_count', 0)}</b><br>"
            f"超交付 <b>{formal.get('overdelivered_kwh', 0):.2f}</b> kWh</div>",
            unsafe_allow_html=True)


def render_vehicles(series: list[dict], snapshot: dict) -> None:
    times, sessions, matrix = power_matrix(series)
    if not times:
        st.info("暂无车辆数据")
        return

    st.markdown("**每辆车 × 时间的充电功率（深色=在充，白色=未充）**")
    hours = [(moment - times[0]).total_seconds() / 3600 for moment in times]
    # 按首次充电时刻排序，并给每行一个可读标签（车01、车02…）
    first_seen = []
    for index, sid in enumerate(sessions):
        row = matrix[index]
        start = next((hours[col] for col, value in enumerate(row) if value > 1e-9), None)
        first_seen.append((start if start is not None else 1e9, sid, row))
    first_seen.sort()
    labels = [f"车{order:02d}" for order, _ in enumerate(first_seen, start=1)]
    ordered_matrix = [item[2] for item in first_seen]
    hover = [[f"{item[1][-19:]}" for _ in hours] for item in first_seen]

    heat = go.Figure(go.Heatmap(
        z=ordered_matrix, x=hours, y=labels,
        colorscale=[[0, "#ffffff"], [0.05, "#dbeafe"], [0.5, "#60a5fa"], [1, "#1e3a8a"]],
        colorbar={"title": "kW", "thickness": 12},
        customdata=hover,
        hovertemplate="车 %{y}<br>时间 %{x:.2f}h<br>功率 %{z:.1f} kW<br>%{customdata}<extra></extra>"))
    heat.update_layout(height=max(260, 16 * len(labels) + 80), margin=dict(l=10, r=10, t=10, b=10),
                       xaxis_title="仿真时间（小时）", template="plotly_white",
                       yaxis={"autorange": "reversed", "dtick": 1, "tickfont": {"size": 11}},
                       xaxis={"range": [0, max(hours) if hours else 1]})
    st.plotly_chart(heat, width="stretch")

    st.markdown("**当前在站车辆**")
    rows = []
    for vehicle in snapshot.get("vehicles") or []:
        target = vehicle.get("target_energy_kwh") or 0
        delivered = vehicle.get("delivered_energy_kwh") or 0
        rows.append({
            "会话": (vehicle.get("session_id") or "")[-16:],
            "站点": vehicle.get("station_id"),
            "状态": vehicle.get("state"),
            "目标 kWh": round(target, 2),
            "已交付 kWh": round(delivered, 2),
            "进度": round(delivered / target * 100 if target else 0),
            "离站": (vehicle.get("requested_departure_utc") or "")[11:16],
        })
    st.dataframe(rows, width="stretch", hide_index=True,
                 column_config={"进度": st.column_config.ProgressColumn(
                     "进度", min_value=0, max_value=100, format="%d%%")})


def render_experiment_tab(batch: dict) -> None:
    st.markdown("**策略比较（批量实验 / 最近一次）**")
    rows = (batch or {}).get("rows") or []
    if not rows:
        st.info("还没有批量结果。跑一次 `python -m src.experiments.run --mode batch` 就有了。")
        return

    strategies = []
    for row in rows:
        name = STRATEGY_LABEL.get(row.get("strategy"), row.get("strategy"))
        if name not in strategies:
            strategies.append(name)
    capacities = sorted({row.get("capacity_kw") for row in rows if row.get("capacity_kw")})

    figure = go.Figure()
    for name in strategies:
        values = [next((row.get("satisfaction_percent") for row in rows
                        if STRATEGY_LABEL.get(row.get("strategy"), row.get("strategy")) == name
                        and row.get("capacity_kw") == capacity), None)
                  for capacity in capacities]
        figure.add_trace(go.Bar(name=name, x=[f"{c:g} kW" for c in capacities], y=values,
                                marker_color=PALETTE.get(name),
                                text=[f"{v:.1f}" if v is not None else "" for v in values],
                                textposition="outside"))
    figure.update_layout(barmode="group", height=360, template="plotly_white",
                         margin=dict(l=10, r=10, t=30, b=10), yaxis_title="满足率 %",
                         legend={"orientation": "h", "y": -0.18}, yaxis={"range": [85, 100]})
    st.plotly_chart(figure, width="stretch")
    st.caption("y 轴从 85% 起（截断放大差异）；容量档 = 参考峰值 × 比例")


def render_logs(logs: dict) -> None:
    left, right = st.columns(2)
    with left:
        st.markdown("**边缘事件**")
        events = (logs or {}).get("events") or []
        st.dataframe([{"时刻": (e.get("sim_time_utc") or "")[11:19], "类型": e.get("event_type"),
                       "模式": e.get("mode"), "详情": e.get("detail")} for e in events[-40:]],
                     width="stretch", hide_index=True)
    with right:
        st.markdown("**执行回执**")
        acks = (logs or {}).get("acks") or []
        st.dataframe([{"时刻": (a.get("sim_time_utc") or "")[11:19],
                       "受理": "✓" if a.get("accepted") else "✗",
                       "原因": str(a.get("reason"))[:22]} for a in acks[-40:]],
                     width="stretch", hide_index=True)


if __name__ == "__main__":
    main()
