"""Run C's local demonstration from an IDE after starting Mosquitto."""
import os
from pathlib import Path
import subprocess
import sys
from time import sleep


def start_python(arguments, *, env=None, **options):
    child_env = dict(os.environ if env is None else env)
    executable = sys.executable
    if os.name == "nt" and sys.prefix != sys.base_prefix:
        # Launch the real process so stopping it also closes its ports and log handles.
        executable = sys._base_executable
        child_env["__PYVENV_LAUNCHER__"] = sys.executable
    return subprocess.Popen([executable, *arguments], env=child_env, **options)


def main():
    root = Path(__file__).resolve().parent
    environment = root / ".venv"
    if Path(sys.prefix).resolve() != environment.resolve():
        python = environment / "Scripts" / "python.exe"
        if not python.is_file():
            print(f"项目虚拟环境未找到：{python}。请按 README 建立环境。", file=sys.stderr)
            return 1
        try:
            return subprocess.call([str(python), str(root / "start_demo.py"), *sys.argv[1:]], cwd=root)
        except KeyboardInterrupt:
            return 0

    from src.common.config import load_config

    cfg = load_config()
    ui = cfg["dashboard"]
    services = [
        ("云端 API", ["src.cloud.main", "--fixture"]),
        ("A 三车验收发布器", ["src.edge.c_fixture"]),
        ("Streamlit 看板", ["streamlit", "run", "ui/app.py", "--server.address", ui["host"],
                          "--server.port", str(ui["port"]), "--server.headless", "true"]),
    ]
    env = dict(os.environ)
    env.setdefault("EV_DB_PATH", "runs/c-fixture.sqlite3")
    workers = []
    try:
        for label, args in services:
            workers.append((label, start_python(["-m", *args], cwd=root, env=env)))
        print(f"看板 http://{ui['host']}:{ui['port']}，按 Ctrl+C 停止三个服务。", flush=True)
        while True:
            for label, worker in workers:
                if worker.poll() is not None:
                    print(f"{label}退出，退出码 {worker.returncode}。", file=sys.stderr)
                    return worker.returncode or 1
            sleep(0.25)
    except KeyboardInterrupt:
        return 0
    finally:
        for _, worker in reversed(workers):
            if worker.poll() is None:
                worker.terminate()
            worker.wait()


if __name__ == "__main__":
    raise SystemExit(main())
