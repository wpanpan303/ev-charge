"""B 负责的页面组件：满足率卡片 + 策略比较图（第14章"单页四个区域"）。

手册原文：

> C 完成页面骨架与控制栏；A 完成总功率与容量线、车辆状态表；
> **B 完成满足率卡片、策略比较图**；C 完成事件和回执日志。
> **图表统一注明 kW 或 kWh、仿真时间、策略、容量与数据范围。**

分工约定：本模块只提供"数据 → 卡片/图"的转换与渲染函数，**不改 C 的 `ui/app.py`**。
C 的骨架里这样调用即可：

    import streamlit as st
    from ui import components_b

    metrics = components_b.load_metrics(run_dir)          # 读 metrics.json
    components_b.render_satisfaction_cards(metrics, meta, st=st)
    components_b.render_comparison_chart(rows, st=st)      # rows 来自 comparison.json

设计约束：

- 纯逻辑（`satisfaction_cards` / `comparison_rows` / `comparison_svg` / `caption`）
  不 import streamlit，可以直接单测；
- 渲染函数把 `st` 作为参数传入并**懒加载**，所以没装 streamlit 的环境也能 import 本模块；
- 数值一律来自 `metrics.json`（由 `src.experiments.metrics` 生成），页面**只读不重算**，
  避免页面和指标口径不一致。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from src.experiments.figures import bar_chart_svg


CARD_UNITS = {
    "satisfaction_percent": "%",
    "completion_percent": "%",
    "total_unmet_kwh": "kWh",
    "peak_power_kw": "kW",
    "peak_reduction_percent": "%",
    "total_delivered_kwh": "kWh",
    "solver_time_p50_ms": "ms",
}


def load_metrics(run_dir: str | Path) -> dict[str, Any]:
    """读取一次 run 的 `metrics.json`（由 `scripts/verify_runs.py` 同源）。"""
    path = Path(run_dir) / "metrics.json"
    if not path.exists():
        raise FileNotFoundError(f"缺少 {path}；先运行 src.edge.integration 生成记录包")
    return json.loads(path.read_text(encoding="utf-8"))


def load_comparison(path: str | Path) -> list[dict[str, Any]]:
    """读取 `comparison.json`，返回其中的 rows。"""
    path = Path(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        return list(payload.get("rows") or [])
    return list(payload)


def satisfaction_cards(metrics: Mapping[str, Any]) -> list[dict[str, Any]]:
    """把 `metrics.json` 变成卡片数据；缺字段的卡片直接不出现，不显示假 0。"""
    cards: list[dict[str, Any]] = []

    def add(label, key, *, help_text, digits=1):
        value = metrics.get(key)
        if value is None:
            return
        cards.append({
            "label": label,
            "value": round(float(value), digits),
            "unit": CARD_UNITS.get(key, ""),
            "help": help_text,
            "source_key": key,
        })

    add("需求满足率", "satisfaction_percent",
        help_text="min(交付,目标) 之和 ÷ 目标之和，只统计冻结队列")
    add("完成率", "completion_percent",
        help_text="缺电为 0 的会话数 ÷ 有效会话数；LP 目标是最小化总缺电，不最大化完成车数")
    add("总缺电量", "total_unmet_kwh",
        help_text="Σ max(目标−交付, 0)，单位 kWh", digits=3)
    add("削峰比例", "peak_reduction_percent",
        help_text="相对同队列 ASAP 参考峰值；必须与服务结果并列看")
    add("峰值功率", "peak_power_kw", help_text="实际站点总功率最大值，单位 kW")

    return cards


def caption(metrics: Mapping[str, Any], meta: Mapping[str, Any] | None = None) -> str:
    """第14章要求的统一标注：单位、仿真时间、策略、容量与数据范围。"""
    meta = dict(meta or {})
    parts = []

    delivered = metrics.get("total_delivered_kwh")
    target = metrics.get("total_target_kwh")
    if delivered is not None and target is not None:
        parts.append(f"交付/目标 {float(delivered):.3f}/{float(target):.2f} kWh")

    strategy = meta.get("strategy")
    if strategy:
        parts.append(f"策略 {strategy}")

    capacity = meta.get("capacity_kw")
    if capacity is not None:
        parts.append(f"容量 {float(capacity):g} kW")

    window = meta.get("window") or {}
    if isinstance(window, Mapping) and window.get("window_start_utc"):
        parts.append(f"仿真 {window['window_start_utc']} ~ {window.get('run_end_utc') or window.get('window_end_utc')}")

    data_mode = meta.get("data_mode")
    if data_mode:
        parts.append("人工样例（不可外推）" if data_mode == "fixture" else "真实数据")

    cohort = meta.get("cohort") or {}
    if isinstance(cohort, Mapping) and cohort.get("size") is not None:
        parts.append(f"冻结队列 {cohort['size']} 个会话")

    return " · ".join(parts)


def comparison_rows(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """归一化 `comparison.json` 的 rows，供比较图使用；缺字段保留为 None。"""
    normalized = []
    for row in rows:
        normalized.append({
            "run_id": row.get("run_id"),
            "strategy": row.get("strategy") or "unknown",
            "capacity_kw": row.get("capacity_kw"),
            "satisfaction_percent": row.get("satisfaction_percent"),
            "completion_percent": row.get("completion_percent"),
            "total_unmet_kwh": row.get("total_unmet_kwh"),
            "peak_reduction_percent": row.get("peak_reduction_percent"),
        })
    return normalized


def comparison_svg(rows: Sequence[Mapping[str, Any]], *,
                   value_key: str = "satisfaction_percent",
                   title: str = "策略比较：电量满足率") -> str:
    """生成策略比较柱状图（分组柱：容量档 × 策略）。"""
    rows = comparison_rows(rows)
    if not rows:
        return bar_chart_svg([], {}, title=title, subtitle="没有可比较的 run")

    capacities = sorted({row["capacity_kw"] for row in rows if row["capacity_kw"] is not None})
    names: list[str] = []
    for row in rows:
        if row["strategy"] not in names:
            names.append(row["strategy"])

    series = {}
    for name in names:
        series[name] = [
            next((row[value_key] for row in rows
                  if row["strategy"] == name and row["capacity_kw"] == capacity), None)
            for capacity in capacities
        ]

    return bar_chart_svg(
        [f"{capacity:g} kW" for capacity in capacities], series,
        title=title,
        subtitle="同一事件流、同一设备模型、同一网关；数值越低说明缺电越多",
        y_label="%")


# ------------------------------------------------------------------ 渲染层

def render_satisfaction_cards(metrics: Mapping[str, Any],
                              meta: Mapping[str, Any] | None = None,
                              *, st=None) -> list[dict[str, Any]]:
    """在 Streamlit 里渲染满足率卡片，返回所用卡片数据（便于测试与导出）。"""
    if st is None:
        import streamlit as st  # 懒加载：纯逻辑测试不需要 streamlit

    cards = satisfaction_cards(metrics)
    if not cards:
        st.info("该 run 还没有 metrics.json，先完成一次运行")
        return cards

    columns = st.columns(len(cards))
    for column, card in zip(columns, cards):
        column.metric(
            label=card["label"],
            value=f"{card['value']}{card['unit']}",
            help=card["help"],
        )

    text = caption(metrics, meta)
    if text:
        st.caption(text)
    return cards


def render_comparison_chart(rows: Sequence[Mapping[str, Any]], *,
                            st=None, value_key: str = "satisfaction_percent") -> str:
    """渲染策略比较图，返回 SVG 字符串（C 也可以直接拿去嵌页面）。"""
    if st is None:
        import streamlit as st

    svg = comparison_svg(rows, value_key=value_key)
    # SVG 直接内嵌，不依赖 plotly/kaleido，也不额外引依赖
    st.markdown(
        f'<div style="width:100%;overflow-x:auto">{svg}</div>',
        unsafe_allow_html=True)
    return svg
