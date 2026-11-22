"""Refresh A's real-data evidence, MQTT loopback check, and offline report."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from html import escape
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.common.broker import write_broker_config
from src.common.config import load_config


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _command(*args: str) -> None:
    subprocess.run([sys.executable, '-B', '-X', 'utf8', *args], cwd=ROOT, check=True)


def _mqtt_check(config: dict, report_dir: Path) -> None:
    mqtt = config['mqtt']
    process = None
    log = None
    try:
        if not _port_open(mqtt['host'], mqtt['port']):
            executable = config['paths']['mosquitto_dir'] / 'mosquitto.exe'
            if not executable.is_file():
                raise RuntimeError('Missing local Mosquitto; use --skip-mqtt for the offline report.')
            runtime = write_broker_config(config)
            log = (report_dir / 'broker_check.log').open('w', encoding='utf-8')
            process = subprocess.Popen([str(executable), '-c', str(runtime)], cwd=ROOT,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            deadline = time.monotonic() + 5
            while not _port_open(mqtt['host'], mqtt['port']):
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('Local broker could not start; inspect runs/A_report/broker_check.log.')
                time.sleep(0.1)
        _command('-m', 'src.edge.telemetry', '--loopback-check')
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if log is not None:
            log.close()


def main() -> int:
    parser = argparse.ArgumentParser(description='Prepare A evidence from the existing real JSON; no download or dataset replacement.')
    parser.add_argument('--skip-mqtt', action='store_true', help='Create the offline report without a broker check.')
    args = parser.parse_args()
    config = load_config()
    report_dir = config['paths']['runs_dir'] / 'A_report'
    report_dir.mkdir(parents=True, exist_ok=True)
    result_file = report_dir / 'preparation.json'
    protected = [config['paths']['raw_data'], config['config_file'], config['data_config_file'], ROOT / 'requirements-lock.txt']
    state = {'status': 'in_progress', 'started_at_utc': datetime.now(timezone.utc).isoformat(),
             'source_mode': 'existing_real_historical_sample', 'mqtt_requested': not args.skip_mqtt}
    before = {}
    try:
        before = {str(path): _sha(path) for path in protected}
        result_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        (report_dir / 'A_progress.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>A报告准备中</title><body><h1>A报告正在重新验收</h1><p>请等待命令完成；本页不代表通过状态。</p></body></html>', encoding='utf-8')
        print('[1/4] Clean and audit the existing real JSON.', flush=True)
        _command('-m', 'src.data.normalize', '--audit')
        print('[2/4] Verify the device model, real replay, and all unit tests.', flush=True)
        _command('-m', 'src.edge.check_model', '--check')
        if args.skip_mqtt:
            print('[3/4] MQTT check skipped explicitly; no network success is claimed.', flush=True)
            mqtt_report = {'status': 'skipped', 'checked_at_utc': datetime.now(timezone.utc).isoformat(),
                           'scope': 'explicitly_skipped_in_current_preparation'}
            (report_dir / 'mqtt_check.json').write_text(json.dumps(mqtt_report, indent=2), encoding='utf-8')
        else:
            print('[3/4] Verify A telemetry through a local broker and an independent subscriber.', flush=True)
            _mqtt_check(config, report_dir)
        if any(_sha(path) != before[str(path)] for path in protected):
            raise RuntimeError('Protected raw data/configuration/dependency lock changed.')
        print('[4/4] Render the offline evidence page.', flush=True)
        _command('-m', 'scripts.render_A_report')
        state.update(status='passed', finished_at_utc=datetime.now(timezone.utc).isoformat(),
                     protected_files_unchanged=True, report=str(report_dir / 'A_progress.html'))
        result_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(state, ensure_ascii=False, indent=2), flush=True)
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        state.update(status='failed', finished_at_utc=datetime.now(timezone.utc).isoformat(), error=str(exc))
        result_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        (report_dir / 'A_progress.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>A验收失败</title><body><h1>A本次准备未通过</h1><p>' + escape(str(exc)) + '</p><p>请处理报错并重新运行，本页不代表通过状态。</p></body></html>', encoding='utf-8')
        print('A preparation failed: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
