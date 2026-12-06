"""P5 实验与对比：三策略 × 三档容量的分组柱状图，以及 28 天逐日趋势。

数据只读：柱状图读 /batch/latest（本机同数据模式的最新一批），28 天读静态 JSON
ui/assets/b_28d_summary.json（B 的 84 次离线对照运行导出），不依赖在线批处理。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import requests
import streamlit as st

from ui import kit

TITLE = "实验与对比"
SUMMARY = Path(__file__).resolve().parent / "assets" / "b_28d_summary.json"
ORDER = ("equal_share", "edf", "rolling_lp")
LABELS = {"equal_share": "均分", "edf": "EDF", "rolling_lp": "两阶段 LP"}
FORMAL = ("equal_share", "edf", "rolling_lp")
# 容量充足时三者的满足率差异小于这个值（pp）就记为“差异消失”。
NEGLIGIBLE_PP = 0.05


def load_summary(path: str | Path = SUMMARY):
    """读 28 天汇总；文件缺失或损坏时返回 None，由页面给出明确的空态。"""
    file = Path(path)
    if not file.exists():
        return None
    try:
        return json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def capacity_groups(runs):
    """按容量倍数分组：[(倍数, 容量 kW, {策略: metrics})]，只保留正式三策略的正式运行。"""
    groups = {}
    for run in runs or []:
        strategy = run.get("strategy")
        if run.get("capacity_ratio") is None or run.get("scenario") or strategy not in FORMAL:
            continue
        metrics = run.get("metrics") or {}
        satisfaction = metrics.get("satisfaction_percent")
        if satisfaction is None and metrics.get("service_ratio") is not None:
            satisfaction = metrics["service_ratio"] * 100
        if satisfaction is None:
            continue
        ratio = round(float(run["capacity_ratio"]), 3)
        groups.setdefault(ratio, {"capacity_kw": run.get("capacity_kw"), "runs": {}})
        groups[ratio]["runs"][strategy] = dict(metrics, satisfaction_percent=satisfaction, run_id=run.get("run_id"))
    return sorted((ratio, group["capacity_kw"], group["runs"]) for ratio, group in groups.items())


def satisfaction(row):
    return {key: row[key]["satisfaction_percent"] for key in ORDER if key in row}


def conclusion(groups):
    """结论句由数据生成：差异 ≤0.05 pp 记为“差异消失”，否则写明谁领先多少。"""
    parts = []
    for ratio, capacity, row in groups:
        values = satisfaction(row)
        if len(values) < 2:
            continue
        best, worst = max(values, key=values.get), min(values, key=values.get)
        spread = values[best] - values[worst]
        scope = f"{ratio:g} 倍档（{capacity:g} kW）"
        if spread <= NEGLIGIBLE_PP:
            parts.append(f"{scope}三策略差异消失（{spread:.2f} pp 以内）")
        else:
            gaps = "、".join(f"领先{LABELS[other]} {values[best] - values[other]:.2f} pp" for other in values if other != best)
            parts.append(f"{scope}{LABELS[best]}最高，{gaps}")
    return "；".join(parts) + "。" if parts else ""


def style(figure, height):
    figure.update_layout(
        height=height, paper_bgcolor=kit.BG1, plot_bgcolor=kit.BG1, showlegend=True,
        legend={"orientation": "h", "y": 1.13, "x": 0, "font": {"color": kit.INK2, "size": 12}},
        # 三位数刻度需要足够的左边距，横轴日期旋转后需要下边距，否则 1440 宽会裁字。
        margin={"l": 52, "r": 18, "t": 38, "b": 46}, hovermode="x unified",
        font={"family": kit.SANS, "color": kit.INK2, "size": 12},
        xaxis={"gridcolor": kit.LINE2, "zeroline": False, "linecolor": kit.LINE},
        yaxis={"gridcolor": kit.LINE2, "zeroline": False, "title": {"font": {"color": kit.INK3, "size": 12}}},
    )
    return figure


def bar_figure(groups):
    figure = go.Figure()
    names = [f"{ratio:g} 倍<br>{capacity:g} kW" for ratio, capacity, _ in groups]
    lowest = min((run["satisfaction_percent"] for _, _, row in groups for run in row.values()), default=80)
    for key in ORDER:
        present = [row.get(key) for _, _, row in groups]
        if not any(present):
            continue
        figure.add_trace(go.Bar(
            x=names, y=[run["satisfaction_percent"] if run else None for run in present], name=LABELS[key],
            marker={"color": kit.STRATEGY_COLORS[key], "line": {"width": 0}},
            text=[f"{run['satisfaction_percent']:.1f}" if run else "" for run in present],
            textposition="outside", textfont={"color": kit.INK, "size": 13},
            hovertemplate="%{x}<br>" + LABELS[key] + "<br>满足率 %{y:.2f}%<extra></extra>"))
    # 轴单位写在面板标题里，不画竖排轴标题（窄栏里会被裁掉）。
    figure.update_layout(barmode="group", bargroupgap=.08, bargap=.28, yaxis={"range": [min(80, lowest - 8), 104]})
    return style(figure, 430)


# 数字格式按全站规则：比率 1 位小数、电量 3 位小数、功率 1 位小数。
METRIC_COLUMNS = {
    "容量 kW": st.column_config.NumberColumn(format="%.1f"),
    "满足率 %": st.column_config.NumberColumn(format="%.1f"),
    "完成率 %": st.column_config.NumberColumn(format="%.1f"),
    "总缺电 kWh": st.column_config.NumberColumn(format="%.3f"),
    "峰值 kW": st.column_config.NumberColumn(format="%.1f"),
    "削峰 %": st.column_config.NumberColumn(format="%.1f"),
}


def daily_figure(payload):
    days = payload.get("days") or []
    figure = go.Figure()
    for key in ORDER:
        values = [row.get(key) for row in days]
        if all(value is None for value in values):
            continue
        figure.add_trace(go.Scatter(
            x=[row["date"][5:] for row in days], y=values, name=LABELS[key], mode="lines+markers",
            line={"color": kit.STRATEGY_COLORS[key], "width": 2.4}, marker={"size": 7},
            hovertemplate=f"{LABELS[key]}<br>%{{x}}<br>满足率 %{{y:.2f}}%<extra></extra>"))
    figure.update_layout(yaxis={"range": [50, 100]}, xaxis={"type": "category", "tickangle": -45})
    return style(figure, 420)


def daily_table(payload):
    means, totals, wins = payload.get("means") or {}, payload.get("totals") or {}, payload.get("wins") or {}
    return pd.DataFrame([{"策略": LABELS[key], "满足率均值 %": means.get(key), "总缺电量 kWh": totals.get(key),
                          "当日最优天数": wins.get(key)} for key in ORDER])


def day_detail(payload, label):
    """某一天的三策略明细：返回 (表, 一句话)；找不到对应日期返回 (None, None)。"""
    row = next((item for item in payload.get("days") or [] if item["date"][5:] == label), None)
    if row is None:
        return None, None
    values = {key: row.get(key) for key in ORDER}
    best = max(values, key=values.get)
    unmet = row.get("unmet") or {}
    table = pd.DataFrame([{"策略": LABELS[key], "满足率 %": values[key], "缺电量 kWh": unmet.get(key),
                           "与最优差 pp": values[key] - values[best]} for key in ORDER])
    lp = values["rolling_lp"]
    text = (f"{row['date']}：{LABELS[best]}最高（{values[best]:.2f}%）；两阶段 LP 比 EDF {lp - values['edf']:+.2f} pp、"
            f"比均分 {lp - values['equal_share']:+.2f} pp。")
    return table, text


def metrics_table(groups):
    rows = []
    for ratio, capacity, row in groups:
        for key in ORDER:
            run = row.get(key)
            if run:
                rows.append({"容量档": f"{ratio:g} 倍", "容量 kW": capacity, "策略": LABELS[key],
                             "满足率 %": run.get("satisfaction_percent"), "完成率 %": run.get("completion_percent"),
                             "总缺电 kWh": run.get("total_unmet_kwh"), "峰值 kW": run.get("peak_power_kw"),
                             "削峰 %": run.get("peak_reduction_percent")})
    return pd.DataFrame(rows)


def render(ctx):
    kit.page(TITLE, "证明“LP 在紧容量时更优”：同一事件流、同一设备模型、同一网关下的策略对照。")
    left, right = st.columns([3, 2])

    with left:
        st.markdown(kit.panel_title("策略 × 容量档 · 电量满足率", "读自本机最新一批批量结果 · 纵轴 满足率 %"), unsafe_allow_html=True)
        try:
            batch = ctx.api.get("/batch/latest")
        except requests.RequestException:
            batch = None
        groups = capacity_groups((batch or {}).get("runs")) if batch else []
        if not groups:
            kit.note("info", "尚未生成批量结果。运行 `python -m src.experiments.run --mode batch` 后此处自动出现；"
                             "三档容量为参考峰值的 0.6 / 0.8 / 1.0 倍。")
        else:
            st.caption(f"数据模式：{kit.DATA_MODES.get(batch.get('data_mode'), batch.get('data_mode'))} · "
                       f"批次 {kit.short(batch.get('batch_id') or batch.get('id') or '', 19)} · 满足率 = min(交付, 目标) 之和 ÷ 目标之和")
            if batch.get("data_mode") == "synthetic":
                st.caption("当前批量结果按事件哈希匹配当前模拟场景：种子或天数一变，旧批量结果会自动隐藏。")
            choice = st.segmented_control("容量档", ["全部"] + [f"{ratio:g} 倍" for ratio, _, _ in groups],
                                          default="全部", label_visibility="collapsed")
            shown = groups if choice in {None, "全部"} else [group for group in groups if f"{group[0]:g} 倍" == choice]
            st.plotly_chart(bar_figure(shown), width="stretch", theme=None, key="strategy_bars")
            st.markdown(f'<div class="ev-conclusion">{conclusion(groups)}</div>', unsafe_allow_html=True)
            reference = next(((run.get("metrics") or {}) for run in batch.get("runs", []) if run.get("strategy") == "asap"), {})
            if reference.get("peak_power_kw") is not None:
                st.caption(f"参考：ASAP（到达即按上限充电、不限容量）峰值 {reference['peak_power_kw']:g} kW，"
                           f"满足率 {reference.get('satisfaction_percent', float('nan')):.2f}%；限额策略的削峰比例相对它计算。")
            st.dataframe(metrics_table(groups), hide_index=True, width="stretch", column_config=METRIC_COLUMNS)

    with right:
        st.markdown(kit.panel_title("28 天逐日满足率", "B 的 84 次离线对照运行 · 60 kW × 3 策略 × 28 天 · 满足率 %"),
                    unsafe_allow_html=True)
        payload = load_summary()
        if not payload:
            kit.note("info", "尚未导出 28 天结果：把 B 的 runs/b_28d 汇总导出到 ui/assets/b_28d_summary.json 即可显示。")
        else:
            picked = st.plotly_chart(daily_figure(payload), width="stretch", theme=None, key="b28_chart",
                                     on_select="rerun", selection_mode=("points", "box", "lasso"))
            st.dataframe(daily_table(payload), hide_index=True, width="stretch")
            st.caption(f"数据范围：{payload.get('window', '—')} · {payload.get('run_count', 84)} 次对照运行 · "
                       "每天一个窗口、三策略各跑一次 · 点击或框选折线上的点查看当日明细")
            points = (picked.selection if hasattr(picked, "selection") else {}).get("points") or []
            if points:
                table, text = day_detail(payload, points[0].get("x"))
                if table is not None:
                    st.markdown(kit.panel_title("当日明细"), unsafe_allow_html=True)
                    st.dataframe(table, hide_index=True, width="stretch")
                    st.caption(text)

    kit.footer()
