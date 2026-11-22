"""方案第6章环境验收；测试完关闭自行启动的MQTT进程。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib
import importlib.metadata
import json
from pathlib import Path
import platform
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid


def run(command, *, cwd, timeout=60):
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(f"命令失败，退出码{result.returncode}：{result.stderr[-2000:] or result.stdout[-2000:]}")
    return result.stdout.strip()


def mqtt_check(project: Path, config: dict, output: Path) -> dict:
    import paho.mqtt.client as mqtt

    folder = config["paths"]["mosquitto_dir"]
    broker, publisher, subscriber = [folder / name for name in (
        "mosquitto.exe", "mosquitto_pub.exe", "mosquitto_sub.exe")]
    for executable in (broker, publisher, subscriber):
        if not executable.is_file():
            raise RuntimeError(f"未找到消息程序：{executable}")
    version = run([str(broker), "-h"], cwd=project).splitlines()[0]
    # pub/sub帮助页可返回1；下方真实收发同时验证这两个程序能正常加载。
    host, port = config["mqtt"]["host"], config["mqtt"]["port"]
    from src.common.broker import write_broker_config
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex((host, port)) == 0:
            raise RuntimeError(f"{host}:{port}已被使用；未停止或复用其他进程")
    effective_broker_config = write_broker_config(config)
    topic = "ev/selftest/" + uuid.uuid4().hex
    cli_args = ["-h", host, "-p", str(port), "-t", topic]
    client = None
    process = None
    with (output / "mosquitto-selftest.log").open("wb") as log:
        try:
            process = subprocess.Popen([str(broker), "-c", str(effective_broker_config), "-v"],
                                       cwd=project, stdout=log, stderr=subprocess.STDOUT,
                                       stdin=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + 8
            ready = False
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise RuntimeError(f"Broker提前退出，退出码{process.returncode}，请看自检日志")
                with socket.socket() as probe:
                    probe.settimeout(0.2)
                    ready = probe.connect_ex((host, port)) == 0
                if ready:
                    break
                time.sleep(0.05)
            if not ready:
                raise RuntimeError("Broker未在8秒内开始监听")
            # 临时自检主题使用保留消息消除CLI订阅时序竞争，随后立即清除。
            # 业务功率指令主题仍然不retain。
            run([str(publisher), *cli_args, "-q", "1", "-m", "hello", "-r"], cwd=project, timeout=10)
            try:
                cli_message = run([str(subscriber), *cli_args, "-q", "1", "-C", "1", "-W", "5"], cwd=project, timeout=10)
                if cli_message != "hello":
                    raise RuntimeError("CLI收到的消息不是hello")
            finally:
                run([str(publisher), *cli_args, "-q", "1", "-r", "-n"], cwd=project, timeout=10)

            connected, subscribed, received = threading.Event(), threading.Event(), threading.Event()
            messages = []
            def on_connect(c, userdata, flags, reason, properties):
                if not reason.is_failure:
                    connected.set()
            def on_subscribe(c, userdata, mid, reasons, properties):
                if all(not getattr(reason, "is_failure", False) for reason in reasons):
                    subscribed.set()
            def on_message(c, userdata, message):
                messages.append(message.payload.decode("utf-8"))
                received.set()
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                 client_id="env-" + uuid.uuid4().hex,
                                 protocol=mqtt.MQTTv311)
            client.on_connect, client.on_subscribe, client.on_message = on_connect, on_subscribe, on_message
            client.connect(host, port, config["mqtt"]["keepalive_seconds"])
            client.loop_start()
            if not connected.wait(5):
                raise RuntimeError("Paho未完成连接")
            client.subscribe(topic + "/paho", qos=1)
            if not subscribed.wait(5):
                raise RuntimeError("Paho未收到订阅确认")
            info = client.publish(topic + "/paho", "hello", qos=1, retain=False)
            info.wait_for_publish(timeout=5)
            if not info.is_published() or not received.wait(5) or messages != ["hello"]:
                raise RuntimeError("Paho hello收发未通过")
        finally:
            if client is not None:
                client.disconnect()
                client.loop_stop()
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
    return {"status": "passed", "version": version, "host": host, "port": port,
            "cli_pub_sub_message": cli_message, "paho_message": messages[0],
            "broker_stopped_after_test": process is not None and process.poll() is not None,
            "installation_mode": "official_installer_extracted_project_local_no_service"}


def main():
    parser = argparse.ArgumentParser(description="项目环境、求解器和MQTT验收")
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    project = args.project_root.resolve()
    sys.path.insert(0, str(project))
    output = project / "runs" / "environment"
    output.mkdir(parents=True, exist_ok=True)
    report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(), "overall_status": "failed", "checks": {}}
    checks = report["checks"]
    try:
        expected_python = project / ".venv" / "Scripts" / "python.exe"
        if Path(sys.executable).resolve() != expected_python.resolve():
            raise RuntimeError("请用项目.venv中的Python执行，不要使用Miniconda基础环境")
        if sys.version_info[:2] != (3, 13) or struct.calcsize("P") != 8 or sys.prefix == sys.base_prefix:
            raise RuntimeError("需要独立的Python3.13 64位虚拟环境")
        report["python"] = {"version": platform.python_version(), "bits": struct.calcsize("P") * 8,
                            "executable": sys.executable, "base_prefix": sys.base_prefix,
                            "platform": platform.platform()}
        checks["python"] = "passed"
        checks["pip_check"] = run([sys.executable, "-m", "pip", "check"], cwd=project)
        packages = {"fastapi": "fastapi", "uvicorn": "uvicorn", "streamlit": "streamlit",
                    "plotly": "plotly", "pandas": "pandas", "numpy": "numpy", "cvxpy": "cvxpy",
                    "paho-mqtt": "paho.mqtt.client", "pydantic": "pydantic", "python-dotenv": "dotenv",
                    "requests": "requests", "PyYAML": "yaml", "pytest": "pytest"}
        report["packages"] = {}
        for distribution, module in packages.items():
            importlib.import_module(module)
            report["packages"][distribution] = importlib.metadata.version(distribution)
        checks["required_imports"] = "passed"
        import cvxpy as cp
        x = cp.Variable()
        problem = cp.Problem(cp.Minimize(x), [x >= 1])
        problem.solve(solver="CLARABEL")
        if problem.status != "optimal" or abs(float(x.value) - 1.0) > 1e-6:
            raise RuntimeError("小LP求解未达到optimal且x约为1")
        checks["linear_program"] = {"status": problem.status, "x": float(x.value),
                                    "solvers": cp.installed_solvers()}
        from src.common.config import load_config
        config = load_config()
        checks["config_and_raw_path"] = {"status": "passed",
                                         "raw_data_present": config["paths"]["raw_data"].is_file()}
        checks["data_regression"] = run([sys.executable, "-m", "pytest", "tests/test_normalize.py", "-q"], cwd=project)
        checks["mqtt"] = mqtt_check(project, config, output)
        frozen = run([sys.executable, "-m", "pip", "freeze"], cwd=project)
        lock = project / "requirements-lock.txt"
        lock.write_text(frozen + "\n", encoding="utf-8")
        report["lock_file"] = {"path": str(lock), "sha256": hashlib.sha256(lock.read_bytes()).hexdigest(),
                               "package_count": sum(bool(line and not line.startswith('#')) for line in frozen.splitlines())}
        report["overall_status"] = "passed"
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        (output / "environment-check.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        lines = ["# 第6章安装环境与首次自检结果", "", f'- 总状态：{report["overall_status"]}',
                 f'- 检查时间UTC：{report["checked_at_utc"]}', ""]
        if report.get("python"):
            lines += [f'- Python：{report["python"]["version"]}，{report["python"]["bits"]}位，独立.venv。']
        for name, detail in checks.items():
            lines += [f'- {name}：{json.dumps(detail, ensure_ascii=False)}']
        if report.get("lock_file"):
            lines += [f'- 已冻结依赖：{report["lock_file"]["package_count"]}项，requirements-lock.txt。']
        if report.get("error"):
            lines += [f'- 错误：{report["error"]}']
        lines += ["", "## 后续使用", "", "在项目根目录执行：", "", "```powershell",
                  r".\.venv\Scripts\python.exe scripts/check_environment.py",
                  r".\scripts\start_broker.ps1", "```", "",
                  "自检会启动并停止自己的broker；日常开发时用start_broker.ps1启动并保留终端，用Ctrl+C停止。",
                  "Mosquitto来自官方安装器，在tools/mosquitto内解包运行，未执行系统安装器或注册服务。",
                  "此结果只代表当前电脑；B和C需各自在同版本Python下重建.venv并用锁定文件安装、自检。", ""]
        (output / "environment-check.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["overall_status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
