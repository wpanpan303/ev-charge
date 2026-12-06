"""页面取数：每秒轻量读 + 低频重读（会话内缓存）。全部是 GET，只读，不写库、不建 MQTT 客户端。"""
from __future__ import annotations

from dataclasses import dataclass, replace
from time import monotonic

import requests
import streamlit as st

from ui import kit
from ui.kit import epoch, thin

SLOW_TTL_ACTIVE = 10.0
HISTORY_TTL_ACTIVE = 30.0
RETRY_AFTER = 2.0
HISTORY_POINTS = 120


class Api:
    """云端 API 的只读/控制客户端；超时按墙钟 2 秒，和回执等待保持同一口径。"""

    def __init__(self, base):
        self.base = base

    def get(self, path, **params):
        response = requests.get(self.base + path, params=params, timeout=2)
        response.raise_for_status()
        return response.json()

    def content(self, path, **params):
        response = requests.get(self.base + path, params=params, timeout=10)
        response.raise_for_status()
        return response.content

    def post(self, path, body):
        return requests.post(self.base + path, json=body, timeout=2)


@dataclass(frozen=True)
class Live:
    health: dict
    state: dict | None
    series: list
    fetched_at: str | None
    api_down: bool = False



BEIJING_OFFSET_SECONDS = 8 * 3600

def is_active(state):
    """运行进行中（started/resumed）才需要每秒重读曲线。"""
    return bool(state) and state.get("status") in {"started", "resumed"}


def read_live(api, previous, *, now):
    """读 /health、/state 和紧凑曲线。API 断开时沿用上一份快照并标记 api_down。"""
    try:
        health = api.get("/health")
        state = api.get("/state")
    except requests.RequestException:
        failures = st.session_state.get("live_failures", 0) + 1
        st.session_state.live_failures = failures
        if previous is None or previous.state is None:
            return Live({}, None, [], None, api_down=True)
        return previous if failures < 2 else replace(previous, api_down=True)
    st.session_state.live_failures = 0
    source = health.get("data_source") or {}
    if health.get("data_mode") == "synthetic":
        kit.set_display_offset(BEIJING_OFFSET_SECONDS)
    else:
        kit.set_display_offset(0.0)
    run_id = state.get("run_id")
    same_run = previous is not None and previous.state is not None and previous.state.get("run_id") == run_id
    series = previous.series if same_run and not is_active(state) else []
    if run_id and not series:
        try:
            series = api.get("/series", run_id=run_id, compact="true")
        except requests.RequestException:
            series = previous.series if same_run else []
    return Live(health, state, unique_times(series), now, api_down=False)


def unique_times(rows):
    """同一仿真时刻只留最后一条执行报告，曲线不出梳齿。"""
    latest = {}
    for row in rows or []:
        latest[row["sim_time_utc"]] = row
    return list(latest.values())


def _cached(name, run_id, active, ttl, loader):
    """低频读的结果缓存在会话里；运行结束后数据不再变化，就不再重读。"""
    cache = st.session_state.setdefault("feed_cache", {})
    key = (name, run_id)
    hit = cache.get(key)
    now = monotonic()
    if hit is not None:
        age = now - hit["at"]
        # 读成功：运行中按 ttl 复用，结束后永久复用；读失败：沿用上次成功的值，稍后再试。
        if hit["ok"] and (not active or age < ttl) or not hit["ok"] and (not active or age < RETRY_AFTER):
            return hit["value"]
    try:
        value = loader()
    except requests.RequestException:
        cache[key] = {"value": hit["value"] if hit and hit["ok"] else None, "at": now, "ok": False}
        return cache[key]["value"]
    cache[key] = {"value": value, "at": now, "ok": True}
    return value


def events(api, run_id, active):
    """事件 / 回执 / 计划三类原始记录（每类最多 1000 条）。"""
    if not run_id:
        return None
    return _cached("events", run_id, active, SLOW_TTL_ACTIVE, lambda: api.get("/events", run_id=run_id, limit=1000))


def metrics(api, run_id, active):
    if not run_id:
        return None
    return _cached("metrics", run_id, active, SLOW_TTL_ACTIVE, lambda: api.get("/metrics", run_id=run_id))


def vehicle_history(api, run_id, active):
    """完整执行报告压成的小结构：在充车辆数、每车功率历史、最近一次功率变化时刻。

    完整报告有数 MB，所以只在需要时读一次；运行中每 30 秒刷新，结束后不再读。
    """
    if not run_id:
        return None
    return _cached("history", run_id, active, HISTORY_TTL_ACTIVE,
                   lambda: reduce_reports(api.get("/series", run_id=run_id)))


def reduce_reports(reports):
    times, counts, last_change, history = [], [], {}, {}
    previous, present = {}, set()
    stride = max(1, -(-len(reports) // HISTORY_POINTS))
    for index, row in enumerate(reports):
        moment = epoch(row["sim_time_utc"])
        times.append(row["sim_time_utc"])
        counts.append(0)
        present = {vehicle["session_id"] for vehicle in row["vehicles"]}
        for vehicle in row["vehicles"]:
            sid = vehicle["session_id"]
            power = float(vehicle.get("actual_power_kw") or 0.0)
            counts[-1] += power > 0
            if sid in previous and abs(previous[sid] - power) > 1e-9:
                last_change[sid] = moment
            previous[sid] = power
        for sid, power in previous.items():
            if sid not in present:
                if power > 0:
                    last_change[sid] = moment
                previous[sid] = 0.0
        if index % stride == 0:
            for sid, power in previous.items():
                history.setdefault(sid, []).append((moment, round(power, 4)))
    if reports:
        end = epoch(reports[-1]["sim_time_utc"])
        for sid, power in previous.items():
            history.setdefault(sid, []).append((end, round(power, 4)))
    return {"counts": dict(zip(times, counts)), "history": history, "last_change": last_change}


def vehicle_aliases(run_id, reports, current_vehicles):
    """只用已发生报告为本次运行分配稳定的匿名标签（vehicle001…），页面不出现真实会话标识。"""
    groups = st.session_state.setdefault("a_vehicle_aliases_by_run", {})
    aliases = groups.setdefault(run_id, {})
    ordered = sorted((row for row in reports if row and row.get("run_id") == run_id),
                     key=lambda row: row["execution_seq"])
    for vehicles in [*(row.get("vehicles", []) for row in ordered), current_vehicles]:
        for vehicle in vehicles:
            aliases.setdefault(vehicle["session_id"], f"vehicle{len(aliases) + 1:03d}")
    return aliases


def mode_bands(logs, end_time):
    """从模式事件推断断云区间：FALLBACK/RESYNC 起，到回到 CLOUD 或运行末尾止。"""
    bands, open_band = [], None
    for event in sorted((row for row in (logs or {}).get("events", []) if row.get("event_type") == "mode"),
                        key=lambda row: row["event_seq"]):
        start = epoch(event["sim_time_utc"])
        if event["mode"] == "CLOUD":
            if open_band:
                bands.append({**open_band, "t1": start})
                open_band = None
        elif open_band is None:
            open_band = {"t0": start, "mode": event["mode"]}
        else:
            bands.append({**open_band, "t1": start})
            open_band = {"t0": start, "mode": event["mode"]}
    if open_band:
        bands.append({**open_band, "t1": end_time})
    return bands


def chart_series(series, history=None, limit=1200):
    """把紧凑曲线整理成图表数据：t/p/c 为 Unix 秒、kW、kW；n 为在充车辆数（缺明细时退回在站车辆数）。"""
    rows = series or []
    indexes = thin([row["site_power_kw"] for row in rows], limit)
    counts = (history or {}).get("counts", {})
    exact = bool(history)
    points = {"t": [], "p": [], "c": [], "n": []}
    for index in indexes:
        row = rows[index]
        points["t"].append(epoch(row["sim_time_utc"]))
        points["p"].append(round(float(row["site_power_kw"]), 4))
        points["c"].append(float(row["capacity_kw"]))
        count = counts.get(row["sim_time_utc"])
        exact &= count is not None
        points["n"].append(count if count is not None else len(row["vehicles"]))
    return points, "在充车辆数" if exact else "在站车辆数"


def batch(api, data_mode, previous):
    """最新一批批量结果；5 秒内不重复读。数据模式变了就丢弃旧结果。"""
    if previous is not None and previous.get("data_mode") != data_mode:
        previous = None
    if previous is not None and monotonic() < st.session_state.get("batch_due", 0):
        return previous
    try:
        previous = api.get("/batch/latest")
    except requests.RequestException:
        pass
    st.session_state.batch_due = monotonic() + 5
    return previous
