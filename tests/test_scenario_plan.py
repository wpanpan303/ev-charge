"""/scenario/plan 的单元测试：容量约束、求解失败降级、空场景与非法策略。"""
from __future__ import annotations

import unittest

from src.cloud.main import ScenarioPlanRequest, ScenarioVehicleIn, clip_scenario_plan, solve_scenario_plan


def request(**overrides):
    payload = {
        "capacity_kw": 10.0,
        "strategy": "rolling_lp",
        "step_seconds": 60,
        "vehicles": [
            ScenarioVehicleIn(session_id="v1", remaining_kwh=12.0, steps_left=8,
                              max_power_kw=7.0, state="CHARGING"),
            ScenarioVehicleIn(session_id="v2", remaining_kwh=20.0, steps_left=10,
                              max_power_kw=7.0, state="QUEUED"),
            ScenarioVehicleIn(session_id="v3", remaining_kwh=5.0, steps_left=10,
                              max_power_kw=7.0, state="QUEUED"),
        ],
    }
    payload.update(overrides)
    return ScenarioPlanRequest(**payload)


class ScenarioPlanTests(unittest.TestCase):
    def test_plan_respects_site_capacity_and_vehicle_limit(self):
        result = solve_scenario_plan(request())
        plan = result["plan"]
        self.assertFalse(result["used_fallback"])
        self.assertEqual(set(plan), {"v1", "v2", "v3"})
        self.assertLessEqual(sum(plan.values()), 10.0 + 1e-6)
        self.assertGreater(sum(plan.values()), 0.0)
        for power in plan.values():
            self.assertLessEqual(power, 7.0 + 1e-6)
            self.assertGreaterEqual(power, 0.0)

    def test_solver_failure_falls_back_to_edf_instead_of_raising(self):
        calls = []

        def boom(strategy, snapshot):
            calls.append(strategy)
            if strategy != "edf":
                raise RuntimeError("CLARABEL 不可用")
            return {vehicle.session_id: vehicle.max_power_kw
                    for vehicle in snapshot.vehicles}

        result = solve_scenario_plan(request(), solver=boom)
        self.assertTrue(result["used_fallback"])
        self.assertEqual(calls, ["rolling_lp", "edf"])
        self.assertLessEqual(sum(result["plan"].values()), 10.0 + 1e-6)

    def test_empty_and_ineligible_vehicles_yield_empty_plan(self):
        empty = solve_scenario_plan(request(vehicles=[]))
        self.assertEqual(empty, {"plan": {}, "used_fallback": False})
        waiting = solve_scenario_plan(request(vehicles=[
            ScenarioVehicleIn(session_id="v9", remaining_kwh=10.0, steps_left=5,
                              max_power_kw=7.0, state="WAITING")]))
        self.assertEqual(waiting, {"plan": {}, "used_fallback": False})

    def test_unknown_strategy_is_rejected(self):
        with self.assertRaises(ValueError):
            solve_scenario_plan(request(strategy="magic"))

    def test_clip_drops_zero_power_after_capacity_exhausted(self):
        payload = request(capacity_kw=8.0)
        clipped = clip_scenario_plan(payload, {"v1": 7.0, "v2": 7.0, "v3": 7.0})
        self.assertEqual(sum(clipped.values()), 8.0)
        self.assertEqual(list(clipped), ["v1", "v2"])


if __name__ == "__main__":
    unittest.main()
