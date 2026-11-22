"""A设备模型入口。人工样例与真实事件回放使用明确模式，不启动B/C业务。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.common.config import config_summary, load_config


def main() -> None:
    parser = argparse.ArgumentParser(description="A设备模型：配置检查、人工三车或真实事件回放")
    parser.add_argument("--config", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-config", action="store_true")
    mode.add_argument("--fixture-demo", action="store_true")
    mode.add_argument("--replay-real", action="store_true")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
        if args.check_config:
            print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
            return
        from src.edge.check_model import run_fixture, run_real
        if args.fixture_demo:
            report = run_fixture(config)
        elif args.replay_real:
            report = run_real(config)
        else:
            parser.exit(1, "请选择 --fixture-demo 或 --replay-real；完整MQTT闭环等待B/C接入。\n")
        print(json.dumps(report, ensure_ascii=True, indent=2))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError) as exc:
        parser.exit(1, f"设备模型运行失败：{exc}\n")


if __name__ == "__main__":
    main()
