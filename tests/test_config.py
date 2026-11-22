"""配置契约验收：只使用临时项目、临时环境文件和虚构哨兵值。

不读取真实 .env，不连接 MQTT，不下载数据，不启动任何服务。
"""
from __future__ import annotations

from copy import deepcopy
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest import mock

import yaml

from src.common import config as config_module


TEMPLATE_ROOT = Path(config_module.__file__).resolve().parents[2]


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="ev-config-contract-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "搬迁后的项目"
        (self.root / "config").mkdir(parents=True)
        for name in ("base.yaml", "data.yaml", "mosquitto.conf"):
            shutil.copyfile(TEMPLATE_ROOT / "config" / name, self.root / "config" / name)
        self.base_path = self.root / "config" / "base.yaml"
        self.data_path = self.root / "config" / "data.yaml"
        self.env_path = self.root / "test.env"
        self.env_path.write_text("", encoding="utf-8")
        self.base = yaml.safe_load(self.base_path.read_text(encoding="utf-8-sig"))
        self.data = yaml.safe_load(self.data_path.read_text(encoding="utf-8-sig"))
        self.root_patch = mock.patch.object(config_module, "PROJECT_ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        # 隔离宿主机所有 EV_*，既不读取真实令牌，也不受开发机覆盖项影响。
        self.environment_patch = mock.patch.dict(os.environ, {}, clear=True)
        self.environment_patch.start()
        self.addCleanup(self.environment_patch.stop)

    def write(self, *, base=None, data=None):
        self.base_path.write_text(
            yaml.safe_dump(self.base if base is None else base, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        self.data_path.write_text(
            yaml.safe_dump(self.data if data is None else data, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

    def load(self):
        return config_module.load_config(self.base_path, env_path=self.env_path)

    @staticmethod
    def change(document, dotted_key, value):
        parts = dotted_key.split(".")
        target = document
        for part in parts[:-1]:
            target = target[part]
        target[parts[-1]] = value

    def test_split_defaults_and_path_metadata(self):
        result = self.load()
        self.assertEqual(set(self.data), {"acn", "cleaning"})
        self.assertNotIn("acn", self.base)
        self.assertNotIn("cleaning", self.base)
        self.assertEqual(result["acn"], self.data["acn"])
        self.assertEqual(result["cleaning"], self.data["cleaning"])
        self.assertEqual(result["config_file"], self.base_path.resolve())
        self.assertEqual(result["data_config_file"], self.data_path.resolve())
        self.assertEqual(result["project_root"], self.root.resolve())
        for key, relative in self.base["paths"].items():
            with self.subTest(path=key):
                self.assertIsInstance(result["paths"][key], Path)
                self.assertEqual(result["paths"][key], (self.root / relative).resolve())

    def test_configuration_and_data_paths_are_project_relative_after_move(self):
        # 配置和其 data_config 分别放在不同子目录，防止误以配置文件目录为根。
        relocated_base = self.root / "settings" / "runtime.yaml"
        relocated_data = self.root / "datasets" / "settings.yaml"
        relocated_base.parent.mkdir()
        relocated_data.parent.mkdir(parents=True)
        base = deepcopy(self.base)
        base["data_config"] = "datasets/settings.yaml"
        relocated_base.write_text(yaml.safe_dump(base, sort_keys=False), encoding="utf-8")
        relocated_data.write_text(yaml.safe_dump(self.data, sort_keys=False), encoding="utf-8")
        previous_directory = Path.cwd()
        try:
            os.chdir(self.temporary.name)
            result = config_module.load_config("settings/runtime.yaml", env_path=self.env_path)
        finally:
            os.chdir(previous_directory)
        self.assertEqual(result["config_file"], relocated_base.resolve())
        self.assertEqual(result["data_config_file"], relocated_data.resolve())
        self.assertEqual(result["paths"]["raw_data"], (self.root / self.base["paths"]["raw_data"]).resolve())

    def test_environment_priority_blank_fallback_and_bom(self):
        self.env_path.write_text(
            "EV_MQTT_PORT=1885\nEV_API_PORT=8101\nEV_DASHBOARD_PORT=8601\n",
            encoding="utf-8-sig",
        )
        os.environ.update(EV_MQTT_PORT="1886", EV_API_PORT="   ", EV_DASHBOARD_PORT="")
        before = dict(os.environ)
        result = self.load()
        self.assertEqual(result["mqtt"]["port"], 1886)
        self.assertEqual(result["api"]["port"], 8101)
        self.assertEqual(result["dashboard"]["port"], 8601)
        self.assertEqual(dict(os.environ), before)
        self.env_path.write_text("EV_MQTT_PORT= \n", encoding="utf-8")
        os.environ.clear()
        self.assertEqual(self.load()["mqtt"]["port"], self.base["mqtt"]["port"])

    def test_supported_path_overrides_and_absolute_path(self):
        mapping = {
            "EV_RAW_DATA_PATH": "raw_data",
            "EV_DATASET_PATH": "processed_events",
            "EV_DB_PATH": "database",
            "EV_HISTORY_PATH": "historical_sessions",
            "EV_MANIFEST_PATH": "manifest",
            "EV_SELECTION_PATH": "selection",
            "EV_AUDIT_PATH": "audit_csv",
        }
        for index, (variable, path_key) in enumerate(mapping.items()):
            os.environ[variable] = f"custom/output-{index}.json"
        absolute_database = Path(self.temporary.name) / "absolute.sqlite3"
        os.environ["EV_DB_PATH"] = str(absolute_database)
        result = self.load()
        for index, (variable, path_key) in enumerate(mapping.items()):
            with self.subTest(variable=variable):
                expected = absolute_database if variable == "EV_DB_PATH" else self.root / f"custom/output-{index}.json"
                self.assertEqual(result["paths"][path_key], expected.resolve())

    def test_only_supported_environment_is_used_without_secret_interpolation(self):
        sentinel = "FAKE_ACN_TOKEN_FOR_TEST_ONLY"
        self.env_path.write_text(
            f"ACN_TOKEN={sentinel}\nEV_UNSUPPORTED_KEY=ignore-me\n"
            "EV_DB_PATH=local/database.sqlite3\n",
            encoding="utf-8",
        )
        os.environ["UNRELATED_VARIABLE"] = "unrelated-sentinel"
        stdout, stderr = io.StringIO(), io.StringIO()
        before = dict(os.environ)
        with mock.patch("sys.stdout", stdout), mock.patch("sys.stderr", stderr):
            result = self.load()
        rendered = json.dumps(result, ensure_ascii=False, default=str)
        self.assertNotIn(sentinel, rendered + stdout.getvalue() + stderr.getvalue())
        self.assertNotIn("ACN_TOKEN", result)
        self.assertNotIn("EV_UNSUPPORTED_KEY", rendered)
        self.assertNotIn("unrelated-sentinel", rendered)
        self.assertEqual(result["paths"]["database"], (self.root / "local/database.sqlite3").resolve())
        self.assertEqual(dict(os.environ), before)
        self.env_path.write_text(f"ACN_TOKEN={sentinel}\nEV_DB_PATH=literal/${{ACN_TOKEN}}/database.sqlite3\n", encoding="utf-8")
        with self.assertRaises(ValueError) as raised:
            self.load()
        self.assertNotIn(sentinel, str(raised.exception))
        self.assertEqual(dict(os.environ), before)

    def test_repeated_loads_are_fresh_and_do_not_modify_process_environment(self):
        before = dict(os.environ)
        self.env_path.write_text("EV_MQTT_PORT=1885\n", encoding="utf-8")
        first = self.load()
        first["mqtt"]["port"] = 1900
        first["acn"]["minimum_energy_kwh"] = 999
        self.env_path.write_text("EV_MQTT_PORT=1886\n", encoding="utf-8")
        second = self.load()
        self.assertEqual(second["mqtt"]["port"], 1886)
        self.assertEqual(second["acn"]["minimum_energy_kwh"], self.data["acn"]["minimum_energy_kwh"])
        self.assertEqual(dict(os.environ), before)

    def test_failed_load_does_not_pollute_environment_or_print_secret(self):
        sentinel = "FAKE_TOKEN_FAILED_CONFIG_TEST"
        self.env_path.write_text(f"EV_MQTT_PORT=1885\nACN_TOKEN={sentinel}\n", encoding="utf-8")
        base = deepcopy(self.base)
        base["mqtt"]["command_retain"] = True
        self.write(base=base)
        before = dict(os.environ)
        with self.assertRaises(ValueError) as raised:
            self.load()
        self.assertNotIn(sentinel, str(raised.exception))
        self.assertEqual(dict(os.environ), before)
        self.write()
        self.env_path.write_text("EV_MQTT_PORT=not-a-port\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.load()
        self.assertEqual(dict(os.environ), before)

    def test_duplicate_keys_rejected_in_both_yaml_files(self):
        for target, duplicate in ((self.base_path, "capacity_kw: 42\n"),
                                  (self.data_path, "cleaning: {}\n")):
            with self.subTest(file=target.name):
                self.write()
                with target.open("a", encoding="utf-8") as stream:
                    stream.write(duplicate)
                with self.assertRaises(ValueError):
                    self.load()

    def test_unknown_keys_and_inline_data_conflicts_are_rejected(self):
        mutations = [
            ("base", "unexpected_model_key", 1),
            ("base", "paths.unexpected_path", "data/unknown.json"),
            ("base", "acn", deepcopy(self.data["acn"])),
            ("base", "cleaning", deepcopy(self.data["cleaning"])),
            ("data", "unexpected_data_key", True),
            ("data", "cleaning.unexpected_cleaning_key", True),
        ]
        for location, dotted_key, value in mutations:
            with self.subTest(location=location, key=dotted_key):
                base, data = deepcopy(self.base), deepcopy(self.data)
                self.change(base if location == "base" else data, dotted_key, value)
                self.write(base=base, data=data)
                with self.assertRaises(ValueError):
                    self.load()

    def test_invalid_yaml_shapes_and_missing_paths_are_rejected(self):
        for filename in ("base", "data"):
            for malformed in ("", "null\n", "[]\n", "[1, 2]\n"):
                with self.subTest(file=filename, shape=repr(malformed)):
                    self.write()
                    (self.base_path if filename == "base" else self.data_path).write_text(malformed, encoding="utf-8")
                    with self.assertRaises(ValueError):
                        self.load()
        for dotted_key, value in (("mqtt", None), ("api", []), ("paths", "data"),
                                  ("mqtt.topics", None), ("data_config", ""),
                                  ("paths.raw_data", " "), ("paths.database", [])):
            with self.subTest(key=dotted_key, value=value):
                base = deepcopy(self.base)
                self.change(base, dotted_key, value)
                self.write(base=base)
                with self.assertRaises(ValueError):
                    self.load()
        for required_path in self.base["paths"]:
            with self.subTest(missing_path=required_path):
                base = deepcopy(self.base)
                del base["paths"][required_path]
                self.write(base=base)
                with self.assertRaises(ValueError):
                    self.load()

    def test_strict_integer_numeric_and_model_boundaries(self):
        invalid = [
            ("control_period_seconds", True), ("control_period_seconds", 1.5),
            ("control_period_seconds", 0), ("seed", -1), ("seed", False),
            ("mqtt.port", True), ("mqtt.port", 65536), ("api.port", 0),
            ("dashboard.port", 8501.0), ("mqtt.keepalive_seconds", 1.0),
            ("mqtt.keepalive_seconds", True), ("mqtt.keepalive_seconds", 0),
            ("mqtt.telemetry_qos", True), ("mqtt.command_qos", 1.0),
            ("mqtt.command_qos", 3), ("mqtt.command_retain", "false"),
            ("mqtt.command_retain", True), ("max_vehicle_power_kw", 0),
            ("capacity_kw", -1), ("capacity_kw", float("nan")),
            ("max_vehicle_power_kw", float("inf")), ("efficiency", False),
            ("efficiency", 0), ("efficiency", 1.01),
            ("energy_tolerance_kwh", "0.1"), ("power_tolerance_kw", -1),
            ("reply_timeout_wall_seconds", 0), ("solver", " "),
            ("strategy", "unknown"), ("enforce_site_cap", False),
        ]
        for dotted_key, value in invalid:
            with self.subTest(key=dotted_key, value=value):
                base = deepcopy(self.base)
                self.change(base, dotted_key, value)
                self.write(base=base)
                with self.assertRaises(ValueError):
                    self.load()
        base = deepcopy(self.base)
        base.update(capacity_kw=0, efficiency=1.0, seed=0)
        self.write(base=base)
        self.assertEqual(self.load()["capacity_kw"], 0)

    def test_mqtt_topics_and_port_conflicts(self):
        invalid = [
            ("mqtt.topics.command", ""), ("mqtt.topics.telemetry", "ev/+/telemetry"),
            ("mqtt.topics.ack", "ev/#"), ("mqtt.topics.heartbeat", 123),
            ("mqtt.topics.ack", self.base["mqtt"]["topics"]["command"]),
            ("api.port", self.base["mqtt"]["port"]),
        ]
        for dotted_key, value in invalid:
            with self.subTest(key=dotted_key, value=value):
                base = deepcopy(self.base)
                self.change(base, dotted_key, value)
                self.write(base=base)
                with self.assertRaises(ValueError):
                    self.load()

    def test_timezone_dates_and_data_numeric_boundaries(self):
        for field, value in (("site_timezone", "Invalid/Timezone_For_Test"),
                             ("site_timezone", ""), ("timestamp_timezone", "Asia/Shanghai")):
            with self.subTest(field=field, value=value):
                base = deepcopy(self.base)
                base[field] = value
                self.write(base=base)
                with self.assertRaises(ValueError):
                    self.load()
        invalid = [
            ("acn.start_time_utc", "2019-05-01T00:00:00"),
            ("acn.end_time_utc", self.data["acn"]["start_time_utc"]),
            ("acn.end_time_utc", "2000-01-01T00:00:00Z"),
            ("acn.minimum_energy_kwh", -0.1), ("acn.minimum_energy_kwh", True),
            ("acn.request_timeout_wall_seconds", 0),
            ("acn.request_timeout_wall_seconds", float("inf")),
            ("acn.include_timeseries", "false"),
            ("cleaning.early_input_tolerance_seconds", -1),
            ("cleaning.early_input_tolerance_seconds", True),
        ]
        for dotted_key, value in invalid:
            with self.subTest(key=dotted_key, value=value):
                data = deepcopy(self.data)
                self.change(data, dotted_key, value)
                self.write(data=data)
                with self.assertRaises(ValueError):
                    self.load()
        data = deepcopy(self.data)
        data["acn"].update(start_time_utc="2019-11-03T08:30:00Z", end_time_utc="2019-11-03T09:30:00Z")
        data["cleaning"]["early_input_tolerance_seconds"] = 0
        self.write(data=data)
        result = self.load()
        self.assertEqual(result["cleaning"]["early_input_tolerance_seconds"], 0)

    def test_base_port_change_needs_no_edit_to_static_broker_template(self):
        from src.common.broker import render_broker_config
        template = self.root / "config/mosquitto.conf"
        before = template.read_bytes()
        base = deepcopy(self.base)
        base["mqtt"]["port"] = 1885
        self.write(base=base)
        self.assertIn("listener 1885 127.0.0.1\n", render_broker_config(self.load()))
        self.assertEqual(template.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
