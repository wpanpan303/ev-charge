"""启动本机 MQTT、云端、设备执行器和看板。"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from src.data.synthetic import add_arguments, scenario_from_args, write_scenario


ROOT = Path(__file__).resolve().parent


def _stop_owned(process):
    """仅停止本启动器持有句柄的子进程，绝不按端口或进程名批量结束。"""
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def start_python(arguments, *, env=None, **options):
    child_env = dict(os.environ if env is None else env)
    child_env.setdefault("OPENBLAS_NUM_THREADS", "1")
    child_env.setdefault("OMP_NUM_THREADS", "1")
    executable = sys.executable
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        # 避开Windows venv重定向器，使句柄直接对应实际Python进程。
        executable = sys._base_executable
        child_env["__PYVENV_LAUNCHER__"] = sys.executable
    return subprocess.Popen([executable, *arguments], env=child_env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)


def _available(host, port, label):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((host, port))
    except OSError as exc:
        raise RuntimeError(f"{label}端口 {host}:{port} 已占用或不可绑定。未停止或复用任何已有进程；"
                           "请先正常结束之前的演示，或修改统一配置/.env中的本机端口。") from exc


def _listening(host, port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(.2)
        return probe.connect_ex((host, port)) == 0


def _children_alive(workers):
    for label, process, log in workers:
        if process.poll() is not None:
            raise RuntimeError(f"{label}退出，退出码{process.returncode}。请查看日志：{log}")


def _wait_port(host, port, workers, label, timeout=15):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        _children_alive(workers)
        if _listening(host, port):
            return
        sleep(.15)
    raise RuntimeError(f"{label}未在{timeout}秒内开始监听；请查看本次启动日志。")


def _wait_health(config, mode, workers):
    api = config["api"]
    url = f"http://{api['host']}:{api['port']}/health"
    opener = build_opener(ProxyHandler({}))
    deadline = monotonic() + 35
    last = "API尚未返回健康状态"
    while monotonic() < deadline:
        _children_alive(workers)
        try:
            with opener.open(Request(url, headers={"Accept": "application/json"}), timeout=1) as response:
                health = json.load(response)
            if health.get("data_mode") != mode:
                raise RuntimeError("云端数据模式与启动模式不一致，已停止本次启动。")
            if health.get("strategy_available") is False:
                raise RuntimeError("云端调度算法不可用，请同步B的正式算法；真实模式不会切换人工策略。")
            if health.get("solver_available") is False:
                raise RuntimeError(f"求解器{config['solver']}不可用，请先完成该电脑的求解器环境自检。")
            required = ("broker", "edge", "database", "strategy_available", "solver_available")
            if all(health.get(key) is True for key in required):
                return health
            last = "尚未就绪：" + "、".join(key for key in required if health.get(key) is not True)
        except (OSError, HTTPError, URLError, json.JSONDecodeError) as exc:
            last = f"API等待中（{type(exc).__name__}）"
        sleep(.2)
    raise RuntimeError(f"云端/设备未在35秒内就绪：{last}。请查看本次启动日志。")


def _preflight(config, mode, *, broker_running=False):
    try:
        for module in ("paho.mqtt.client", "cvxpy", "fastapi", "uvicorn", "streamlit"):
            importlib.import_module(module)
    except (ImportError, OSError) as exc:
        raise RuntimeError("项目依赖无法载入，请在此电脑按requirements-lock.txt安装并完成环境自检。"
                           f" 底层错误：{type(exc).__name__}: {str(exc)[:350]}") from exc
    import cvxpy as cp
    if config["solver"] not in cp.installed_solvers():
        raise RuntimeError(f"求解器{config['solver']}未安装，请先完成第6章求解器自检。")
    from src.common.broker import resolve_mosquitto
    executable = None if broker_running else resolve_mosquitto(config)
    if mode == "real":
        if config["data_mode"] != "real":
            raise RuntimeError("真实模式要求config/base.yaml中的data_mode为real；不会使用人工数据替代。")
        if config["strategy"] == "rolling_lp" and config["solver"] != "CLARABEL":
            raise RuntimeError("B交付的滚动LP使用CLARABEL；请将统一配置solver设为CLARABEL，避免页面标注与实际求解不一致。")
        try:
            from src.edge.check_model import _real_events
            from src.cloud.scheduling import scheduler
            events, manifest = _real_events(config)
            # 启动器只做来源/正式入口检查，不先额外求解LP；RealPeer启动时再做一次公开探针。
            scheduler(config["strategy"])
            scheduler("edf")
            evidence = {"data_mode": "real", "event_count": len(events), "source_sha256": manifest["source_sha256"]}
        except (ImportError, OSError, ValueError, RuntimeError, NotImplementedError) as exc:
            raise RuntimeError("真实模式准备失败：需要已审计的真实JSON/manifest/events及B的正式策略、EDF回退。"
                               f" 请先同步代码并重新清洗，或显式选择--fixture人工验收。详情：{exc}") from exc
        return executable, evidence
    if mode == "synthetic":
        from src.cloud.scheduling import scheduler
        from src.edge.real_peer import check_formal_replay

        check_formal_replay(config)
        scheduler(config["strategy"])
        scheduler("edf")
        return executable, {"data_mode": mode}
    for name in ("three_cars.json", "three_cars_case.json"):
        if not (ROOT / "data/fixtures" / name).is_file():
            raise RuntimeError(f"人工验收文件缺失：data/fixtures/{name}，请先同步仓库。")
    return executable, {"data_mode": "fixture"}


def _choose_mode():
    choices = {"1": ("real", None), "2": ("fixture", None),
               "3": ("synthetic", "morning-peak"), "4": ("synthetic", "workday")}
    print("\n请选择演示模式：\n  1 真实历史会话\n  2 人工三车验收"
          "\n  3 模拟数据 · 早高峰集中到达\n  4 模拟数据 · 普通工作日")
    while True:
        answer = input("输入1至4后按回车：").strip()
        if answer in choices:
            return choices[answer]
        print("请输入1至4。")


def _bootstrap(arguments):
    environment = ROOT / ".venv"
    if Path(sys.prefix).resolve() == environment.resolve():
        return None
    executable = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not executable.is_file():
        import struct
        if sys.version_info[:2] == (3, 13) and struct.calcsize("P") == 8:
            return None
        raise RuntimeError("项目没有.venv，请选择已安装依赖的Python 3.13 64位环境运行start_demo.py。")
    child = subprocess.Popen([str(executable), str(ROOT / "start_demo.py"), *arguments], cwd=ROOT)
    try:
        return child.wait()
    except KeyboardInterrupt:
        # 子启动器共享本终端，会收到Ctrl+C；给其时间关闭自己创建的四个服务。
        try:
            child.wait(timeout=20)
        except subprocess.TimeoutExpired:
            _stop_owned(child)
        return 0


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="一键启动本地broker、云端、单个设备执行器和看板")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--real", dest="mode", action="store_const", const="real", help="真实历史数据+正式B策略，不自动降为人工")
    modes.add_argument("--fixture", dest="mode", action="store_const", const="fixture", help="明确标记的人工三车验收")
    add_arguments(parser, modes)
    parser.add_argument("--choose-mode", action="store_true", help="交互选择演示模式，供双击CMD使用")
    parser.add_argument("--open-browser", action="store_true", help="全部服务就绪后打开本机看板")
    parser.add_argument("--step-wall", type=float, default=.35, help="设备步墙钟秒数，默认0.35；不改变仿真积分时长")
    args = parser.parse_args(arguments)
    if (args.mode or args.synthetic) and args.choose_mode:
        parser.error("--choose-mode不能与显式模式同时使用")
    if not 0 < args.step_wall <= 60:
        parser.error("--step-wall必须大于0且不超过60")
    workers, handles = [], []
    folder = None
    try:
        delegated = _bootstrap(arguments)
        if delegated is not None:
            return delegated
        mode, profile = (_choose_mode() if args.choose_mode else
                         ("synthetic" if args.synthetic else args.mode or "real", args.synthetic))
        labels = {"real": "真实历史会话", "fixture": "人工三车验收", "synthetic": "模拟数据"}
        print(f"当前模式：{labels[mode]}（{mode}）", flush=True)
        os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        from src.common.config import load_config
        from src.common.broker import write_broker_config
        config = load_config()
        scenario = scenario_from_args(args, config["seed"], selected=profile)
        mqtt = config["mqtt"]
        broker_running = _listening(mqtt["host"], mqtt["port"])
        if not broker_running:
            _available(mqtt["host"], mqtt["port"], "MQTT")
        for section, label in (("api", "API"), ("dashboard", "看板")):
            _available(config[section]["host"], config[section]["port"], label)
        if mode == "real":
            from src.data.prepare import prepare_real_data
            ready = prepare_real_data(config, prompt_token=True)
            print(f"真实数据就绪：{ready['sessions']}个会话，{ready['event_count']}条事件。", flush=True)
        executable, _ = _preflight(config, mode, broker_running=broker_running)
        run_name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + f"-{mode}-{os.getpid()}"
        folder = config["paths"]["runs_dir"] / "demo_start" / run_name
        folder.mkdir(parents=True, exist_ok=False)
        if scenario is not None:
            input_folder = folder / "synthetic_input"
            source = write_scenario(scenario, input_folder)
            print(f"模拟数据就绪：{source['profile_label']}，{source['session_count']}个会话，"
                  f"随机种子 {source['seed']}。", flush=True)
        environment = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        environment.pop("ACN_TOKEN", None)
        database = (config["paths"]["database"] if mode == "real"
                    else config["paths"]["runs_dir"] / f"c-{mode}.sqlite3")
        environment["EV_DB_PATH"] = str(database)

        def launch(label, command, *, python=False):
            log = folder / ("%02d.log" % (len(workers) + 1))
            handle = log.open("wb")
            handles.append(handle)
            options = {"cwd": ROOT, "stdin": subprocess.DEVNULL, "stdout": handle, "stderr": subprocess.STDOUT}
            if python:
                process = start_python(command, env=environment, **options)
            else:
                process = subprocess.Popen(command, env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)
            workers.append((label, process, log))
            print(f"已启动{label}，日志：{log.name}", flush=True)

        if broker_running:
            print(f"使用已有的本机 MQTT 监听 {mqtt['host']}:{mqtt['port']}，由云端健康检查确认连接。", flush=True)
        else:
            runtime = write_broker_config(config, folder / "mosquitto-runtime.conf")
            launch("本机MQTT代理", [str(executable), "-c", str(runtime), "-v"])
            _wait_port(mqtt["host"], mqtt["port"], workers, "MQTT代理")
        cloud = ["-m", "src.cloud.main"]
        if mode == "fixture":
            cloud += ["--fixture"]
            edge = ["-m", "src.edge.c_fixture"]
        else:
            edge = ["-m", "src.edge.real_peer"]
            if mode == "synthetic":
                arguments = ["--synthetic-input", str(input_folder)]
                cloud += arguments
                edge += arguments
            else:
                edge += ["--real"]
        edge += ["--step-wall", str(args.step_wall)]
        launch("云端API", cloud, python=True)
        launch("唯一设备执行器", edge, python=True)
        _wait_health(config, mode, workers)
        dashboard = config["dashboard"]
        launch("Streamlit看板", ["-m", "streamlit", "run", "ui/app.py", "--server.address", dashboard["host"],
                                  "--server.port", str(dashboard["port"]), "--server.headless", "true", "--browser.gatherUsageStats", "false"], python=True)
        _wait_port(dashboard["host"], dashboard["port"], workers, "Streamlit看板")
        url = f"http://{dashboard['host']}:{dashboard['port']}"
        print(f"\n全部服务已就绪。模式：{mode}\n看板：{url}\n数据库：{database}\n本次日志：{folder}\n"
              "请保持此终端打开；在页面点击开始。按Ctrl+C结束本次演示并清理本启动器创建的服务。", flush=True)
        if args.open_browser:
            import webbrowser
            if not webbrowser.open(url):
                print("浏览器未自动打开，请手动打开上方看板地址。", flush=True)
        while True:
            _children_alive(workers)
            sleep(.25)
    except (KeyboardInterrupt, EOFError):
        print("\n正在结束本次演示。", flush=True)
        return 0
    except (OSError, ImportError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(f"启动失败：{exc}", file=sys.stderr, flush=True)
        if folder is not None:
            print(f"本次日志：{folder}", file=sys.stderr)
        return 1
    finally:
        for _, process, _ in reversed(workers):
            _stop_owned(process)
        for handle in handles:
            handle.close()


if __name__ == "__main__":
    raise SystemExit(main())
