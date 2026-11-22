"""A的只读车辆表和图表组件，供C的页面复用；不推进仿真或写数据库。

输入仅限设备已经产生的ExecutionReport、已发生trace和封存sessions。
默认以vehicle001等标签替代内部会话/桩标识；返回值不带私有源对象。
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
import re
from typing import Iterable, Mapping


STATES = {"WAITING": "等待申报", "QUEUED": "等待充电", "CHARGING": "正在充电",
          "TARGET_MET": "本次目标已达成", "DISCONNECTED": "已离站"}


def _number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
        raise ValueError(label + "必须是有限非负数")
    return float(value)


def _time(value) -> datetime:
    if not isinstance(value, str):
        raise ValueError("轨迹时间必须是带UTC时区的字符串")
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("轨迹时间格式非法") from exc
    if moment.tzinfo is None or moment.utcoffset() != timezone.utc.utcoffset(moment):
        raise ValueError("轨迹时间必须明确使用UTC")
    return moment


def _vehicle_rows(vehicles: Iterable[Mapping], *, completed: bool, aliases: Mapping[str, str] | None = None) -> list[dict]:
    vehicles = list(vehicles)
    identifiers = [row.get("session_id") for row in vehicles]
    if any(not isinstance(value, str) or not value for value in identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError("车辆记录必须包含不重复的会话标识")
    # 标识只用于本次转换内部排序，不返回原ID、桩ID、申报离站或源用户字段。
    rows = []
    for index, vehicle in enumerate(sorted(vehicles, key=lambda row: row["session_id"]), 1):
        alias = aliases[vehicle["session_id"]] if aliases is not None else f"vehicle{index:03d}"
        if not isinstance(alias, str) or not re.fullmatch(r"vehicle[0-9]+", alias):
            raise ValueError("匿名标签必须使用vehicle加数字，不能传入真实标识")
        delivered = _number(vehicle["delivered_energy_kwh"], "交付电量")
        target = vehicle["target_energy_kwh"]
        if target is not None:
            target = _number(target, "目标电量")
        state = vehicle["state"]
        if state not in STATES:
            raise ValueError("车辆状态不在设备状态集合内")
        if completed and state != "DISCONNECTED":
            raise ValueError("封存结果必须属于已经离站的会话")
        power = 0.0 if completed else _number(vehicle["actual_power_kw"], "实际功率")
        if state in {"WAITING", "TARGET_MET", "DISCONNECTED"} and power > 0:
            raise ValueError("当前车辆状态不允许正功率")
        rows.append({"vehicle": alias, "state": STATES[state],
                     "target_energy_kwh": target, "delivered_energy_kwh": delivered,
                     "actual_power_kw": power,
                     "target_completion_percent": None if not target else min(100.0, 100 * delivered / target)})
    if len({row["vehicle"] for row in rows}) != len(rows):
        raise ValueError("匿名标签不能重复")
    return rows


def vehicle_rows(execution_report: Mapping, *, aliases: Mapping[str, str] | None = None) -> list[dict]:
    """转换当前执行报告；C可在Python端保留aliases，使刷新前后的匿名标签稳定。"""
    _time(execution_report["sim_time_utc"])
    return _vehicle_rows(execution_report["vehicles"], completed=False, aliases=aliases)


def session_rows(sessions: Iterable[Mapping]) -> list[dict]:
    """转换已封存会话结果；匿名标签仅在本次表中有效，不代表真实车牌。"""
    return _vehicle_rows(sessions, completed=True)


def trace_series(trace: Iterable[Mapping]) -> dict[str, list]:
    """从已发生轨迹提取功率和累计交付量；只累加记录增量，不重新做电量积分。"""
    rows = list(trace)
    if not rows:
        raise ValueError("执行轨迹为空，请先运行模型验收")
    power_times, powers, capacities = [], [], []
    energy_times, energies = [], []
    previous_end = None
    total = 0.0
    for row in rows:
        start, end = _time(row["start_sim"]), _time(row["end_sim"])
        if end <= start or (previous_end is not None and start != previous_end):
            raise ValueError("轨迹必须按时间连续排列，区间不能倒退、重叠或为空")
        elapsed = _number(row["elapsed_seconds"], "执行秒数")
        if not math.isclose((end - start).total_seconds(), elapsed, abs_tol=1e-6, rel_tol=1e-10):
            raise ValueError("轨迹起止时刻与执行秒数不一致")
        capacity = _number(row["capacity_kw"], "站点容量")
        if not isinstance(row["power_kw"], Mapping) or not isinstance(row["delivered_delta_kwh"], Mapping):
            raise ValueError("轨迹功率与电量增量必须是映射")
        power = math.fsum(_number(value, "轨迹实际功率") for value in row["power_kw"].values())
        delta = math.fsum(_number(value, "本段已交付增量") for value in row["delivered_delta_kwh"].values())
        if power > capacity + 1e-6:
            raise ValueError("实际总功率超过站点容量，不能生成通过图表")
        if not energy_times:
            energy_times.append(row["start_sim"])
            energies.append(0.0)
        power_times.extend((row["start_sim"], row["end_sim"]))
        powers.extend((power, power))
        capacities.extend((capacity, capacity))
        total = math.fsum((total, delta))
        energy_times.append(row["end_sim"])
        energies.append(total)
        previous_end = end
    # 该回放的最后事件已经处理；不把最后一个区间的功率外推到未来。
    power_times.append(rows[-1]["end_sim"])
    powers.append(0.0)
    capacities.append(capacities[-1])
    return {"power_times": power_times, "power_kw": powers, "capacity_kw": capacities,
            "energy_times": energy_times, "delivered_energy_kwh": energies}


def make_power_figure(trace: Iterable[Mapping], *, title: str = "实际站点功率与容量"):
    """返回Plotly图对象；调用方自行决定嵌入Streamlit、HTML或其他只读页面。"""
    import plotly.graph_objects as go
    series = trace_series(trace)
    figure = go.Figure()
    figure.add_trace(go.Scatter(x=series["power_times"], y=series["capacity_kw"], name="模型容量上限",
                               mode="lines", line={"color": "#cf8a1b", "dash": "dash", "width": 2}))
    figure.add_trace(go.Scatter(x=series["power_times"], y=series["power_kw"], name="已执行总功率",
                               mode="lines", fill="tozeroy", line={"color": "#1c67a0", "width": 2}))
    figure.update_layout(title=title, template="plotly_white", height=350, margin={"l": 52, "r": 18, "t": 55, "b": 54},
                         xaxis_title="仿真时间（UTC，历史日期）", yaxis_title="功率 kW", hovermode="x unified",
                         legend={"orientation": "h", "y": 1.1}, font={"family": "Microsoft YaHei, Arial"})
    return figure


def make_energy_figure(trace: Iterable[Mapping], *, title: str = "本次模型累计实际交付电量"):
    import plotly.graph_objects as go
    series = trace_series(trace)
    figure = go.Figure(go.Scatter(x=series["energy_times"], y=series["delivered_energy_kwh"],
                                 name="累计交付量", mode="lines", line={"color": "#238768", "width": 2}))
    figure.update_layout(title=title, template="plotly_white", height=350, margin={"l": 58, "r": 18, "t": 55, "b": 54},
                         xaxis_title="仿真时间（UTC，历史日期）", yaxis_title="电量 kWh", hovermode="x unified",
                         font={"family": "Microsoft YaHei, Arial"})
    return figure
