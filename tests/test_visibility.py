"""第5章因果隔离测试。策略探针只用公开对象，不代表已实现正式调度算法。"""
from copy import deepcopy
from dataclasses import FrozenInstanceError
import json
import unittest

from src.common.schemas import PublicSnapshot
from src.data.normalize import normalize
from src.data.visibility import PrivateEventStream
from test_normalize import request, session


def stream(rows=None, *, events=None):
    return PrivateEventStream(events if events is not None else normalize(rows)["events"],
                              run_id="test", capacity_kw=6, max_vehicle_power_kw=6)


def probe_command(snapshot):
    """只用当前快照的确定性分配探针，用于验证输入隔离，不是项目EDF。"""
    available = snapshot.capacity_kw
    plan = {}
    for v in snapshot.vehicles:
        power = 0.0 if v.state in {"WAITING", "TARGET_MET"} else min(available, v.max_power_kw)
        plan[v.session_id] = power
        available -= power
    return plan


class VisibilityTests(unittest.TestCase):
    def test_waiting_request_update_and_unplug_are_released_at_time(self):
        s = stream([session(inputs=[request(at="2019-05-01T09:10:00Z")])])
        s.advance_to("2019-05-01T08:59:59Z")
        self.assertEqual(s.snapshot().vehicles, ())
        s.advance_to("2019-05-01T09:00:00Z")
        v = s.snapshot().vehicles[0]
        self.assertEqual((v.state, v.target_energy_kwh, v.requested_departure_utc), ("WAITING", None, None))
        self.assertEqual(probe_command(s.snapshot()), {"A": 0})
        s.advance_to("2019-05-01T09:10:00Z")
        self.assertEqual(s.snapshot().vehicles[0].target_energy_kwh, 5)
        s.advance_to("2019-05-01T11:00:00Z")
        self.assertEqual(s.snapshot().vehicles, ())

    def test_future_truth_changes_do_not_change_earlier_snapshots_or_commands(self):
        a = session(inputs=[request(), request(at="2019-05-01T10:00:00Z", energy=8)])
        b = deepcopy(a)
        b["disconnectTime"] = "2019-05-01T12:00:00Z"
        b["userInputs"][1]["kWhRequested"] = 20
        b["userInputs"][1]["requestedDeparture"] = "2019-05-01T12:00:00Z"
        b["kWhDelivered"] = 700
        b["doneChargingTime"] = "2019-05-01T11:50:00Z"
        b["chargingCurrent"] = {"future_secret": [999]}
        b["unknown_nested_truth"] = {"disconnectTime": "never expose"}
        left, right = stream([a]), stream([b])
        for time in ("2019-05-01T09:00:00Z", "2019-05-01T09:00:10Z", "2019-05-01T09:59:59Z"):
            left.advance_to(time)
            right.advance_to(time)
            x, y = left.snapshot(), right.snapshot()
            self.assertEqual(x.to_dict(), y.to_dict())
            self.assertEqual(probe_command(x), probe_command(y))
        left.advance_to("2019-05-01T10:00:00Z")
        right.advance_to("2019-05-01T10:00:00Z")
        self.assertEqual(left.snapshot().vehicles[0].target_energy_kwh, 8)
        self.assertEqual(right.snapshot().vehicles[0].target_energy_kwh, 20)
        left.advance_to("2019-05-01T11:00:00Z")
        right.advance_to("2019-05-01T11:00:00Z")
        self.assertEqual(len(left.snapshot().vehicles), 0)
        self.assertEqual(len(right.snapshot().vehicles), 1)

    def test_public_object_has_no_private_fields_and_history_is_not_delivery(self):
        s = stream([session(inputs=[request()])])
        s.advance_to("2019-05-01T09:01:00Z")
        public = s.snapshot().to_dict()
        self.assertEqual(public["vehicles"][0]["delivered_energy_kwh"], 0)
        for name in ("disconnectTime", "disconnect_time", "kWhDelivered", "doneChargingTime", "chargingCurrent",
                     "pilotSignal", "userInputs", "userID", "source_record_index", "source_input_index",
                     "eligible_for_main_cohort", "private_events", "next_event", "quality_flags"):
            self.assertNotIn(name, json.dumps(public))

    def test_delivery_is_model_increment_and_target_updates_replace(self):
        s = stream([session(inputs=[request(energy=5), request(at="2019-05-01T09:10:00Z", energy=8),
                                     request(at="2019-05-01T09:20:00Z", energy=2)])])
        s.advance_to("2019-05-01T09:01:00Z")
        s.record_delivery("A", 3)
        s.advance_to("2019-05-01T09:10:00Z")
        v = s.snapshot().vehicles[0]
        self.assertEqual((v.target_energy_kwh, v.delivered_energy_kwh), (8, 3))
        s.advance_to("2019-05-01T09:20:00Z")
        v = s.snapshot().vehicles[0]
        self.assertEqual((v.target_energy_kwh, v.delivered_energy_kwh, v.state), (2, 3, "TARGET_MET"))
        with self.assertRaises(ValueError):
            s.record_delivery("A", 1)

    def test_first_zero_waits_later_zero_cancels_and_positive_restarts(self):
        s = stream([session(inputs=[request(energy=0), request(at="2019-05-01T09:10:00Z", energy=5),
                                     request(at="2019-05-01T09:20:00Z", energy=0),
                                     request(at="2019-05-01T09:30:00Z", energy=8)])])
        for time, state in (("09:01:00", "WAITING"), ("09:10:00", "QUEUED"),
                            ("09:20:00", "TARGET_MET"), ("09:30:00", "QUEUED")):
            s.advance_to(f"2019-05-01T{time}Z")
            self.assertEqual(s.snapshot().vehicles[0].state, state)

    def test_expired_declared_deadline_kept_and_midnight_does_not_reset(self):
        row = session(start="2019-05-01T23:00:00Z", end="2019-05-02T02:00:00Z",
                      inputs=[request(at="2019-05-01T23:00:10Z", depart="2019-05-01T23:30:00Z")])
        s = stream([row])
        s.advance_to("2019-05-01T23:10:00Z")
        s.record_delivery("A", 1)
        s.advance_to("2019-05-02T00:10:00Z")
        v = s.snapshot().vehicles[0]
        self.assertEqual(v.delivered_energy_kwh, 1)
        self.assertEqual(v.requested_departure_utc, "2019-05-01T23:30:00Z")
        self.assertEqual(v.state, "QUEUED")

    def test_same_time_reuses_port_after_unplug_then_updates(self):
        rows = [session(), session(sid="B", start="2019-05-01T11:00:00Z", end="2019-05-01T12:00:00Z",
                                   inputs=[request(at="2019-05-01T11:00:00Z", energy=2)])]
        s = stream(rows)
        s.advance_to("2019-05-01T11:00:00Z")
        v = s.snapshot().vehicles
        self.assertEqual([(x.session_id, x.target_energy_kwh) for x in v], [("B", 2)])

    def test_public_schema_rejects_unknown_fields_at_both_levels(self):
        s = stream([session(inputs=[request()])])
        s.advance_to("2019-05-01T09:01:00Z")
        original = s.snapshot().to_dict()
        self.assertEqual(PublicSnapshot.from_dict(original).to_dict(), original)
        for container in ("root", "vehicle"):
            value = deepcopy(original)
            target = value if container == "root" else value["vehicles"][0]
            target["future_disconnect"] = "2019-05-01T11:00:00Z"
            with self.assertRaises(ValueError):
                PublicSnapshot.from_dict(value)

    def test_public_objects_are_immutable_and_export_is_independent(self):
        events = normalize([session(inputs=[request()])])["events"]
        s = stream(events=events)
        events[1]["payload"]["target_energy_kwh"] = 900
        s.advance_to("2019-05-01T09:01:00Z")
        snap = s.snapshot()
        with self.assertRaises(FrozenInstanceError):
            snap.vehicles[0].target_energy_kwh = 123
        copy = snap.to_dict()
        copy["vehicles"][0]["target_energy_kwh"] = 800
        self.assertEqual(s.snapshot().vehicles[0].target_energy_kwh, 5)

    def test_invalid_clock_delivery_capacity_and_schema_values(self):
        s = stream([session(inputs=[request()])])
        with self.assertRaises(ValueError):
            s.snapshot()
        s.advance_to("2019-05-01T09:00:00Z")
        with self.assertRaises(ValueError):
            s.record_delivery("A", 1)
        s.advance_to("2019-05-01T09:01:00Z")
        for action in (lambda: s.advance_to("2019-05-01T09:00:00Z"),
                       lambda: s.record_delivery("A", -1), lambda: s.record_delivery("A", 6),
                       lambda: s.record_delivery("missing", 1), lambda: s.set_capacity(float("nan"))):
            with self.assertRaises(ValueError):
                action()
        original = s.snapshot().to_dict()
        for key, bad in (("capacity_kw", -1), ("capacity_kw", True), ("snapshot_seq", 0),
                         ("sim_time_utc", "2019-05-01T09:01:00"), ("schema_version", 2)):
            value = deepcopy(original)
            value[key] = bad
            with self.assertRaises(ValueError):
                PublicSnapshot.from_dict(value)
        s.set_capacity(0)
        self.assertEqual(s.snapshot().capacity_kw, 0)

    def test_private_payload_cannot_smuggle_unknown_fields(self):
        events = normalize([session(inputs=[request()])])["events"]
        events[0]["payload"]["private_events"] = [{"future_secret": "blocked"}]
        with self.assertRaises(ValueError):
            stream(events=events)


if __name__ == "__main__":
    unittest.main()
