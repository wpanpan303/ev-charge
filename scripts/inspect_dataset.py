"""体检 ACN 原始导出文件：在跑 normalize 之前先看这批数据能不能用。

用法：

    .\\.venv\\Scripts\\python.exe scripts\\inspect_dataset.py
    .\\.venv\\Scripts\\python.exe scripts\\inspect_dataset.py --path data\\raw\\acn_caltech_raw.json

检查项对应实施方案第4、5章：
- 原始文件是否可分页完整（`_links.next` / `_meta.total` 与记录数是否矛盾）；
- 会话、插口、时区字段是否齐全；
- 有多少会话在拔枪前有有效正申报（这决定"覆盖率"，不是失败）；
- 时间跨度与站点当地时间是否合理（用于识破 Web Interface 的历史时区偏移）；
- 同一插口是否存在重叠会话（第5章要求记录后人工复核或按规则排除）；
- 与 A 记录的查询窗口（2019-05-01T14:11Z ~ 2019-05-02T14:11Z）命中多少条，
  便于判断是否复现了 A 的 36 个会话 / 106 条事件。

不写任何文件，只打印结论；发现致命问题以非零码退出。
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATH = PROJECT_ROOT / "data" / "raw" / "acn_caltech_raw.json"
A_WINDOW = ("2019-05-01T14:11:00Z", "2019-05-02T14:11:00Z")


def parse_time(value):
    """ACN 原始时间是 RFC 1123（Wed, 01 May 2019 08:18:45 GMT）；也兼容 ISO 8601。

    与 src/data/normalize.parse_time 保持同一套解析口径，避免体检与清洗得出不同结论。
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError("时间缺失或不是字符串")
    text = value.strip()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        moment = parsedate_to_datetime(text)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("时间必须带时区")
    return moment.astimezone(timezone.utc)


def utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def load(path: Path):
    raw_bytes = path.read_bytes()
    data = json.loads(raw_bytes.decode("utf-8-sig"))
    if isinstance(data, list):
        return raw_bytes, data, {}
    if isinstance(data, dict) and isinstance(data.get("_items"), list):
        return raw_bytes, data["_items"], data
    raise ValueError("既不是会话列表，也不是 {_meta, _items} 导出对象")


def main() -> int:
    parser = argparse.ArgumentParser(description="ACN原始导出体检")
    parser.add_argument("--path", type=Path, default=DEFAULT_PATH)
    args = parser.parse_args()

    path: Path = args.path
    if not path.exists():
        print(f"[致命] 文件不存在：{path}")
        print("       请按 data/raw/README.md 从 https://ev.caltech.edu/dataset.html 导出")
        return 2

    problems: list[str] = []
    warnings: list[str] = []

    raw_bytes, rows, wrapper = load(path)
    print(f"文件      : {path}")
    print(f"大小      : {len(raw_bytes):,} 字节")
    print(f"SHA256    : {hashlib.sha256(raw_bytes).hexdigest()}")
    print(f"顶层形态  : {'会话列表' if not wrapper else '{_meta, _items} 导出对象'}")
    print(f"记录数    : {len(rows)}")

    if wrapper:
        meta = wrapper.get("_meta") or {}
        links = wrapper.get("_links") or {}
        print(f"_meta     : {json.dumps(meta, ensure_ascii=False)}")
        total = meta.get("total")
        if isinstance(total, int) and not isinstance(total, bool) and total > len(rows):
            problems.append(f"_meta.total={total} 大于本文件记录数{len(rows)}，导出被分页截断")
        if isinstance(links, dict) and links.get("next"):
            problems.append("响应仍有 _links.next，说明后续页没取完")
    else:
        warnings.append("顶层是裸列表，没有 _meta：无法核对网页显示的记录数")

    sessions = {}
    stations = defaultdict(list)
    timezone_names = defaultdict(int)
    connection_times = []
    with_valid_input = 0
    total_inputs = 0
    duplicate_ids = 0
    missing_fields = 0

    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            problems.append(f"第{index}条不是对象")
            continue
        session_id = row.get("sessionID")
        station_id = row.get("stationID")
        if not session_id or not station_id:
            missing_fields += 1
            continue
        if session_id in sessions:
            duplicate_ids += 1
            continue
        sessions[session_id] = row

        timezone_names[str(row.get("timezone"))] += 1

        try:
            connected = parse_time(row.get("connectionTime"))
            disconnected = parse_time(row.get("disconnectTime"))
        except ValueError:
            problems.append(f"{session_id} 的接入/拔枪时间无法解析")
            continue
        if connected >= disconnected:
            problems.append(f"{session_id} 接入不早于拔枪")
        connection_times.append(connected)
        stations[station_id].append((connected, disconnected, session_id))

        inputs = row.get("userInputs") or []
        if not isinstance(inputs, list):
            problems.append(f"{session_id} 的 userInputs 不是列表")
            continue
        total_inputs += len(inputs)
        valid = 0
        for entry in inputs:
            if not isinstance(entry, dict):
                continue
            requested = entry.get("kWhRequested")
            departure = entry.get("requestedDeparture")
            modified = entry.get("modifiedAt")
            if not isinstance(requested, (int, float)) or isinstance(requested, bool):
                continue
            if requested <= 0 or not departure or not modified:
                continue
            try:
                parse_time(departure)
                parse_time(modified)
            except ValueError:
                continue
            valid += 1
        if valid:
            with_valid_input += 1

    if duplicate_ids:
        warnings.append(f"有{duplicate_ids}条sessionID重复（第5章要求去重并留审计）")
    if missing_fields:
        problems.append(f"有{missing_fields}条缺少sessionID或stationID")

    print(f"唯一会话  : {len(sessions)}")
    print(f"时区取值  : {dict(timezone_names)}")
    print(f"申报条数  : {total_inputs}（含无效）")
    print(f"有效正申报: {with_valid_input} 个会话 / {len(sessions)} "
          f"= {(with_valid_input / len(sessions) * 100) if sessions else 0:.1f}% 覆盖率")
    if with_valid_input == 0:
        problems.append("没有任何会话在拔枪前有有效正申报，无法生成调度事件")

    if connection_times:
        print(f"接入时间  : {utc(min(connection_times))} ~ {utc(max(connection_times))}")
        daytime = sum(1 for t in connection_times if 13 <= t.hour < 20)
        share = daytime / len(connection_times) * 100
        print(f"落在13:00-20:00Z: {daytime}/{len(connection_times)} = {share:.0f}%"
              "（Caltech的PDT上午到站应落在此区间）")
        if share < 30:
            warnings.append("大量接入时刻不在13:00-20:00Z，可能踩到Web Interface的"
                            "历史时区偏移（官网公告：2019-10-10前的下载偏7-8小时）")

    overlaps = []
    for station_id, spans in stations.items():
        spans.sort()
        for previous, current in zip(spans, spans[1:]):
            if current[0] < previous[1]:
                overlaps.append((station_id, previous[2], current[2]))
    print(f"插口重叠  : {len(overlaps)} 处")
    if overlaps:
        warnings.append(f"同桩重叠{len(overlaps)}处，normalize会记审计或拒绝，需按第5章复核")

    start, end = (parse_time(value) for value in A_WINDOW)
    in_window = sum(1 for t in connection_times if start <= t < end)
    print(f"命中A窗口 : {in_window} 个会话在 {A_WINDOW[0]} ~ {A_WINDOW[1]} 内"
          "（A记录的是36个会话/106条事件）")
    if in_window == 36:
        print("           ^ 与A的36个会话一致，说明复现了他的数据窗口")
    elif in_window:
        print("           ^ 与A的36不一致：正常，说明导出窗口不同，"
              "需用 normalize --sync-config 对齐配置")

    # 本文件自身的查询窗口（_meta 里的 start/end），用于解释与A的条数差异。
    meta = wrapper.get("_meta") or {}
    try:
        our_start, our_end = parse_time(meta.get("start")), parse_time(meta.get("end"))
    except (ValueError, TypeError):
        our_start = our_end = None
    if our_start is not None:
        print(f"本文件窗口: {utc(our_start)} ~ {utc(our_end)}")
        if our_start < start:
            extra = [t for t in connection_times if our_start <= t < start]
            print(f"           ^ 比A窗口早 {utc(our_start)}~{utc(start)} 这一段里"
                  f"还有 {len(extra)} 个会话（这解释了条数差异）")
        elif our_start > start:
            missing = [t for t in connection_times if start <= t < our_start]
            print(f"           ^ 比A窗口晚开始，A窗口前段 {len(missing)} 个会话不在本文件里")

    print()
    for warning in warnings:
        print(f"[警告] {warning}")
    for problem in problems:
        print(f"[致命] {problem}")

    if problems:
        print("\n结论：这份导出不能直接进normalize，先解决上面的致命项。")
        return 1
    print("\n结论：结构可用，可以继续跑 python -m src.data.normalize")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
