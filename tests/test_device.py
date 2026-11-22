"""第9章设备纯函数：单位、完成截断、边界与非法数值。"""
from dataclasses import FrozenInstanceError
import math
import unittest

from src.edge.device import EnergyStep, completion_delay_seconds, integrate_energy


class DeviceTests(unittest.TestCase):
    def test_six_kw_half_hour_delivers_three_kwh(self):
        step = integrate_energy(6, 1800, 10)
        self.assertEqual(step, EnergyStep(3.0, 1800.0, False))
        self.assertEqual(completion_delay_seconds(3, 6), 1800.0)

    def test_point_two_kwh_completes_at_120_seconds(self):
        self.assertEqual(completion_delay_seconds(0.2, 6), 120.0)
        for elapsed in (120, 300, 3600):
            with self.subTest(elapsed=elapsed):
                step = integrate_energy(6, elapsed, 0.2)
                self.assertEqual(step.delta_kwh, 0.2)
                self.assertEqual(step.active_seconds, 120.0)
                self.assertTrue(step.target_met)

    def test_zero_power_is_waiting_not_active_charging(self):
        self.assertIsNone(completion_delay_seconds(1, 0))
        self.assertEqual(integrate_energy(0, 3600, 1), EnergyStep(0, 0, False))

    def test_zero_remaining_is_already_complete(self):
        for power in (0, 6):
            with self.subTest(power=power):
                self.assertEqual(completion_delay_seconds(0, power), 0.0)
                self.assertEqual(integrate_energy(power, 3600, 0), EnergyStep(0, 0, True))

    def test_zero_elapsed_has_no_delivery_or_active_time(self):
        self.assertEqual(integrate_energy(6, 0, 3), EnergyStep(0, 0, False))

    def test_efficiency_is_applied_once(self):
        step = integrate_energy(6, 1800, 10, 0.9)
        self.assertAlmostEqual(step.delta_kwh, 2.7)
        self.assertEqual(step.active_seconds, 1800)
        self.assertFalse(step.target_met)
        self.assertAlmostEqual(completion_delay_seconds(2.7, 6, 0.9), 1800)
        completed = integrate_energy(6, 3600, 2.7, 0.9)
        self.assertEqual(completed.delta_kwh, 2.7)
        self.assertAlmostEqual(completed.active_seconds, 1800)
        self.assertTrue(completed.target_met)

    def test_seconds_and_kwh_units_do_not_drop_small_demand(self):
        self.assertAlmostEqual(completion_delay_seconds(0.001, 3.6), 1.0)
        self.assertAlmostEqual(integrate_energy(3.6, 1, 0.01).delta_kwh, 0.001)
        step = integrate_energy(0.001, 0.001, 1e-6)
        self.assertTrue(math.isclose(step.delta_kwh, 1e-9 / 3.6, rel_tol=1e-14))
        self.assertEqual(step.active_seconds, 0.001)
        self.assertFalse(step.target_met)

    def test_just_before_and_at_completion_respects_float_boundary(self):
        before = math.nextafter(120.0, 0.0)
        step = integrate_energy(6, before, 0.2)
        self.assertLess(step.delta_kwh, 0.2)
        self.assertFalse(step.target_met)
        self.assertEqual(step.active_seconds, before)
        self.assertTrue(integrate_energy(6, 120, 0.2).target_met)

    def test_completion_delay_round_trip_for_nontrivial_values(self):
        cases = ((1.23456789, 7.3, 0.87),
                 (6.717054100489092, 5.773104210433524, 0.8557004126952059))
        for remaining, power, efficiency in cases:
            with self.subTest(remaining=remaining):
                delay = completion_delay_seconds(remaining, power, efficiency)
                self.assertIsNotNone(delay)
                step = integrate_energy(power, delay, remaining, efficiency)
                self.assertEqual(step.delta_kwh, remaining)
                self.assertTrue(step.target_met)
                self.assertLessEqual(step.active_seconds, delay)

    def test_large_finite_values_do_not_overflow_before_completion_clamp(self):
        self.assertEqual(completion_delay_seconds(1e308, 1e308), 3600.0)
        step = integrate_energy(1e308, 1e308, 1e308)
        self.assertEqual(step.delta_kwh, 1e308)
        self.assertEqual(step.active_seconds, 3600.0)
        self.assertTrue(step.target_met)

    def test_small_power_efficiency_product_does_not_underflow_intermediate(self):
        delay = completion_delay_seconds(1e-300, 1e-300, 1e-10)
        self.assertTrue(math.isclose(delay, 3.6e13, rel_tol=1e-14))
        step = integrate_energy(1e-300, 3600, 1e-300, 1e-10)
        self.assertGreater(step.delta_kwh, 0)
        self.assertTrue(math.isclose(step.delta_kwh, 1e-310, rel_tol=1e-12))
        self.assertFalse(step.target_met)

    def test_invalid_power_elapsed_remaining_are_rejected(self):
        invalid = (True, False, -1, float("nan"), float("inf"), -float("inf"), "6", None)
        for value in invalid:
            with self.subTest(value=repr(value)):
                for args in ((value, 60, 1), (6, value, 1), (6, 60, value)):
                    with self.assertRaises(ValueError):
                        integrate_energy(*args)
                with self.assertRaises(ValueError):
                    completion_delay_seconds(value, 6)
                with self.assertRaises(ValueError):
                    completion_delay_seconds(1, value)

    def test_efficiency_must_be_finite_positive_and_at_most_one(self):
        invalid = (True, False, 0, -0.1, 1.0001, float("nan"), float("inf"), "0.9", None)
        for value in invalid:
            with self.subTest(value=repr(value)):
                with self.assertRaises(ValueError):
                    completion_delay_seconds(1, 6, value)
                with self.assertRaises(ValueError):
                    integrate_energy(6, 60, 1, value)

    def test_zero_cases_still_validate_other_arguments(self):
        with self.assertRaises(ValueError):
            integrate_energy(float("inf"), 0, 0)
        with self.assertRaises(ValueError):
            completion_delay_seconds(0, float("nan"))
        with self.assertRaises(ValueError):
            integrate_energy(0, 0, 0, 0)

    def test_unrepresentable_results_fail_instead_of_infinity_or_false_zero(self):
        for remaining, power in ((1e308, 1.0), (math.ulp(0.0), 1e308)):
            with self.subTest(remaining=remaining, power=power):
                with self.assertRaises(ValueError):
                    completion_delay_seconds(remaining, power)
        with self.assertRaises(ValueError):
            integrate_energy(math.ulp(0.0), math.ulp(0.0), 1.0)
        with self.assertRaises(ValueError):
            integrate_energy(10 ** 10000, 1, 1)

    def test_small_interval_with_huge_remaining_does_not_require_finite_completion_time(self):
        step = integrate_energy(1, 1, 1e308)
        self.assertAlmostEqual(step.delta_kwh, 1 / 3600)
        self.assertEqual(step.active_seconds, 1)
        self.assertFalse(step.target_met)

    def test_energy_step_is_immutable_and_has_no_instance_dict(self):
        step = integrate_energy(6, 60, 1)
        with self.assertRaises(FrozenInstanceError):
            step.delta_kwh = 123
        self.assertFalse(hasattr(step, "__dict__"))


if __name__ == "__main__":
    unittest.main()
