"""复用已有环境，为拉取后的完整项目准备本机数据；不安装软件。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib
import json
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main(argv=None):
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="使用现有Python环境准备项目，不安装或下载软件")
    parser.add_argument("--fixture-only", action="store_true", help="只准备人工模式，不调用ACN API")
    args = parser.parse_args(args_list)
    project_python = ROOT / ".venv" / "Scripts" / "python.exe"
    if project_python.is_file() and Path(sys.prefix).resolve() != (ROOT / ".venv").resolve():
        return subprocess.call([str(project_python), str(Path(__file__).resolve()), *args_list], cwd=ROOT)
    state = {"status": "in_progress", "fixture_only": args.fixture_only,
             "started_at_utc": datetime.now(timezone.utc).isoformat(),
             "python_executable": sys.executable, "python_version": sys.version.split()[0]}
    destination = ROOT / "runs" / "setup" / "setup.json"

    def save():
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        if sys.version_info[:2] != (3, 13) or struct.calcsize("P") != 8:
            raise RuntimeError("请使用已经配置好的Python 3.13 64位环境运行本脚本。不会自动安装或创建环境。")
        save()
        print("复用现有Python环境：" + sys.executable, flush=True)
        modules = ("yaml", "dotenv", "requests", "paho.mqtt.client", "cvxpy",
                   "fastapi", "uvicorn", "streamlit", "plotly", "pandas")
        for name in modules:
            try:
                importlib.import_module(name)
            except (ImportError, OSError) as exc:
                message = f"当前环境无法加载{name}，请切换到已配置好的项目Python环境。"
                if "DLL" in str(exc) or "应用程序控制" in str(exc):
                    message += " 系统报告DLL加载失败；若为应用程序控制策略拦截，请由设备管理员处理该策略。"
                raise RuntimeError(message) from None
        state["dependencies_available"] = True
        target = ROOT / ".env"
        if not target.exists():
            try:
                with target.open("x", encoding="utf-8") as stream:
                    stream.write((ROOT / ".env.example").read_text(encoding="utf-8-sig"))
            except FileExistsError:
                pass
        from src.common.config import load_config
        from src.common.broker import resolve_mosquitto
        broker = resolve_mosquitto(load_config())
        state["broker_executable"] = str(broker)
        print("使用已有MQTT代理：" + str(broker), flush=True)
        if args.fixture_only:
            state["data_mode_prepared"] = "fixture"
            print("人工模式已就绪；本次没有请求ACN API。", flush=True)
        else:
            print("准备官方历史数据；令牌仅在本机输入和保存。", flush=True)
            result = subprocess.call([sys.executable, "-m", "src.data.prepare", "--prompt-token"], cwd=ROOT)
            if result:
                raise RuntimeError("真实数据准备尚未完成，请按终端提示处理后重试。未显示或记录令牌。")
            state["data_mode_prepared"] = "real"
        state.update(status="passed", finished_at_utc=datetime.now(timezone.utc).isoformat())
        save()
        choice = "2（人工三车）" if args.fixture_only else "1（真实历史会话）"
        print("准备完成。双击start_demo.cmd，选择" + choice + "，再在网页点击开始运行。", flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        state.update(status="failed", error=str(exc), finished_at_utc=datetime.now(timezone.utc).isoformat())
        try:
            save()
        except OSError:
            pass
        print("项目准备未完成：" + str(exc), file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
