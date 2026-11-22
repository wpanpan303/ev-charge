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
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from uuid import uuid4

API = "http://127.0.0.1:8000"


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def get_state(timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f"{API}/state", timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_pause() -> dict:
    body = json.dumps({"request_id": f"demo-limit-{uuid4().hex}"}).encode("utf-8")
    request = urllib.request.Request(
        f"{API}/runs/pause", data=body, method="POST",
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=24.0,
                        help="从运行起点算起跑多少仿真小时（默认 24）")
    parser.add_argument("--until", default=None,
                        help="绝对仿真时刻（UTC ISO），给了就忽略 --hours")
    parser.add_argument("--poll", type=float, default=1.5, help="轮询间隔秒")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if not args.quiet:
        print(f"等待运行开始……（目标：{'绝对 ' + args.until if args.until else f'{args.hours:g} 仿真小时'}）",
              flush=True)

    start = None
    run_id = None
    target = parse(args.until) if args.until else None

    while True:
        try:
            state = get_state()
        except (urllib.error.URLError, OSError):
            # 云端还没起来，继续等
            time.sleep(args.poll)
            continue

        snapshot = state.get("snapshot")
        if not state.get("run_id") or not snapshot:
            time.sleep(args.poll)
            continue

        moment = parse(snapshot["sim_time_utc"])
        if start is None:
            start = moment
            run_id = state["run_id"]
            target = target or (start + timedelta(hours=args.hours))
            if not args.quiet:
                print(f"运行已开始：run_id={run_id}  起点={start.isoformat()}  目标={target.isoformat()}",
                      flush=True)

        if moment >= target:
            result = post_pause()
            print(f"已在仿真时刻 {moment.isoformat()} 自动暂停（目标 {target.isoformat()}）", flush=True)
            print(f"暂停结果：{json.dumps(result, ensure_ascii=False)}", flush=True)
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
