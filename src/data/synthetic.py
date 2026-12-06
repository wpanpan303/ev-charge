"""Generate reproducible synthetic sessions for the existing private replay engine."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from src.data.normalize import normalize, utc

PROFILES = {"workday": "普通工作日", "morning-peak": "早高峰集中到达"}
GENERATOR_VERSION = 1
DEFAULT_SEED = 20261110
BAY_COUNT = 20
REFERENCE_KW = 7.0


@dataclass(frozen=True)
class Scenario:
    profile: str = "morning-peak"
    seed: int = DEFAULT_SEED
    days: int = 1

    def __post_init__(self):
        if self.profile not in PROFILES:
            raise ValueError("未知模拟场景")
        if type(self.seed) is not int or not 0 <= self.seed <= 2**32 - 1:
            raise ValueError("随机种子必须是 0 到 4294967295 的整数")
        if type(self.days) is not int or not 1 <= self.days <= 28:
            raise ValueError("仿真天数必须是 1 到 28 的整数")


def add_arguments(parser, modes=None):
    target = modes if modes is not None else parser
    target.add_argument("--synthetic", nargs="?", const="morning-peak", choices=tuple(PROFILES),
                        help="使用模拟场景，默认 morning-peak，也可选 workday")
    parser.add_argument("--seed", type=int, help="模拟随机种子")
    parser.add_argument("--days", type=int, help="模拟天数，1 到 28")


def scenario_from_args(args, seed, *, selected=None):
    profile = selected or args.synthetic
    if profile is None:
        if args.seed is not None or args.days is not None:
            raise ValueError("--seed 和 --days 仅用于模拟场景")
        return None
    return Scenario(profile, seed if args.seed is None else args.seed,
                    1 if args.days is None else args.days)


def _requests(day, random, profile):
    """Yield (desired arrival, declared minutes, target kWh, actual minutes)."""
    if profile == "morning-peak":
        for index in range(15):
            arrival = day + timedelta(minutes=510 + random.randrange(0, 11))
            urgent = index < 5
            stay = random.randrange(45, 76) if urgent else random.randrange(270, 421)
            target = (round(REFERENCE_KW * stay / 60 * random.uniform(.82, .98), 2) if urgent
                      else round(random.uniform(14, 29), 2))
            actual = stay - random.randrange(25, 46) if not urgent and index in {7, 12} else stay
            yield arrival, stay, target, actual
        visitors = 5
    else:
        for _ in range(12):
            arrival = day + timedelta(minutes=random.randrange(465, 631))
            stay = random.randrange(240, 451)
            yield arrival, stay, round(random.uniform(8, 23), 2), stay
        visitors = 8
    for _ in range(visitors):
        arrival = day + timedelta(minutes=random.randrange(690, 931))
        stay = random.randrange(50, 151)
        target = min(random.uniform(3, 13), REFERENCE_KW * stay / 60 * .88)
        yield arrival, stay, round(target, 2), stay


def _generate(spec):
    random = Random(spec.seed)
    zone = ZoneInfo("Asia/Shanghai")
    start = datetime(2026, 1, 5, tzinfo=zone)
    available = [start] * BAY_COUNT
    sessions = []
    for offset in range(spec.days):
        day = start + timedelta(days=offset)
        for arrival, declared_minutes, target, actual_minutes in sorted(_requests(day, random, spec.profile)):
            bay = next((index for index, end in enumerate(available) if end <= arrival), None)
            if bay is None:
                bay = min(range(BAY_COUNT), key=available.__getitem__)
            connected = max(arrival, available[bay])
            disconnect = connected + timedelta(minutes=actual_minutes)
            declared = connected + timedelta(minutes=declared_minutes)
            available[bay] = disconnect
            sessions.append({
                "sessionID": f"sim-{len(sessions)+1:04d}", "stationID": f"sim-bay-{bay+1:02d}",
                "timezone": zone.key, "connectionTime": utc(connected), "disconnectTime": utc(disconnect),
                "userInputs": [{"modifiedAt": utc(connected), "requestedDeparture": utc(declared),
                                "kWhRequested": target}],
            })
    normalized = normalize(sessions)
    summary = normalized["summary"]
    if summary["accepted_session_count"] != len(sessions) or summary["main_candidate_session_count"] != len(sessions):
        raise RuntimeError("模拟会话未全部通过项目清洗检查")
    events = normalized["events"]
    contents = "".join(json.dumps(event, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
                       for event in events).encode("utf-8")
    manifest = {
        "data_mode": "synthetic", "kind": "seeded_synthetic_sessions",
        "generator_version": GENERATOR_VERSION, "profile": spec.profile,
        "profile_label": PROFILES[spec.profile], "seed": spec.seed, "days": spec.days,
        "timezone": zone.key, "simulated_start_date": start.date().isoformat(),
        "bay_count": BAY_COUNT, "target_reference_power_kw": REFERENCE_KW,
        "session_count": len(sessions), "event_count": len(events),
        "events_sha256": sha256(contents).hexdigest(),
    }
    return manifest, contents


def write_scenario(spec, folder):
    """Write a new private input directory and publish it only when complete."""
    folder = Path(folder)
    if folder.exists():
        raise ValueError(f"模拟数据目录已存在，请使用新路径：{folder}")
    manifest, events = _generate(spec)
    folder.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder.parent) as temporary:
        staged = Path(temporary) / "input"
        staged.mkdir()
        (staged / "events.jsonl").write_bytes(events)
        (staged / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged.rename(folder)
    return manifest


def read_manifest(folder):
    manifest = json.loads((Path(folder) / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("data_mode") != "synthetic" or manifest.get("kind") != "seeded_synthetic_sessions":
        raise ValueError("模拟场景来源标记无效")
    return manifest


def read_events(folder, manifest):
    contents = (Path(folder) / "events.jsonl").read_bytes()
    if sha256(contents).hexdigest() != manifest["events_sha256"]:
        raise ValueError("模拟事件与来源清单的 SHA256 不一致")
    events = [json.loads(line) for line in contents.splitlines()]
    if len(events) != manifest["event_count"] or not events:
        raise ValueError("模拟事件数量与来源清单不一致")
    return events


def main():
    parser = argparse.ArgumentParser(description="生成事件流和可复现的模拟数据来源清单")
    add_arguments(parser)
    parser.set_defaults(synthetic="morning-peak")
    parser.add_argument("--output", type=Path, required=True, help="新的生成目录")
    args = parser.parse_args()
    try:
        spec = scenario_from_args(args, DEFAULT_SEED)
        source = write_scenario(spec, args.output)
        print(json.dumps(source, ensure_ascii=False, indent=2))
    except (OSError, TypeError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
