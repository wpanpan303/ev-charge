"""Prepare real ACN data on each computer; tokens remain in local .env only."""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from dotenv import set_key

from src.common.config import load_config
from src.data.download import DownloadError, download, load_token


def _require_token(config, prompt_token):
    try:
        load_token(config["project_root"])
        return
    except DownloadError:
        if not prompt_token or not sys.stdin.isatty():
            raise DownloadError("请在本机项目根目录.env填写ACN_TOKEN，或交互运行setup_project.cmd后重试") from None
    token = getpass.getpass("请输入ACN官方API令牌（输入隐藏，只保存到本机.env）：").strip()
    if not token or any(ord(char) < 32 or ord(char) == 127 for char in token):
        raise DownloadError("令牌为空或格式无效，未保存")
    set_key(config["project_root"] / ".env", "ACN_TOKEN", token, quote_mode="always")


def prepare_real_data(config, *, prompt_token=False):
    """Reuse a local raw file, or download all API pages; never overwrite raw data."""
    raw = config["paths"]["raw_data"]
    downloaded = False
    if not raw.is_file():
        _require_token(config, prompt_token)
        print("本机缺少真实数据，正在从ACN官方API下载并核对全部分页……", flush=True)
        download(config)
        downloaded = True
    needs_cleaning = True
    try:
        from src.edge.check_model import _real_events
        _, manifest = _real_events(config)
        mapping = {"audit_summary.json": "audit_summary", "audit.csv": "audit_csv", "events.jsonl": "processed_events",
                   "history.jsonl": "historical_sessions", "selection.json": "selection", "audit_report.md": "audit_report"}
        needs_cleaning = (manifest["summary"]["early_input_tolerance_seconds"]
                          != config["cleaning"]["early_input_tolerance_seconds"])
        for name, key in mapping.items():
            path = config["paths"][key]
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != manifest["outputs"][name]["sha256"]:
                needs_cleaning = True
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        needs_cleaning = True
    if needs_cleaning:
        print("正在本机生成清洗结果和来源清单……", flush=True)
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-m", "src.data.normalize", "--audit",
                        "--config", str(config["config_file"])], cwd=config["project_root"], check=True)
    from src.edge.check_model import _real_events
    events, manifest = _real_events(config)
    return {"status": "ready", "data_mode": "real", "api_downloaded_this_time": downloaded,
            "cleaned_this_time": needs_cleaning, "sessions": manifest["summary"]["accepted_session_count"],
            "event_count": len(events), "raw_file": raw.name, "source_sha256": manifest["source_sha256"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="本机真实数据准备；缺文件时自动API下载，不使用人工数据替代")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--prompt-token", action="store_true", help="没有令牌时允许隐藏输入并保存到本机.env")
    args = parser.parse_args(argv)
    try:
        result = prepare_real_data(load_config(args.config), prompt_token=args.prompt_token)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print("真实数据准备失败：" + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
