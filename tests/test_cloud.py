import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZipFile

import requests
import yaml
from paho.mqtt import publish

from start_demo import start_python
from src.cloud.main import Cloud
from src.cloud.scheduling import build_plan, scheduler
from src.common.config import load_config
from src.edge.c_fixture import fixture_engine
from src.experiments.run import replay_fixture, SCENARIOS


def isolated_config(directory):
    cfg = load_config()
    return dict(cfg, paths=dict(cfg["paths"], database=Path(directory) / "cloud.sqlite3",
                                edge_log_dir=Path(directory) / "journal"))


class CloudTests(unittest.TestCase):
    def test_b_strategy_adapter_receives_public_snapshot_and_emits_a_plan(self):
        config = load_config()
        model, _ = fixture_engine(config, "contract")
        snapshot = model.start()
        implementation = Mock(return_value={})
        with patch("src.algorithms.schedule", implementation):
            plan = build_plan(snapshot, scheduler("edf"))
        implementation.assert_called_once_with("edf", snapshot)
        self.assertEqual(plan.snapshot_seq, snapshot.snapshot_seq)
        self.assertEqual(model.apply_validated_plan(plan)["command_id"], plan.command_id)

    def test_a_reports_preserve_versions_and_ignore_late_or_private_input(self):
        with TemporaryDirectory() as directory:
            config = isolated_config(directory)
            cloud = Cloud(config, fixture=True)
            cloud.bus = Mock()
            cloud.store.open()
            try:
                model, _ = fixture_engine(config, "test")
                snap = model.start()
                empty = model.execution_report()
                report = model.apply_validated_plan(build_plan(snap, scheduler("fixture_share")))
                cloud.handle("telemetry", snap.to_dict())
                cloud.handle("telemetry", snap.to_dict())
                commands = cloud.store.read("test", "command")
                self.assertEqual(len(commands), 1)
                cloud.handle("telemetry", report)
                cloud.handle("telemetry", dict(report, execution_seq=3, future_events=[]))
                cloud.handle("telemetry", empty)
                cloud.handle("telemetry", report)
                self.assertEqual([r["execution_seq"] for r in cloud.store.read("test", "execution")], [1, 2])
                self.assertEqual(cloud.state("test")["execution"], report)
                model.advance_to(model.next_decision_time())
                newer = model.snapshot()
                cloud.handle("telemetry", {"kind": "snapshot", "payload": newer.to_dict(), "history": True})
                self.assertEqual(len(cloud.store.read("test", "command")), 1)
                cloud.handle("telemetry", snap.to_dict())
                self.assertEqual(len(cloud.store.read("test", "command")), 1)
                cloud.handle("telemetry", newer.to_dict())
                self.assertEqual(len(cloud.store.read("test", "command")), 2)
                self.assertTrue(cloud.state("test")["stale"])
                self.assertEqual(cloud.store.journal_record("test", 3), 0)
                self.assertEqual(cloud.store.journal_record("test", 1), 1)
                self.assertEqual(cloud.store.journal_record("test", 2), 3)
            finally:
                cloud.store.close()
                cloud.worker.shutdown()

    def test_fixture_batch_uses_a_physics_and_is_repeatable(self):
        config = dict(load_config(), strategy="fixture_share", capacity_kw=6.0)
        first = replay_fixture(config, "first")
        second = replay_fixture(config, "second")
        self.assertEqual(first["metrics"], second["metrics"])
        self.assertLessEqual(first["metrics"]["peak_kw"], 6.0)
        cut = replay_fixture(dict(config, scenario_parameters=SCENARIOS["cloud_cut_edf"]), "cut")
        stopped = replay_fixture(dict(config, scenario_parameters=SCENARIOS["cloud_cut_stop"]), "stop")
        self.assertGreaterEqual(cut["metrics"]["served_kwh"], stopped["metrics"]["served_kwh"])
        self.assertIn("FALLBACK", [row["mode"] for row in cut["records"]["event"]])
        drop = replay_fixture(dict(config, scenario_parameters=SCENARIOS["capacity_drop"]), "drop")
        self.assertTrue(all(row["site_power_kw"] <= row["capacity_kw"] for row in drop["records"]["execution"]))

    def test_mqtt_http_dashboard_and_export(self):
        if os.getenv("EV_TEST_MQTT") != "1":
            self.skipTest("Set EV_TEST_MQTT=1 to run the real Mosquitto suite")
        broker = os.getenv("MOSQUITTO_EXE") or shutil.which("mosquitto")
        if not broker:
            self.fail("Set MOSQUITTO_EXE to a local Mosquitto executable")
        with TemporaryDirectory() as directory:
            self.exercise_broker(broker, Path(directory))

    def exercise_broker(self, broker, folder):
        def await_value(function, timeout=15):
            deadline = monotonic() + timeout
            while monotonic() < deadline:
                try:
                    value = function()
                    if value:
                        return value
                except requests.ConnectionError:
                    pass
                sleep(0.08)
            self.fail("Timed out waiting for expected MQTT/HTTP state")

        with socket.socket() as mqtt_socket, socket.socket() as api_socket:
            for item in (mqtt_socket, api_socket):
                item.bind(("127.0.0.1", 0))
            mqtt_port = mqtt_socket.getsockname()[1]
            api_port = api_socket.getsockname()[1]
        config = load_config()
        broker_file = folder / "mosquitto.conf"
        broker_file.write_text(f"listener {mqtt_port} 127.0.0.1\nallow_anonymous true\npersistence false\n")
        config_file = folder / "base.yaml"
        config_data = yaml.safe_load(config["config_file"].read_text(encoding="utf-8-sig"))
        config_data["paths"]["edge_log_dir"] = str(folder / "journal")
        config_file.write_text(yaml.safe_dump(config_data), encoding="utf-8")
        env = dict(os.environ, EV_MQTT_PORT=str(mqtt_port), EV_API_PORT=str(api_port),
                   EV_DB_PATH=str(folder / "cloud.sqlite3"), PYTHONUTF8="1")
        base = f"http://127.0.0.1:{api_port}"
        children = []

        def start(name, args, *, python=False):
            with (folder / f"{name}.log").open("wb") as log:
                launch = start_python if python else subprocess.Popen
                children.append(launch(args, stdout=log, stderr=subprocess.STDOUT, env=env))

        def get(path, **query):
            response = requests.get(base + path, params=query, timeout=3)
            response.raise_for_status()
            return response.json()

        def control(path, run_id=None, request_id=None, **params):
            body = dict(run_id=run_id, request_id=request_id or uuid4().hex, **params)

            def confirmed():
                response = requests.post(base + path, json=body, timeout=3)
                response.raise_for_status()
                return response.json() if response.status_code == 200 else None

            result = await_value(confirmed)
            self.assertEqual(result["status"], "confirmed", result)
            return result["run_id"]

        try:
            start("broker", [broker, "-c", str(broker_file)])
            start("cloud", ["-m", "src.cloud.main", "--config", str(config_file), "--fixture"], python=True)
            start("edge", ["-m", "src.edge.c_fixture", "--config", str(config_file), "--step-wall", "0.35"],
                  python=True)
            health = await_value(lambda: (value if (value := get("/health"))["edge"] else None))
            self.assertTrue(health["strategy_available"])
            self.assertTrue(health["solver_available"])
            request_id = uuid4().hex
            run_id = control("/runs/start", request_id=request_id)
            self.assertEqual(control("/runs/start", request_id=request_id), run_id)
            await_value(lambda: any(row["site_power_kw"] > 0 for row in get("/series", run_id=run_id)))
            control("/runs/pause", run_id)
            stopped = get("/state", run_id=run_id)["execution"]["sim_time_utc"]
            sleep(0.5)
            self.assertEqual(stopped, get("/state", run_id=run_id)["execution"]["sim_time_utc"])
            control("/site/capacity", run_id, capacity_kw=2)
            old_id = uuid4().hex
            publish.single(config["mqtt"]["topics"]["command"], json.dumps({
                "run_id": run_id, "schema_version": 1, "snapshot_seq": 1, "plan_version": 1, "command_id": old_id,
                "valid_from_sim": "2019-05-01T00:00:00Z", "expires_at_sim": "2019-05-01T00:05:00Z", "power_kw": {},
            }), qos=1, hostname="127.0.0.1", port=mqtt_port)
            rejected = await_value(lambda: next((a for a in get("/events", run_id=run_id)["acks"]
                                                 if a["command_id"] == old_id), None))
            self.assertFalse(rejected["accepted"])
            control("/site/cloud-link", run_id, duration_sim_seconds=600)
            control("/runs/pause?resume=true", run_id)

            def recovered():
                modes = [e["mode"] for e in get("/events", run_id=run_id)["events"] if e["event_type"] == "mode"]
                return modes[-3:] == ["FALLBACK", "RESYNC", "CLOUD"]

            await_value(recovered)
            import streamlit.testing.v1 as streamlit_testing
            with patch.dict(os.environ, {"EV_API_PORT": str(api_port)}):
                page = streamlit_testing.AppTest.from_file(config["project_root"] / "ui/app.py").run(timeout=12)
            self.assertFalse(page.exception)
            # 新架构：左侧三层九页，默认落地页是「总览大屏」；页头不用 st.title。
            self.assertEqual([heading.value for heading in page.subheader], ["总览大屏"])
            self.assertEqual([button.label for button in page.button][:3], ["开始运行", "暂停", "结束"])
            self.assertEqual(page.title, [])
            control("/runs/finish", run_id)
            journal = folder / "journal" / f"run_{run_id}.jsonl"
            await_value(lambda: get("/state", run_id=run_id)["journal_through_seq"]
                        == len(journal.read_text(encoding="utf-8").splitlines()))
            reports = get("/series", run_id=run_id)
            self.assertEqual(len({row["execution_seq"] for row in reports}), len(reports))
            self.assertTrue(any(row["capacity_kw"] == 2 and 0 < row["site_power_kw"] <= 2 for row in reports))
            compact = get("/series", run_id=run_id, compact="true")
            self.assertEqual(compact, [dict(
                {key: row[key] for key in ("run_id", "execution_seq", "sim_time_utc", "site_power_kw", "capacity_kw")},
                vehicles=[{"session_id": vehicle["session_id"]} for vehicle in row["vehicles"]],
            ) for row in reports])
            rows = get("/database/tables/records", run_id=run_id, kind="execution", limit=2)
            self.assertEqual(rows["total"], len(reports))
            self.assertEqual([row["seq"] for row in rows["rows"]],
                             [row["execution_seq"] for row in reports[-2:]][::-1])
            self.assertEqual(rows["rows"][0]["vehicle_count"], len(reports[-1]["vehicles"]))
            self.assertNotIn("payload", rows["columns"])
            second = get("/database/tables/records", run_id=run_id, kind="execution", limit=2, page=2)
            self.assertEqual(second["page"], 2)
            self.assertLess(second["rows"][0]["seq"], rows["rows"][-1]["seq"])
            controls = get("/database/tables/controls", run_id=run_id)
            self.assertTrue(any(row["action"] == "finish" and row["status"] == "confirmed" for row in controls["rows"]))
            full_logs = get("/events", run_id=run_id)
            self.assertEqual(get("/events", run_id=run_id, limit=2),
                             {key: rows[-2:] for key, rows in full_logs.items()})
            response = requests.get(base + f"/runs/{run_id}/export", timeout=15)
            response.raise_for_status()
            with ZipFile(io.BytesIO(response.content)) as bundle:
                self.assertEqual(json.loads(bundle.read("manifest.json"))["data_mode"], "fixture")
                self.assertEqual(len(bundle.read("execution_reports.jsonl").splitlines()), len(reports))
                self.assertIn("figures/power.html", bundle.namelist())
        except Exception:
            for log in folder.glob("*.log"):
                print(log.name, log.read_text(encoding="utf-8", errors="replace")[-5000:])
            raise
        finally:
            for process in reversed(children):
                if process.poll() is None:
                    process.terminate()
                process.wait(timeout=10)
