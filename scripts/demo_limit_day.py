"""演示限时：仿真时间到达指定时刻时自动暂停云端运行。

不改任何服务端代码、不改配置——只是调用 C 已有的 `POST /runs/pause`。

为什么需要它：云端会从事件流开头一直跑下去（`config/data.yaml` 的窗口只用于下载查询与
manifest，不约束运行时）。28 天要跑十几分钟，演示只想要一天。

用法（演示前在另一个终端开着）：

    .\\.venv\\Scripts\\python.exe scripts\\demo_limit_day.py                       # 默认跑到 +24 仿真小时
    .\\.venv\\Scripts\\python.exe scripts\\demo_limit_day.py --until 2019-05-02T07:00:00Z
    .\\.venv\\Scripts\\python.exe scripts\\demo_limit_day.py --hours 6            # 只跑 6 仿真小时

它会在启动时记下当前 run 的仿真时刻作为起点，到达"起点 + 时长"即暂停，并打印一行结论。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.common.config import load_config  # noqa: E402


def parse(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.utcoffset() is None:
        raise ValueError("仿真时刻必须带时区，例如 2019-05-02T07:00:00Z")
    return moment.astimezone(timezone.utc)


def get_state(api: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f"{api}/state", timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_pause(api: str, run_id: str, poll: float) -> dict:
    body = json.dumps({"run_id": run_id, "request_id": f"demo-limit-{uuid4().hex}"}).encode("utf-8")
    request = urllib.request.Request(
        f"{api}/runs/pause", data=body, method="POST",
        headers={"Content-Type": "application/json"})
    deadline = time.monotonic() + 10
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            with urllib.request.urlopen(request, timeout=min(2, remaining)) as response:
                result = json.loads(response.read().decode("utf-8"))
                if response.status != 202:
                    return result
        except urllib.error.HTTPError as exc:
            if exc.code != 503:
                raise
        except OSError:
            pass
        time.sleep(min(poll, max(0, deadline - time.monotonic())))
    raise TimeoutError("10 秒内未收到边缘暂停回执")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=24.0,
                        help="从首次读到运行时间起计多少仿真小时（默认 24）")
    parser.add_argument("--until", default=None,
                        help="绝对仿真时刻（UTC ISO），给了就忽略 --hours")
    parser.add_argument("--poll", type=float, default=1.5, help="轮询间隔秒")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    if not math.isfinite(args.poll) or args.poll <= 0:
        parser.error("--poll 必须为正数")
    if args.until is None and (not math.isfinite(args.hours) or args.hours <= 0):
        parser.error("--hours 必须为正数")
    try:
        target = parse(args.until) if args.until else None
        duration = timedelta(hours=args.hours) if target is None else None
        config = load_config()["api"]
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))
    api = f"http://{config['host']}:{config['port']}"

    if not args.quiet:
        print(f"等待运行开始……（目标：{'绝对 ' + args.until if args.until else f'{args.hours:g} 仿真小时'}）",
              flush=True)

    run_id = None

    while True:
        try:
            state = get_state(api)
        except (urllib.error.URLError, OSError):
            # 云端还没起来，继续等
            time.sleep(args.poll)
            continue

        current_run_id = state.get("run_id")
        status = state.get("status")
        if run_id and (current_run_id != run_id or status == "finished"):
            print("所监视的运行已结束或已切换，停止自动暂停。", file=sys.stderr)
            return 1
        report = state.get("execution") or state.get("snapshot")
        if status not in {"started", "resumed", "paused"} or not current_run_id or not report:
            time.sleep(args.poll)
            continue

        moment = parse(report["sim_time_utc"])
        if run_id is None:
            run_id = current_run_id
            if target is None:
                target = moment + duration
            if not args.quiet:
                print(f"运行已开始：run_id={run_id}  起点={moment.isoformat()}  目标={target.isoformat()}",
                      flush=True)

        if moment >= target:
            if status == "paused":
                print(f"运行已暂停（目标 {target.isoformat()}）", flush=True)
                return 0
            try:
                result = post_pause(api, run_id, args.poll)
            except OSError as exc:
                print(f"暂停失败：{exc}", file=sys.stderr)
                return 1
            if result.get("accepted") is not True:
                print(f"边缘未确认暂停：{result.get('reason', '未知原因')}", file=sys.stderr)
                return 1
            print(f"达到目标时刻 {target.isoformat()}，边缘已确认自动暂停。", flush=True)
            return 0

        if not args.quiet:
            left = (target - moment).total_seconds() / 3600.0
            print(f"  仿真 {moment.strftime('%m-%d %H:%M')}  还剩 {left:.1f} 仿真小时", flush=True)

        time.sleep(args.poll)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n已停止监视（不会影响正在进行的运行）")
