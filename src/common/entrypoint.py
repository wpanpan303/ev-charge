"""业务尚未实现时的配置验收入口，不创建虚假的服务或运行结果。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.common.config import config_summary, load_config


def check_only_main(message: str) -> None:
    parser = argparse.ArgumentParser(description=message)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--check-config", action="store_true", help="只加载并检查统一配置，不启动业务")
    args = parser.parse_args()
    try:
        config = load_config(args.config)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"配置检查失败：{exc}\n")
    if args.check_config:
        print(json.dumps(config_summary(config), ensure_ascii=True, indent=2))
        return
    parser.exit(1, message + "\n可使用 --check-config 验证配置。\n")
