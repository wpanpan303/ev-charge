"""A设备引擎验收：真实持续时间、截止截断、唯一时钟和无未来输入。"""
from copy import deepcopy
from datetime import timedelta
import json
import unittest

from src.common.control import PowerPlan
from src.common.schemas import PublicSnapshot
from src.data.normalize import normalize, parse_time, utc
from src.edge.engine import SimulationEngine
from test_normalize import request, session


def engine(rows=None, **kwargs):
    return SimulationEngine(normalize(rows or [session(inputs=[request(at="2019-05-01T09:00:00Z", energy=10)])])["events"],
                            run_id=kwargs.pop("run_id", "model-test"), capacity_kw=kwargs.pop("capacity_kw", 6),
                            max_vehicle_power_kw=kwargs.pop("max_vehicle_power_kw", 6), **kwargs)


def power_probe(snapshot):
    # 仅供物理模型验收的功率信号，非B的正式EDF/均分策略。
    budget = snapshot.capacity_kw
    result = {}
    for vehicle in snapshot.vehicles:
        eligible = vehicle.target_energy_kwh is not None and vehicle.target_energy_kwh > vehicle.delivered_energy_kwh
        power = min(vehicle.max_power_kw, budget) if eligible else 0.0
        result[vehicle.session_id] = power
        budget -= power
    return result


def plan_for(model, powers, **kwargs):
    now = parse_time(model.sim_time_utc)
    values = dict(run_id="model-test", command_id="manual-1", snapshot_seq=model.snapshot().snapshot_seq,
                  plan_version=1, valid_from_sim=utc(now), expires_at_sim=utc(now + timedelta(minutes=5)), power_kw=powers)
    values.update(kwargs)
    return PowerPlan(**values)


class EngineTests(unittest.TestCase):
    def test_snapshot_reads_are_cached_and_do_not_change_sequence(self):
        model = engine()
        first = model.start()
        for _ in range(5):
            self.assertIs(model.snapshot(), first)
            self.assertEqual(model.execution_report()["snapshot_seq"], 1)
        model.advance_to(model.sim_time_utc)
        self.assertIs(model.snapshot(), first)
        model.advance_to("2019-05-01T09:05:00Z")
        self.assertEqual(model.snapshot().snapshot_seq, 2)

    def test_six_kw_half_hour_delivers_three_kwh(self):
        model = engine()
        model.start()
        model.run_until("2019-05-01T09:30:00Z", power_probe)
        self.assertAlmostEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 3)
        self.assertEqual(len(model.command_log()), 6)

    def test_completion_between_ticks_stops_at_two_minutes(self):
        model = engine([session(inputs=[request(at="2019-05-01T09:00:00Z", energy=.2)])])
        model.start()
        model.run_until("2019-05-01T09:05:00Z", power_probe)
        self.assertEqual(model.trace()[0]["end_sim"], "2019-05-01T09:02:00Z")
        self.assertAlmostEqual(sum(t["delivered_delta_kwh"].get("A", 0) for t in model.trace()), .2)
        self.assertEqual(model.trace()[1]["power_kw"]["A"], 0)
        self.assertEqual(model.snapshot().vehicles[0].state, "TARGET_MET")

    def test_mid_tick_actual_unplug_stops_immediately(self):
        model = engine([session(end="2019-05-01T09:02:00Z", inputs=[request(at="2019-05-01T09:00:00Z", energy=5)])])
        model.start()
        model.run_until("2019-05-01T09:05:00Z", power_probe)
        self.assertEqual(model.snapshot().vehicles, ())
        result = model.completed_sessions()[0]
        self.assertAlmostEqual(result["delivered_energy_kwh"], .2)
        self.assertEqual(result["actual_disconnect_observed_utc"], "2019-05-01T09:02:00Z")

    def test_target_update_replaces_and_preserves_existing_delivery(self):
        model = engine([session(inputs=[request(at="2019-05-01T09:00:00Z", energy=5),
                                        request(at="2019-05-01T09:30:00Z", energy=8)])])
        model.start()
        model.run_until("2019-05-01T09:30:00Z", power_probe)
        v = model.snapshot().vehicles[0]
        self.assertEqual(v.target_energy_kwh, 8)
        self.assertAlmostEqual(v.delivered_energy_kwh, 3)
        self.assertAlmostEqual(v.target_energy_kwh - v.delivered_energy_kwh, 5)

    def test_reduced_target_keeps_overdelivery_and_stops(self):
        model = engine([session(inputs=[request(at="2019-05-01T09:00:00Z", energy=5),
                                        request(at="2019-05-01T09:30:00Z", energy=2)])])
        model.start()
        model.run_until("2019-05-01T09:40:00Z", power_probe)
        report = model.execution_report()["vehicles"][0]
        self.assertAlmostEqual(report["delivered_energy_kwh"], 3)
        self.assertAlmostEqual(report["excess_delivered_kwh"], 1)
        self.assertEqual(report["actual_power_kw"], 0)

    def test_no_request_waits_and_zero_cancel_stops(self):
        inputs = [request(at="2019-05-01T09:00:00Z", energy=0),
                  request(at="2019-05-01T09:10:00Z", energy=5),
                  request(at="2019-05-01T09:20:00Z", energy=0)]
        model = engine([session(inputs=inputs)])
        model.start()
        model.run_until("2019-05-01T09:30:00Z", power_probe)
        self.assertAlmostEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 1)
        self.assertTrue(all(t["power_kw"]["A"] == 0 for t in model.trace() if t["start_sim"] < "2019-05-01T09:10:00Z"))
        self.assertTrue(all(t["power_kw"]["A"] == 0 for t in model.trace() if t["start_sim"] >= "2019-05-01T09:20:00Z"))

    def test_capacity_drop_and_zero_apply_at_actual_event_time(self):
        model = engine(capacity_events=[("2019-05-01T09:02:00Z", 2), ("2019-05-01T09:04:00Z", 0)])
        model.start()
        model.run_until("2019-05-01T09:05:00Z", power_probe)
        self.assertAlmostEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 6*2/60 + 2*2/60)
        self.assertEqual(model.snapshot().capacity_kw, 0)
        for interval in model.trace():
            self.assertLessEqual(sum(interval["power_kw"].values()), interval["capacity_kw"])

    def test_expired_plan_has_no_power_until_a_new_plan(self):
        model = engine()
        model.start()
        model.apply_validated_plan(plan_for(model, {"A": 6}, expires_at_sim="2019-05-01T09:02:00Z"))
        model.advance_to("2019-05-01T09:05:00Z")
        self.assertAlmostEqual(model.snapshot().vehicles[0].delivered_energy_kwh, .2)
        self.assertEqual(model.trace()[1]["power_kw"]["A"], 0)

    def test_invalid_plan_context_and_limits_do_not_change_state(self):
        model = engine()
        model.start()
        valid = plan_for(model, {"A": 6})
        changes = [{"run_id": "other"}, {"snapshot_seq": 2}, {"power_kw": {"missing": 0}},
                   {"power_kw": {"A": 7}}, {"valid_from_sim": "2019-05-01T09:01:00Z"},
                   {"valid_from_sim": "2019-05-01T08:00:00Z", "expires_at_sim": "2019-05-01T09:00:00Z"}]
        for change in changes:
            with self.subTest(change=change):
                values = valid.to_dict()
                values.update(change)
                with self.assertRaises(ValueError):
                    model.apply_validated_plan(PowerPlan.from_dict(values))
                self.assertEqual(model.execution_report()["site_power_kw"], 0)
        model.apply_validated_plan(valid)
        self.assertEqual(model.execution_report()["vehicles"][0]["state"], "CHARGING")
        with self.assertRaises(ValueError):
            model.apply_validated_plan(valid)
        self.assertEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 0)

    def test_site_limit_rejected_and_missing_session_power_means_zero(self):
        rows = [session(inputs=[request(at="2019-05-01T09:00:00Z", energy=5)]),
                session(sid="B", station="P2", inputs=[request(at="2019-05-01T09:00:00Z", energy=5)])]
        model = engine(rows)
        model.start()
        with self.assertRaises(ValueError):
            model.apply_validated_plan(plan_for(model, {"A": 6, "B": 6}))
        model.apply_validated_plan(plan_for(model, {"A": 6}))
        self.assertEqual([v["actual_power_kw"] for v in model.execution_report()["vehicles"]], [6, 0])

    def test_waiting_and_completed_vehicles_cannot_receive_power(self):
        for rows in ([session()], [session(inputs=[request(at="2019-05-01T09:00:00Z", energy=.2)])]):
            model = engine(rows)
            model.start()
            if rows[0]["userInputs"]:
                model.run_until("2019-05-01T09:02:00Z", power_probe)
            with self.assertRaises(ValueError):
                model.apply_validated_plan(plan_for(model, {"A": 1}, plan_version=100))

    def test_old_snapshot_is_rejected_after_event_and_reads_do_not_advance(self):
        model = engine()
        model.start()
        old = plan_for(model, {"A": 6})
        model.advance_to("2019-05-01T09:05:00Z")
        with self.assertRaises(ValueError):
            model.apply_validated_plan(old)
        self.assertEqual(model.sim_time_utc, "2019-05-01T09:05:00Z")

    def test_cross_midnight_energy_is_continuous(self):
        row = session(start="2019-05-01T23:30:00Z", end="2019-05-02T02:00:00Z",
                      inputs=[request(at="2019-05-01T23:30:00Z", energy=20, depart="2019-05-02T01:00:00Z")])
        model = engine([row])
        model.start()
        model.run_until("2019-05-02T00:00:00Z", power_probe)
        self.assertAlmostEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 3)
        model.run_until("2019-05-02T00:30:00Z", power_probe)
        self.assertAlmostEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 6)

    def test_efficiency_and_trace_energy_conservation(self):
        model = engine(efficiency=.9)
        model.start()
        model.run_until("2019-05-01T09:30:00Z", power_probe)
        delta = sum(sum(t["delivered_delta_kwh"].values()) for t in model.trace())
        grid = sum(sum(t["grid_energy_kwh"].values()) for t in model.trace())
        self.assertAlmostEqual(delta, 2.7)
        self.assertAlmostEqual(delta, .9 * grid)

    def test_future_changes_leave_earlier_commands_and_energy_identical(self):
        a = session(inputs=[request(at="2019-05-01T09:00:00Z", energy=5),
                            request(at="2019-05-01T10:00:00Z", energy=8)])
        b = deepcopy(a)
        b["disconnectTime"] = "2019-05-01T12:00:00Z"
        b["userInputs"][1]["kWhRequested"] = 20
        b["kWhDelivered"] = 700
        left, right = engine([a]), engine([b])
        for model in (left, right):
            model.start()
            model.run_until("2019-05-01T09:59:59Z", power_probe)
        self.assertEqual(left.command_log(), right.command_log())
        self.assertEqual(left.trace(), right.trace())
        self.assertEqual(left.snapshot().to_dict(), right.snapshot().to_dict())
        for model in (left, right):
            model.run_until("2019-05-01T10:00:00Z", power_probe)
        self.assertEqual(left.snapshot().vehicles[0].target_energy_kwh, 8)
        self.assertEqual(right.snapshot().vehicles[0].target_energy_kwh, 20)

    def test_repeated_runs_and_exported_logs_are_independent(self):
        left, right = engine(), engine()
        for model in (left, right):
            model.start()
            model.run_until("2019-05-01T09:30:00Z", power_probe)
        self.assertEqual(left.trace(), right.trace())
        copy = left.trace()
        copy[0]["power_kw"]["A"] = 999
        self.assertEqual(left.trace(), right.trace())
        left.run_until("2019-05-01T09:35:00Z", power_probe)
        self.assertAlmostEqual(right.snapshot().vehicles[0].delivered_energy_kwh, 3)

    def test_same_time_unplug_releases_port_before_new_connection(self):
        rows = [session(end="2019-05-01T09:30:00Z", inputs=[request(at="2019-05-01T09:00:00Z", energy=5)]),
                session(sid="B", start="2019-05-01T09:30:00Z", end="2019-05-01T10:00:00Z",
                        inputs=[request(at="2019-05-01T09:30:00Z", energy=2)])]
        model = engine(rows)
        model.start()
        model.run_until("2019-05-01T09:30:00Z", power_probe)
        self.assertEqual([v.session_id for v in model.snapshot().vehicles], ["B"])
        self.assertAlmostEqual(model.completed_sessions()[0]["delivered_energy_kwh"], 3)
        self.assertEqual(model.snapshot().vehicles[0].delivered_energy_kwh, 0)

    def test_controller_and_telemetry_contain_only_known_information(self):
        model = engine()
        model.start()
        def controller(snapshot):
            self.assertIsInstance(snapshot, PublicSnapshot)
            self.assertEqual(snapshot.vehicles[0].delivered_energy_kwh, 0)
            return {"A": 6}
        model.run_until("2019-05-01T09:01:00Z", controller)
        text = json.dumps(model.telemetry_log())
        for key in ("disconnectTime", "kWhDelivered", "doneChargingTime", "private_events", "next_event", "userID"):
            self.assertNotIn(key, text)
        self.assertEqual(model.completed_sessions(), [])

    def test_bad_clock_and_late_start_rejected(self):
        model = engine()
        with self.assertRaises(ValueError):
            model.start("2019-05-01T09:01:00Z")
        model.start()
        with self.assertRaises(ValueError):
            model.start()
        with self.assertRaises(ValueError):
            model.advance_to("2019-05-01T08:00:00Z")

    def test_tiny_positive_power_does_not_overflow_far_future_completion(self):
        model = engine()
        model.start()
        model.apply_validated_plan(plan_for(model, {"A": 1e-12}))
        self.assertEqual(model.next_decision_time(), "2019-05-01T09:05:00Z")
        model.advance_to("2019-05-01T09:05:00Z")
        self.assertGreater(model.snapshot().vehicles[0].delivered_energy_kwh, 0)

    def test_bad_private_event_rolls_back_whole_decision_interval(self):
        events = normalize([session(inputs=[request(at="2019-05-01T09:00:00Z", energy=5),
                                            request(at="2019-05-01T09:02:00Z", energy=8)])])["events"]
        bad = next(e for e in events if e["event_type"] == "USER_UPDATE" and e["effective_at"] == "2019-05-01T09:02:00Z")
        bad["station_id"] = "wrong-port"
        model = SimulationEngine(events, run_id="model-test", capacity_kw=6, max_vehicle_power_kw=6)
        model.start()
        model.apply_validated_plan(plan_for(model, {"A": 6}))
        snapshot, report = model.snapshot(), model.execution_report()
        with self.assertRaises(ValueError):
            model.advance_to("2019-05-01T09:02:00Z")
        self.assertEqual(model.sim_time_utc, "2019-05-01T09:00:00Z")
        self.assertIs(model.snapshot(), snapshot)
        self.assertEqual(model.execution_report(), report)
        self.assertEqual(model.trace(), [])

    def test_execution_sequence_and_returned_report_do_not_mutate_history(self):
        model = engine()
        model.start()
        result = model.apply_validated_plan(plan_for(model, {"A": 6}))
        logs = model.telemetry_log()
        self.assertEqual([r["execution_seq"] for r in logs], [1, 2])
        self.assertEqual([r["snapshot_seq"] for r in logs], [1, 1])
        result["vehicles"][0]["delivered_energy_kwh"] = 999
        self.assertEqual(model.telemetry_log(), logs)
        self.assertEqual(model.execution_report()["execution_seq"], 2)

    def test_invalid_first_event_does_not_leave_half_started_engine(self):
        events = normalize([session()])["events"]
        events[0]["event_type"], events[0]["payload"] = "UNPLUG", {}
        model = SimulationEngine(events, run_id="model-test", capacity_kw=6, max_vehicle_power_kw=6)
        with self.assertRaises(ValueError):
            model.start()
        with self.assertRaises(ValueError):
            model.snapshot()
        with self.assertRaises(ValueError):
            _ = model.sim_time_utc
        self.assertEqual(model.trace(), [])
        self.assertEqual(model.decision_log(), [])


if __name__ == "__main__":
    unittest.main()
