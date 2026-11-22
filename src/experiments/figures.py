"""B：零依赖 SVG 图表（第14/18/20章"功率曲线"与"策略比较图"）。

为什么不用 matplotlib：项目统一依赖里没有它（第6章的安装清单是 fastapi/uvicorn/
streamlit/plotly/pandas/numpy/cvxpy/... ），为一个课程图表再装一个绘图库不划算。
这里直接输出 SVG 文本，任何浏览器、Word、Inkscape 都能打开，而且可以做逐字比对测试。

两个图：

- ``bar_chart_svg``：策略比较图（分组柱状），用于"容量档 × 策略"的满足率对照；
- ``step_line_svg``：站点功率阶梯图，含容量上限参考线，用于展示削峰效果。

两者都只做"画图"，不做任何数据取舍；数值缺失时明确写"无数据"而不是画成 0。
"""
from __future__ import annotations

from html import escape
from typing import Iterable, Mapping, Sequence


_COLORS = ("#2b6cb0", "#c05621", "#2f855a", "#6b46c1", "#b7791f")

_FONT = ("font-family=\"Segoe UI, Microsoft YaHei, sans-serif\" font-size=\"12\"")


def _text(x: float, y: float, content: str, *, anchor: str = "start",
          size: int | None = None, weight: str | None = None,
          fill: str = "#1a202c") -> str:
    attributes = [f'x="{x:.1f}"', f'y="{y:.1f}"', f'text-anchor="{anchor}"',
                  f'fill="{fill}"']
    if size is not None:
        attributes.append(f'font-size="{size}"')
    if weight is not None:
        attributes.append(f'font-weight="{weight}"')
    return f"<text {' '.join(attributes)}>{escape(str(content))}</text>"


def _frame(width: int, height: int, title: str, subtitle: str | None) -> list[str]:
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img">',
        f"<title>{escape(title)}</title>",
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
        f"<g {_FONT}>",
        _text(24, 28, title, size=16, weight="bold"),
    ]
    if subtitle:
        parts.append(_text(24, 48, subtitle, fill="#4a5568"))
    return parts


def bar_chart_svg(groups: Sequence[str],
                  series: Mapping[str, Sequence[float | None]],
                  *, title: str, subtitle: str | None = None,
                  y_label: str = "%", y_max: float = 100.0,
                  width: int = 820, height: int = 400) -> str:
    """分组柱状图：``groups`` 是X轴分类，``series[名称][i]`` 是第 i 组的数值。"""
    groups = list(groups)
    names = list(series)
    if not groups or not names:
        return "\n".join(_frame(width, height, title, subtitle)
                         + [_text(24, 90, "无数据", fill="#a0aec0"), "</g>", "</svg>"])

    left, right, top, bottom = 64, 24, 88, 64
    plot_w = width - left - right
    plot_h = height - top - bottom
    y_max = float(y_max) if y_max else 100.0

    parts = _frame(width, height, title, subtitle)

    # 坐标轴与网格
    for tick in range(5):
        value = y_max * tick / 4
        y = top + plot_h - plot_h * tick / 4
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" '
                     f'y2="{y:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(_text(left - 8, y + 4, f"{value:g}{y_label}", anchor="end",
                            fill="#718096"))

    group_w = plot_w / len(groups)
    bar_total_w = group_w * 0.72
    bar_w = bar_total_w / len(names)

    for group_index, group in enumerate(groups):
        centre = left + group_w * (group_index + 0.5)
        for series_index, name in enumerate(names):
            values = series[name]
            value = values[group_index] if group_index < len(values) else None
            x = centre - bar_total_w / 2 + bar_w * series_index
            if value is None:
                parts.append(_text(x + bar_w / 2, top + plot_h - 6, "—",
                                   anchor="middle", fill="#a0aec0"))
                continue
            ratio = max(0.0, min(float(value), y_max)) / y_max
            bar_h = plot_h * ratio
            y = top + plot_h - bar_h
            parts.append(
                f'<rect x="{x + 2:.1f}" y="{y:.1f}" width="{max(bar_w - 4, 1):.1f}" '
                f'height="{bar_h:.1f}" fill="{_COLORS[series_index % len(_COLORS)]}"/>')
            parts.append(_text(x + bar_w / 2, y - 6, f"{float(value):.1f}",
                               anchor="middle", fill="#2d3748"))
        parts.append(_text(centre, top + plot_h + 22, str(group), anchor="middle",
                           fill="#2d3748"))

    # 图例
    legend_x = left
    for index, name in enumerate(names):
        parts.append(f'<rect x="{legend_x}" y="{height - 34}" width="12" height="12" '
                     f'fill="{_COLORS[index % len(_COLORS)]}"/>')
        parts.append(_text(legend_x + 18, height - 24, name))
        legend_x += 28 + 12 * len(str(name)) + len(str(name)) * 5

    parts.extend(["</g>", "</svg>"])
    return "\n".join(parts)


def step_line_svg(points: Iterable[tuple[float, float]], *,
                  title: str, subtitle: str | None = None,
                  capacity_kw: float | None = None,
                  capacity_points: Iterable[tuple[float, float]] = (),
                  x_label: str = "仿真时间 (h)", y_label: str = "kW",
                  width: int = 820, height: int = 380) -> str:
    """站点功率阶梯图：``points`` 是 (起始小时, 功率kW)，按时间升序。"""
    points = [(float(x), float(y)) for x, y in points]
    capacity_points = [(float(x), float(y)) for x, y in capacity_points]
    if not points:
        return "\n".join(_frame(width, height, title, subtitle)
                         + [_text(24, 90, "无数据", fill="#a0aec0"), "</g>", "</svg>"])

    left, right, top, bottom = 64, 24, 88, 56
    plot_w = width - left - right
    plot_h = height - top - bottom

    x_max = max(x for x, _ in points + capacity_points) or 1.0
    y_peak = max([y for _, y in points + capacity_points] + ([capacity_kw] if capacity_kw is not None else [0.0]))
    y_max = max(y_peak * 1.15, 1e-9)

    def sx(x: float) -> float:
        return left + plot_w * (x / x_max)

    def sy(y: float) -> float:
        return top + plot_h - plot_h * (y / y_max)

    parts = _frame(width, height, title, subtitle)

    for tick in range(5):
        value = y_max * tick / 4
        y = sy(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" '
                     f'y2="{y:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        parts.append(_text(left - 8, y + 4, f"{value:.0f}", anchor="end", fill="#718096"))

    for tick in range(5):
        value = x_max * tick / 4
        parts.append(_text(sx(value), top + plot_h + 20, f"{value:.1f}",
                           anchor="middle", fill="#718096"))

    def step_path(series):
        path = []
        for index, (x, y) in enumerate(series):
            path.append(f"{'M' if index == 0 else 'L'} {sx(x):.1f} {sy(y):.1f}")
            path.append(f"L {sx(x + _segment_width(series, index, x_max)):.1f} {sy(y):.1f}")
        return " ".join(path)

    parts.append(f'<path d="{step_path(points)}" fill="none" stroke="#2b6cb0" '
                 f'stroke-width="2"/>')

    if capacity_points:
        parts.append(f'<path d="{step_path(capacity_points)}" fill="none" stroke="#c53030" '
                     f'stroke-width="2" stroke-dasharray="6 4"/>')
        parts.append(_text(left + plot_w - 4, top - 10, "站点容量（虚线）",
                           anchor="end", fill="#c53030"))
    elif capacity_kw is not None:
        y = sy(capacity_kw)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
                     f'stroke="#c53030" stroke-width="2" stroke-dasharray="6 4"/>')
        parts.append(_text(left + plot_w - 4, y - 6, f"容量 {capacity_kw:g} kW",
                           anchor="end", fill="#c53030"))

    parts.append(_text(left + plot_w / 2, height - 12, x_label, anchor="middle",
                       fill="#4a5568"))
    parts.append(_text(18, top + plot_h / 2, y_label, anchor="middle", fill="#4a5568"))

    parts.extend(["</g>", "</svg>"])
    return "\n".join(parts)


def _segment_width(points: Sequence[tuple[float, float]], index: int,
                   x_max: float) -> float:
    """本段持续宽度：用下一点的横坐标，最后一点补到总时长。"""
    if index + 1 < len(points):
        return max(points[index + 1][0] - points[index][0], 0.0)
    return max(x_max - points[index][0], 0.0)
