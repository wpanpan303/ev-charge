"""A遥测边界和网络失败路径；Fake只模拟传输，不连接真实broker。"""
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.edge import telemetry


class FakeSocket:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class FakeInfo:
    def __init__(self, rc=0):
        self.rc, self.mid, self.done = rc, 41, False

    def is_published(self):
        return self.done


class FakeClient:
    def __init__(self, *, connect_error=False, reject=False, stall_connect=False,
                 stall_send=False, publish_rc=0):
        self.connect_error, self.reject = connect_error, reject
        self.stall_connect, self.stall_send = stall_connect, stall_send
        self.publish_rc = publish_rc
        self.sock = FakeSocket()
        self.connected_callback = False
        self.disconnect_calls = 0
        self.published = []
        self.info = None

    def connect(self, host, port, keepalive):
        self.connection_args = (host, port, keepalive)
        if self.connect_error:
            raise OSError("connection refused")
        return 0

    def loop(self, timeout):
        if not self.stall_connect and not self.connected_callback:
            self.connected_callback = True
            self.on_connect(self, None, None, 128 if self.reject else 0, None)
        if self.info is not None and not self.stall_send:
            self.info.done = True
        return 0

    def publish(self, topic, payload, qos, retain):
        self.published.append((topic, payload, qos, retain))
        self.info = FakeInfo(self.publish_rc)
        return self.info

    def disconnect(self):
        self.disconnect_calls += 1
        self.sock.close()
        self.on_disconnect(self, None, None, 0, None)
        return 0

    def socket(self):
        return None if self.sock.closed else self.sock


def mqtt_config(qos=0):
    return {"mqtt": {"host": "127.0.0.1", "port": 1884, "keepalive_seconds": 60,
                     "telemetry_qos": qos, "topics": {"telemetry": "ev/site/telemetry"}}}


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.reports = telemetry._fixture_reports()

    def publisher(self, client, *, qos=0, timeout=0.01, topic=None):
        return telemetry.DeviceTelemetryPublisher(mqtt_config(qos), client_factory=lambda: client,
                                                  timeout_wall_seconds=timeout, topic=topic)

    def test_actual_engine_reports_roundtrip_without_schema_changes(self):
        for report in self.reports:
            payload = telemetry.encode_execution_report(report)
            self.assertEqual(json.loads(payload), report)
        self.assertEqual(self.reports[0]["snapshot_seq"], self.reports[1]["snapshot_seq"])
        self.assertLess(self.reports[0]["execution_seq"], self.reports[1]["execution_seq"])
        self.assertGreater(self.reports[1]["site_power_kw"], 0)

    def test_private_fields_are_rejected_at_every_container_boundary(self):
        examples = []
        for location in ("top", "snapshot", "vehicle", "snapshot_vehicle"):
            report = deepcopy(self.reports[1])
            container = {"top": report, "snapshot": report["public_snapshot"],
                         "vehicle": report["vehicles"][0],
                         "snapshot_vehicle": report["public_snapshot"]["vehicles"][0]}[location]
            container["actual_future_unplug"] = "must-never-be-sent"
            examples.append(report)
        for report in examples:
            with self.subTest(report_location=examples.index(report)), self.assertRaises(ValueError):
                telemetry.encode_execution_report(report)

    def test_invalid_reports_fail_before_any_network_send(self):
        client = FakeClient()
        publisher = self.publisher(client)
        publisher.connect()
        mutations = [("run_id", "wrong-run"), ("snapshot_seq", True), ("execution_seq", 0),
                     ("site_power_kw", float("nan")), ("sim_time_utc", "2019-05-01T09:00:00"),
                     ("vehicles", [])]
        for key, value in mutations:
            report = deepcopy(self.reports[1])
            report[key] = value
            with self.subTest(field=key), self.assertRaises(ValueError):
                publisher.publish_report(report)
        self.assertEqual(client.published, [])
        publisher.close()

    def test_vehicle_power_state_and_station_mismatches_are_rejected(self):
        for field, value in (("actual_power_kw", float("inf")), ("state", "QUEUED"),
                             ("station_id", "wrong-station"), ("excess_delivered_kwh", 2.0)):
            report = deepcopy(self.reports[1])
            report["vehicles"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                telemetry.encode_execution_report(report)

    def test_configured_qos_and_no_retain_with_correct_delivery_claim(self):
        for qos in (0, 1):
            client = FakeClient()
            with self.subTest(qos=qos), self.publisher(client, qos=qos) as publisher:
                result = publisher.publish_report(self.reports[1])
            topic, payload, sent_qos, retain = client.published[0]
            self.assertEqual((topic, sent_qos, retain), ("ev/site/telemetry", qos, False))
            self.assertEqual(json.loads(payload), self.reports[1])
            self.assertFalse(result["cloud_persisted"])
            self.assertEqual(result["delivery"], "socket_write_completed" if qos == 0 else "broker_acknowledged")
            self.assertEqual(client.connection_args, ("127.0.0.1", 1884, 60))
            self.assertEqual(client.disconnect_calls, 1)
            self.assertTrue(client.sock.closed)

    def test_connection_refusal_rejection_and_timeout_clean_up(self):
        for settings, expected in (({"connect_error": True}, OSError), ({"reject": True}, RuntimeError),
                                   ({"stall_connect": True}, TimeoutError)):
            client = FakeClient(**settings)
            publisher = self.publisher(client, timeout=0.001)
            with self.subTest(settings=settings), self.assertRaises(expected):
                publisher.connect()
            self.assertEqual(client.disconnect_calls, 1)
            self.assertTrue(client.sock.closed)
            self.assertEqual(client.published, [])
            with self.assertRaises(RuntimeError):
                publisher.publish_report(self.reports[1])

    def test_publish_failure_and_timeout_close_without_retrying(self):
        for settings, expected in (({"publish_rc": 4}, RuntimeError), ({"stall_send": True}, TimeoutError)):
            client = FakeClient(**settings)
            publisher = self.publisher(client, timeout=0.001)
            publisher.connect()
            with self.subTest(settings=settings), self.assertRaises(expected):
                publisher.publish_report(self.reports[1])
            self.assertEqual(len(client.published), 1)
            self.assertTrue(client.sock.closed)
            publisher.close()
            self.assertEqual(client.disconnect_calls, 1)

    def test_explicit_connect_required_and_closed_instance_cannot_reconnect(self):
        client = FakeClient()
        publisher = self.publisher(client)
        with self.assertRaises(RuntimeError):
            publisher.publish_report(self.reports[1])
        publisher.close()
        with self.assertRaises(RuntimeError):
            publisher.connect()
        self.assertEqual(client.published, [])

    def test_check_topic_is_isolated_and_other_topics_cannot_be_overridden(self):
        client = FakeClient()
        topic = "ev/site/telemetry/a_check/" + "a" * 32
        with self.publisher(client, topic=topic) as publisher:
            publisher.publish_report(self.reports[1])
        self.assertEqual(client.published[0][0], topic)
        for invalid in ("ev/site/command", "ev/site/telemetry/#", "ev/site/telemetry/a_check/arbitrary"):
            with self.subTest(topic=invalid), self.assertRaises(ValueError):
                self.publisher(FakeClient(), topic=invalid)

    def test_missing_broker_records_failure_instead_of_passing(self):
        with tempfile.TemporaryDirectory() as folder:
            config = mqtt_config()
            config["paths"] = {"runs_dir": Path(folder)}
            with patch.object(telemetry, "load_config", return_value=config), \
                    patch.object(telemetry, "loopback_check", side_effect=OSError("connection refused")), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(telemetry.main(["--loopback-check"]), 1)
            result = json.loads((Path(folder) / "A_report/mqtt_check.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "failed")


if __name__ == "__main__":
    unittest.main()
