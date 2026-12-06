"""异常与事件的整理逻辑（纯函数，不依赖 Streamlit）：把事件 / 回执 / 超限整理成时间线条目。

状态语义沿用接口原值，不自创：模式 CLOUD / FALLBACK / RESYNC，回执原因取自网关的 reason 字段。
"""
from __future__ import annotations

from ui.kit import epoch

TOLERANCE_KW = 1e-6

TYPES = {
    # key: (标签, 语气, 标题, 说明)
    "fallback": ("进入 FALLBACK", "warn", "站点", "云端链路不可用，边缘网关切换为本地受限 EDF 接管"),
    "resync": ("恢复 RESYNC", "info", "站点", "链路恢复，先上报当前状态，再补传断云期间的记录"),
    "cloud": ("恢复 CLOUD", "ok", "站点", "新计划已被网关接受，回到云端调度"),
    "limit": ("超限", "bad", "站点", "实际功率超过站点容量"),
    "clipped": ("计划被裁剪", "warn", "网关", "云端计划超出限额，网关等比裁剪后执行"),
    "rejected": ("计划被拒绝", "bad", "网关", "网关拒绝了一份云端计划"),
    "local": ("本地计划", "warn", "网关", "云端不可用，网关用本地 EDF 生成计划并执行"),
    "capacity": ("容量调整", "info", "站点", "站点容量被修改，下一个决策点按新容量分配"),
    "run": ("运行控制", "muted", "站点", ""),
    "accepted": ("计划已受理", "muted", "网关", "网关按云端计划执行"),
}
RUN_TEXT = {"started": "运行开始", "paused": "运行暂停，当前供电停止", "resumed": "运行继续",
            "finished": "运行结束"}
# 默认只看异常和值得注意的事件；500 多条“已受理”会淹没时间线，需要时再打开。
DEFAULT_TYPES = ("fallback", "resync", "cloud", "limit", "clipped", "rejected", "local", "capacity", "run")


def exceed_intervals(series):
    """实际功率超过容量的连续区间 [(起始秒, 结束秒)]。"""
    intervals, start, end = [], None, None
    for row in series or []:
        moment = epoch(row["sim_time_utc"])
        if row["site_power_kw"] > row["capacity_kw"] + TOLERANCE_KW:
            start = moment if start is None else start
            end = moment
        elif start is not None:
            intervals.append((start, end))
            start = None
    if start is not None:
        intervals.append((start, end))
    return intervals


def _item(kind, key, moment, who, text, result, seq, raw):
    tag, tone, _, default_text = TYPES[key]
    return {"id": f"{kind}:{seq}", "type": key, "tag": tag, "tone": tone, "t": moment, "who": who or TYPES[key][2],
            "text": text or default_text, "result": result, "seq": seq, "raw": raw}


def classify(logs, series=None):
    """返回按仿真时间倒序的条目；raw 保留原始消息体供详情面板展示。"""
    logs = logs or {}
    # 计划里的每车功率，用来把“被裁剪”写成“计划多少 → 实际多少”。
    plans = {row.get("command_id"): row.get("power_kw") or {} for row in logs.get("commands", [])}
    items = []
    for event in logs.get("events", []):
        kind, mode = event["event_type"], event.get("mode")
        if kind == "mode":
            key = {"FALLBACK": "fallback", "RESYNC": "resync"}.get(mode, "cloud")
        elif kind == "capacity":
            key = "capacity"
        else:
            key = "run"
        text = RUN_TEXT.get(kind) if key == "run" else ""
        items.append(_item("event", key, epoch(event["sim_time_utc"]), "", text, event.get("detail"),
                           event["event_seq"], event))
    for ack in logs.get("acks", []):
        status, _, reason = ack.get("reason", "").partition(": ")
        key = {"ACCEPTED_CLIPPED": "clipped", "LOCAL_ACCEPTED": "local", "REJECTED": "rejected"}.get(status, "accepted")
        actual = ack.get("actual_power_kw") or {}
        vehicles = len(actual)
        planned = plans.get(ack.get("command_id")) or {}
        before, after = sum(planned.values() or []), sum(actual.values() or [])
        touched = sum(1 for sid, value in planned.items() if abs((actual.get(sid) or 0) - (value or 0)) > 1e-6)
        text = ""
        if key == "clipped" and planned:
            biggest = max((abs((actual.get(sid) or 0) - (value or 0)) for sid, value in planned.items()), default=0)
            change = "< 0.1 kW" if 0 < biggest < .05 else f"{biggest:.1f} kW"
            text = (f"计划 {before:.1f} kW，网关按执行限额裁剪为 {after:.1f} kW；"
                    f"{touched} 辆车被下调，最大调整 {change}")
        items.append(_item("ack", key, epoch(ack["sim_time_utc"]), f"网关 · {vehicles} 辆车" if vehicles else "",
                           text, reason.strip() or None, ack["snapshot_seq"], ack))
    for index, (start, end) in enumerate(exceed_intervals(series)):
        minutes = max(1, round((end - start) / 60))
        items.append(_item("limit", "limit", start, "", f"实际功率超过站点容量，持续约 {minutes} 仿真分钟", None,
                           index, {"start": start, "end": end}))
    items.sort(key=lambda item: (-item["t"], item["id"]))
    return items


def filter_items(items, types):
    chosen = set(types)
    return [item for item in items if item["type"] in chosen]


def counters(items, formal=None):
    """顶部计数：超限时长、降级次数、拒单数、超交付量。超限时长与超交付量取 B 的正式指标。"""
    formal = formal or {}
    return {
        "降级次数": sum(item["type"] == "fallback" for item in items),
        "拒单数": sum(item["type"] == "rejected" for item in items),
        "limit_exceedance_hours": formal.get("limit_exceedance_hours"),
        "overdelivered_kwh": formal.get("overdelivered_kwh"),
    }


def is_quiet(items):
    """没有超限、降级、拒单时用正向文案，而不是空表。"""
    return not any(item["type"] in {"limit", "fallback", "rejected"} for item in items)
