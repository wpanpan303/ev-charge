"""标准库验收测试：数据因果顺序、审计守恒及错误数据处理。"""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

try:
    from src.data.normalize import normalize, strict_loads, parse_time
except ModuleNotFoundError:
    from normalize import normalize, strict_loads, parse_time


def session(sid="A", station="P1", start="2019-05-01T09:00:00Z", end="2019-05-01T11:00:00Z", inputs=None):
    return {
        "sessionID": sid, "stationID": station, "connectionTime": start,
        "disconnectTime": end, "doneChargingTime": "2019-05-01T10:00:00Z",
        "timezone": "America/Los_Angeles", "userID": "must-not-export",
        "kWhDelivered": 99.0, "userInputs": inputs,
    }


def request(at="2019-05-01T09:00:10Z", energy=5, depart="2019-05-01T10:30:00Z"):
    return {"modifiedAt": at, "kWhRequested": energy, "requestedDeparture": depart}


class NormalizeTests(unittest.TestCase):
    def test_causal_payload_and_input_immutable(self):
        source = session(inputs=[request()])
        original = deepcopy(source)
        result = normalize([source])
        self.assertEqual(source, original)
        self.assertEqual([e["event_type"] for e in result["events"]], ["PLUGIN", "USER_UPDATE", "UNPLUG"])
        text = json.dumps(result)
        self.assertNotIn("must-not-export", text)
        plugin = result["events"][0]
        for field in ("disconnectTime", "userInputs", "kWhDelivered", "doneChargingTime"):
            self.assertNotIn(field, json.dumps(plugin))

    def test_missing_request_keeps_occupancy(self):
        result = normalize([session()])
        self.assertEqual(len(result["events"]), 2)
        self.assertTrue(result["audit"][0]["accepted_for_events"])
        self.assertFalse(result["audit"][0]["eligible_for_main_cohort"])
        self.assertEqual(result["summary"]["sessions_without_user_inputs"], 1)

    def test_small_clock_skew_is_clamped_and_marked(self):
        result = normalize([session(inputs=[request(at="2019-05-01T08:59:59Z")])])
        first, update = result["events"][:2]
        self.assertEqual(first["event_type"], "PLUGIN")
        self.assertEqual(update["effective_at"], first["effective_at"])
        self.assertEqual(update["payload"]["original_modified_at"], "2019-05-01T08:59:59Z")
        self.assertIn("INPUT_TIME_CLAMPED_TO_CONNECTION", result["audit"][0]["quality_flags"])

    def test_large_clock_skew_rejects_only_input(self):
        result = normalize([session(inputs=[request(at="2019-05-01T08:59:00Z")])])
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual(result["summary"]["accepted_session_count"], 1)
        self.assertEqual(result["summary"]["valid_user_update_count"], 0)

    def test_zero_target_is_valid_update(self):
        inputs = [request(energy=5), request(at="2019-05-01T09:10:00Z", energy=0)]
        result = normalize([session(inputs=inputs)])
        self.assertEqual(result["summary"]["valid_user_update_count"], 2)
        self.assertEqual(result["audit"][0]["last_target_energy_kwh"], 0)
        self.assertEqual(result["selection"]["candidate_session_ids"], ["A"])
        self.assertTrue(result["audit"][0]["last_target_cancelled"])
        self.assertEqual(result["events"][2]["payload"]["target_energy_kwh"], 0)

    def test_update_at_disconnect_is_rejected(self):
        result = normalize([session(inputs=[request(at="2019-05-01T11:00:00Z")])])
        self.assertEqual(result["summary"]["valid_user_update_count"], 0)
        self.assertIn("INPUT_AT_OR_AFTER_DISCONNECT", result["audit"][0]["quality_flags"])

    def test_declared_deadline_in_past_is_not_discarded(self):
        result = normalize([session(inputs=[request(depart="2019-05-01T08:00:00Z")])])
        self.assertEqual(result["summary"]["valid_user_update_count"], 1)
        self.assertIn("DECLARED_DEPARTURE_NOT_IN_FUTURE", result["audit"][0]["quality_flags"])

    def test_touching_sessions_and_same_time_order(self):
        a = session()
        b = session(sid="B", start="2019-05-01T11:00:00Z", end="2019-05-01T12:00:00Z",
                    inputs=[request(at="2019-05-01T10:59:59Z", depart="2019-05-01T12:00:00Z")])
        result = normalize([a, b])
        self.assertEqual(result["summary"]["accepted_session_count"], 2)
        same_time = [e["event_type"] for e in result["events"] if e["effective_at"] == "2019-05-01T11:00:00Z"]
        self.assertEqual(same_time, ["UNPLUG", "PLUGIN", "USER_UPDATE"])

    def test_nested_and_chained_station_overlap(self):
        rows = [session(), session(sid="B", start="2019-05-01T09:30:00Z", end="2019-05-01T10:00:00Z"),
                session(sid="C", start="2019-05-01T10:30:00Z", end="2019-05-01T12:00:00Z")]
        result = normalize(rows)
        self.assertEqual(result["summary"]["excluded_record_count"], 3)
        self.assertTrue(all(a["exclusion_reason"] == "STATION_TIME_OVERLAP" for a in result["audit"]))

    def test_exact_duplicate_keeps_first_with_audit(self):
        row = session(inputs=[request()])
        result = normalize([row, deepcopy(row)])
        self.assertEqual(len(result["audit"]), 2)
        self.assertEqual(len(result["events"]), 3)
        self.assertEqual(result["audit"][1]["kept_source_record_index"], 0)
        self.assertEqual(result["audit"][1]["exclusion_reason"], "EXACT_DUPLICATE")

    def test_conflicting_duplicate_does_not_poison_other_station_session(self):
        a = session()
        conflict = session(end="2019-05-01T12:00:00Z")
        b = session(sid="B", start="2019-05-01T10:00:00Z", end="2019-05-01T11:00:00Z")
        result = normalize([a, conflict, b])
        self.assertEqual(result["summary"]["accepted_session_count"], 1)
        self.assertEqual(result["audit"][2]["exclusion_reason"], "")

    def test_invalid_session_time_is_audited(self):
        result = normalize([session(start="2019-05-01T09:00:00")])
        self.assertEqual(result["audit"][0]["exclusion_reason"], "INVALID_SESSION_TIME")
        self.assertEqual(result["events"], [])

    def test_historical_done_error_does_not_exclude(self):
        row = session()
        row["doneChargingTime"] = "2019-05-01T11:01:00Z"
        result = normalize([row])
        self.assertEqual(result["summary"]["accepted_session_count"], 1)
        self.assertIn("HISTORICAL_DONE_AFTER_DISCONNECT", result["audit"][0]["quality_flags"])

    def test_query_end_does_not_truncate_unplug(self):
        raw = {"_meta": {"start": "2019-05-01T09:00:00Z", "end": "2019-05-01T10:00:00Z"},
               "_items": [session()]}
        result = normalize(raw)
        self.assertEqual(result["events"][-1]["effective_at"], "2019-05-01T11:00:00Z")

    def test_incomplete_api_page_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize({"_meta": {"total": 25}, "_items": [session()]})
        with self.assertRaises(ValueError):
            normalize({"_links": {"next": {"href": "next-page"}}, "_items": [session()]})

    def test_invalid_numeric_json_and_boolean_request(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            with self.assertRaises(ValueError):
                strict_loads('{"value":' + value + '}')
        result = normalize([session(inputs=[request(energy=True), request(energy=-1)])])
        self.assertEqual(result["summary"]["valid_user_update_count"], 0)

    def test_deterministic_unique_events(self):
        raw = [session(inputs=[request(), request(at="2019-05-01T09:10:00Z", energy=5)])]
        a, b = normalize(raw), normalize(deepcopy(raw))
        self.assertEqual(a, b)
        self.assertEqual(len({e["event_id"] for e in a["events"]}), 4)
        self.assertEqual([e["sequence"] for e in a["events"]], [1, 2, 3, 4])

    def test_cli_rejects_manifest_collision_with_event_or_config(self):
        module = sys.modules[normalize.__module__]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            raw = folder / 'input.json'
            raw.write_text(json.dumps([session()]), encoding='utf-8')
            config = folder / 'base.yaml'
            config.write_text('site_id: caltech\n', encoding='utf-8')
            output = folder / 'processed'
            for manifest in (output/'events.jsonl', config):
                completed = subprocess.run([
                    sys.executable, module.__file__, '--input', str(raw), '--out', str(output),
                    '--manifest', str(manifest), '--config', str(config),
                ], capture_output=True)
                self.assertNotEqual(completed.returncode, 0)
                self.assertEqual(config.read_text(encoding='utf-8'), 'site_id: caltech\n')
                self.assertFalse((output/'events.jsonl').exists())

    def test_failed_commit_invalidates_previous_complete_manifest(self):
        module = sys.modules[normalize.__module__]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            raw = folder/'input.json'
            raw.write_text(json.dumps([session()]), encoding='utf-8')
            manifest = folder/'manifest.json'
            manifest.write_text('{"status":"complete"}', encoding='utf-8')
            output = folder/'processed'
            original_replace = Path.replace

            def fail_event_replace(path, target):
                if Path(target).name == 'events.jsonl':
                    raise OSError('injected write failure')
                return original_replace(path, target)

            argv = ['normalize', '--input', str(raw), '--out', str(output),
                    '--manifest', str(manifest)]
            with mock.patch.object(sys, 'argv', argv), mock.patch.object(Path, 'replace', fail_event_replace):
                with self.assertRaises(SystemExit):
                    module.main()
            self.assertEqual(json.loads(manifest.read_text(encoding='utf-8'))['status'], 'in_progress')

    def test_unsorted_clamped_updates_keep_original_modified_order(self):
        inputs = [request(at="2019-05-01T08:59:59Z", energy=8),
                  request(at="2019-05-01T08:59:55Z", energy=5)]
        result = normalize([session(inputs=inputs)])
        updates = [e for e in result["events"] if e["event_type"] == "USER_UPDATE"]
        self.assertEqual([e["payload"]["target_energy_kwh"] for e in updates], [5, 8])
        self.assertEqual([e["payload"]["source_input_index"] for e in updates], [1, 0])
        self.assertEqual(result["audit"][0]["last_target_energy_kwh"], 8)

    def test_equal_modified_time_uses_original_index(self):
        result = normalize([session(inputs=[request(energy=5), request(energy=8)])])
        self.assertEqual([e["payload"]["target_energy_kwh"] for e in result["events"]
                          if e["event_type"] == "USER_UPDATE"], [5, 8])

    def test_fractional_clamped_timestamps_sort_as_time_not_text(self):
        inputs = [request(at="2019-05-01T08:59:59.5Z", energy=8),
                  request(at="2019-05-01T08:59:59Z", energy=5)]
        updates = [e for e in normalize([session(inputs=inputs)])["events"] if e["event_type"] == "USER_UPDATE"]
        self.assertEqual([e["payload"]["target_energy_kwh"] for e in updates], [5, 8])

    def test_initial_zero_waits_until_positive_then_cancel_and_restart(self):
        inputs = [request(energy=0), request(at="2019-05-01T09:10:00Z", energy=5),
                  request(at="2019-05-01T09:20:00Z", energy=0),
                  request(at="2019-05-01T09:30:00Z", energy=8)]
        result = normalize([session(inputs=inputs)])
        audit = result["audit"][0]
        self.assertEqual(audit["valid_update_count"], 3)
        self.assertEqual(audit["waiting_for_request_seconds"], 600)
        self.assertEqual(audit["first_positive_request_utc"], "2019-05-01T09:10:00Z")
        self.assertFalse(audit["input_audit"][0]["accepted"])
        self.assertIn("INITIAL_ZERO_REQUEST_NOT_ACTIVATED", audit["quality_flags"])
        self.assertEqual(result["selection"]["candidate_session_ids"], ["A"])

    def test_only_zero_does_not_activate_and_wait_is_full_duration(self):
        result = normalize([session(inputs=[request(energy=0)])])
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual(result["audit"][0]["waiting_for_request_seconds"], 7200)
        self.assertEqual(result["selection"]["candidate_session_ids"], [])

    def test_local_date_uses_site_timezone_not_utc_or_china(self):
        row = session(start="2019-05-01T01:00:00Z", end="2019-05-01T02:00:00Z")
        result = normalize([row])
        self.assertEqual(result["audit"][0]["connection_local_date"], "2019-04-30")
        self.assertEqual(result["audit"][0]["site_timezone"], "America/Los_Angeles")

    def test_missing_and_invalid_timezone_are_audited(self):
        for value, reason in ((None, "MISSING_SITE_TIMEZONE"), ("Bogus/Nowhere", "INVALID_SITE_TIMEZONE")):
            row = session()
            row["timezone"] = value
            result = normalize([row])
            self.assertEqual(result["audit"][0]["exclusion_reason"], reason)
            self.assertEqual(result["events"], [])

    def test_dst_elapsed_duration_still_uses_utc(self):
        row = session(start="2019-03-10T09:30:00Z", end="2019-03-10T10:30:00Z")
        result = normalize([row])
        self.assertEqual(result["audit"][0]["connection_local_date"], "2019-03-10")
        self.assertEqual(result["audit"][0]["waiting_for_request_seconds"], 3600)

    def test_history_is_preserved_only_in_offline_output(self):
        row = session(inputs=[request()])
        row["chargingCurrent"] = {"timestamps": ["2019-05-01T09:10:00Z"], "values": [30]}
        row["pilotSignal"] = {"timestamps": ["2019-05-01T09:10:00Z"], "values": [32]}
        result = normalize([row])
        self.assertEqual(result["history"][0]["historical_delivered_energy_kwh"], 99)
        self.assertEqual(result["history"][0]["historical_charging_current"]["values"], [30])
        events = json.dumps(result["events"])
        for name in ("kWhDelivered", "doneChargingTime", "chargingCurrent", "pilotSignal", "historical_delivered_energy_kwh"):
            self.assertNotIn(name, events)


if __name__ == "__main__":
    unittest.main()
