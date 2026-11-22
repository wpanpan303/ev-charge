"""项目本地 Mosquitto：从统一配置渲染运行文件，不修改静态模板。

只支持单机课程演示的回环地址。启动器只管理自己创建的子进程，
不注册服务、不修改全局环境，也不停止占用端口的其它程序。
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from typing import Any

from src.common.config import load_config

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _listener(config: dict[str, Any]) -> tuple[str, int]:
    mqtt = config.get("mqtt")
    if not isinstance(mqtt, dict) or mqtt.get("host") != "127.0.0.1":
        raise ValueError("本机 Broker 的 mqtt.host 必须为 127.0.0.1")
    port = mqtt.get("port")
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("mqtt.port 必须为 1 至 65535 的整数")
    return "127.0.0.1", port


def render_broker_config(config: dict[str, Any]) -> str:
    """使用已经合并本机覆盖的有效配置；仅输出 Broker 白名单字段。"""
    host, port = _listener(config)
    return (f"listener {port} {host}\n"
            "allow_anonymous true\n"
            "persistence false\n"
            "log_dest stdout\n")


def _root(config: dict[str, Any]) -> Path:
    root = Path(config.get("project_root", PROJECT_ROOT))
    if not root.is_absolute():
        raise ValueError("project_root 必须是绝对路径")
    return root.resolve()


def _configured_path(config: dict[str, Any], key: str) -> Path:
    paths = config.get("paths")
    if not isinstance(paths, dict) or key not in paths:
        raise ValueError(f"统一配置缺少 paths.{key}")
    path = Path(paths[key])
    if not path.is_absolute():
        raise ValueError(f"paths.{key} 必须先由 load_config 解析为绝对路径")
    return path.resolve()


def write_broker_config(config: dict[str, Any], output_path: str | Path | None = None) -> Path:
    """以 UTF-8 无 BOM 原子写运行配置；相对显式输出按项目根解析。"""
    content = render_broker_config(config).encode("utf-8")
    root = _root(config)
    if output_path is None:
        target = _configured_path(config, "runs_dir") / "broker" / "mosquitto-runtime.conf"
    else:
        target = Path(output_path)
        if not target.is_absolute():
            target = root / target
    target = target.resolve()
    if target == (root / "config" / "mosquitto.conf").resolve():
        raise ValueError("运行配置不能覆盖 config/mosquitto.conf 静态模板")
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".mosquitto-",
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        os.replace(temporary, target)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return target



def resolve_mosquitto(config: dict[str, Any]) -> Path:
    """Find an existing Windows broker; never install or register a service."""
    import shutil
    candidates = [_configured_path(config, "mosquitto_dir") / "mosquitto.exe"]
    custom = os.environ.get("MOSQUITTO_DIR")
    if custom:
        candidates.append(Path(custom) / "mosquitto.exe")
    located = shutil.which("mosquitto.exe") or shutil.which("mosquitto")
    if located:
        candidates.append(Path(located))
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / "mosquitto/mosquitto.exe")
    candidates += [Path(drive + ":/Mosquitto/mosquitto.exe") for drive in ("C", "D", "E")]
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise RuntimeError("未找到已有Mosquitto。请在本机.env设置EV_MOSQUITTO_DIR，例如 E:/Mosquitto；无须重新安装。")


def _check_port_available(host: str, port: int) -> None:
    """仅尝试绑定后立即释放；绝不停止或复用已有监听程序。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((host, port))
    except OSError as exc:
        raise RuntimeError(f"{host}:{port} 已被占用或不可绑定；未停止任何其它进程") from exc


def _stop_own_process(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _run_broker(config: dict[str, Any]) -> int:
    host, port = _listener(config)
    executable = resolve_mosquitto(config)
    _check_port_available(host, port)
    runtime = write_broker_config(config)
    print(f"正在启动 Broker：{host}:{port}，按 Ctrl+C 停止本次子进程。", flush=True)
    # 显式继承现有终端输出句柄；CREATE_NO_WINDOW 不创建另一个控制台窗口。
    process = subprocess.Popen(
        [str(executable), "-c", str(runtime), "-v"],
        cwd=_root(config), stdin=subprocess.DEVNULL,
        stdout=sys.stdout, stderr=sys.stderr,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        code = process.wait()
        if code:
            print(f"Broker 已退出，退出码 {code}；请检查当前终端日志。", file=sys.stderr)
        return code
    except KeyboardInterrupt:
        print("\n正在停止本次 Broker 子进程。", file=sys.stderr)
        return 130
    finally:
        _stop_own_process(process)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="以统一配置检查或启动项目本地 MQTT Broker")
    parser.add_argument("--config", type=Path, help="选择另一份模型运行 YAML；仍由 load_config 合并覆盖")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只打印有效监听配置，不写文件、不启动")
    mode.add_argument("--start", action="store_true", help="启动前台 Broker；无参数时默认启动")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        if args.check:
            host, port = _listener(config)
            print(json.dumps({"mode": "check", "host": host, "port": port}, ensure_ascii=True))
            print(render_broker_config(config), end="")
            return 0
        return _run_broker(config)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"Broker 启动或配置检查失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
