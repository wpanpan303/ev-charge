"""公开功率计划 DTO 的纯内存测试；不接网络或临时文件。"""
from dataclasses import FrozenInstanceError
import json
from types import MappingProxyType
import unittest

from src.common.control import PowerPlan


def plan_values(**changes):
    values = {
        "run_id": "demo_001", "command_id": "cmd_0021",
        "snapshot_seq": 21, "plan_version": 3,
        "valid_from_sim": "2019-05-01T09:00:00Z",
        "expires_at_sim": "2019-05-01T09:05:00Z",
        "power_kw": {"session_A": 4.0, "session_B": 0},
    }
    values.update(changes)
    return values


class PowerPlanTests(unittest.TestCase):
    def test_default_schema_and_valid_values(self):
        plan = PowerPlan(**plan_values())
        self.assertEqual(plan.schema_version, 1)
        self.assertEqual(plan.power_kw, {"session_A": 4.0, "session_B": 0.0})
        self.assertIs(type(plan.power_kw["session_B"]), float)
        self.assertIsInstance(plan.power_kw, MappingProxyType)
        self.assertFalse(hasattr(plan, "__dict__"))

    def test_identity_and_versions_are_validated(self):
        for name in ("run_id", "command_id"):
            for value in ("", " \t", None, 7, True):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    PowerPlan(**plan_values(**{name: value}))
        for name in ("snapshot_seq", "plan_version"):
            for value in (0, -1, True, 1.0, "1", None):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    PowerPlan(**plan_values(**{name: value}))
        for value in (0, 2, True, 1.0, "1", None):
            with self.subTest(schema=value), self.assertRaises(ValueError):
                PowerPlan(**plan_values(schema_version=value))

    def test_utc_times_and_expiry_order_are_validated(self):
        for name in ("valid_from_sim", "expires_at_sim"):
            for value in (None, 7, "", "not-a-time", "2019-05-01T09:01:00",
                          "2019-05-01T09:01:00+01:00"):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    PowerPlan(**plan_values(**{name: value}))
        for expiry in ("2019-05-01T09:00:00Z", "2019-05-01T08:59:59Z"):
            with self.subTest(expiry=expiry), self.assertRaises(ValueError):
                PowerPlan(**plan_values(expires_at_sim=expiry))
        plan = PowerPlan(**plan_values(
            valid_from_sim="2019-05-01T09:00:00+00:00",
            expires_at_sim="2019-05-01T09:00:00.000001Z"))
        self.assertEqual(plan.snapshot_seq, 21)

    def test_power_keys_and_mapping_shape_are_validated(self):
        for key in ("", " \t", None, 1, True):
            with self.subTest(key=key), self.assertRaises(ValueError):
                PowerPlan(**plan_values(power_kw={key: 1.0}))
        for value in (None, [], [("A", 1.0)], "A"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                PowerPlan(**plan_values(power_kw=value))
        self.assertEqual(PowerPlan(**plan_values(power_kw={})).power_kw, {})

    def test_power_rejects_nonfinite_negative_bool_and_nonnumeric_values(self):
        for value in (-0.1, True, False, float("nan"), float("inf"),
                      float("-inf"), "1.0", None, [1.0], 10 ** 400):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                PowerPlan(**plan_values(power_kw={"A": value}))

    def test_input_mapping_is_copied_and_plan_is_immutable(self):
        original = {"A": 2.5}
        plan = PowerPlan(**plan_values(power_kw=original))
        original["A"] = 99.0
        original["private_future"] = 7.0
        self.assertEqual(dict(plan.power_kw), {"A": 2.5})
        with self.assertRaises(TypeError):
            plan.power_kw["A"] = 3.0
        with self.assertRaises(TypeError):
            del plan.power_kw["A"]
        with self.assertRaises(FrozenInstanceError):
            plan.command_id = "changed"

    def test_read_only_caller_mapping_does_not_retain_mutable_backing(self):
        backing = {"A": 1.0}
        plan = PowerPlan(**plan_values(power_kw=MappingProxyType(backing)))
        backing.clear()
        self.assertEqual(dict(plan.power_kw), {"A": 1.0})

    def test_to_dict_is_independent_and_contains_only_public_fields(self):
        plan = PowerPlan(**plan_values())
        exported = plan.to_dict()
        self.assertEqual(set(exported), {
            "schema_version", "run_id", "command_id", "snapshot_seq",
            "plan_version", "valid_from_sim", "expires_at_sim", "power_kw",
        })
        self.assertIs(type(exported), dict)
        self.assertIs(type(exported["power_kw"]), dict)
        exported["command_id"] = "changed"
        exported["power_kw"]["session_A"] = 999.0
        exported["power_kw"]["future"] = 1.0
        self.assertEqual(plan.command_id, "cmd_0021")
        self.assertEqual(dict(plan.power_kw), {"session_A": 4.0, "session_B": 0.0})
        self.assertIsNot(exported["power_kw"], plan.to_dict()["power_kw"])

    def test_json_roundtrip_and_from_dict_copy(self):
        original = PowerPlan(**plan_values())
        message = json.loads(json.dumps(original.to_dict(), allow_nan=False))
        restored = PowerPlan.from_dict(message)
        self.assertEqual(restored, original)
        message["power_kw"]["session_A"] = 0.0
        self.assertEqual(restored.power_kw["session_A"], 4.0)

    def test_from_dict_rejects_unknown_private_or_missing_fields(self):
        message = PowerPlan(**plan_values()).to_dict()
        for name in ("disconnectTime", "private_events", "future", "userInputs"):
            with self.subTest(extra=name), self.assertRaises(ValueError):
                PowerPlan.from_dict({**message, name: "must-not-be-public"})
        for name in message:
            missing = {key: value for key, value in message.items() if key != name}
            with self.subTest(missing=name), self.assertRaises(ValueError):
                PowerPlan.from_dict(missing)
        for value in (None, [], "not-a-mapping"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                PowerPlan.from_dict(value)

    def test_from_dict_still_validates_values(self):
        message = PowerPlan(**plan_values()).to_dict()
        for changes in ({"snapshot_seq": True}, {"power_kw": {"A": float("nan")}},
                        {"expires_at_sim": message["valid_from_sim"]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                PowerPlan.from_dict({**message, **changes})


if __name__ == "__main__":
    unittest.main()
