"""统一 MQTT 配置及子进程所有权测试；不启动真实服务。"""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.common import broker


def config_for(root: Path, port: int = 1884) -> dict:
    return {
        "project_root": root,
        "mqtt": {"host": "127.0.0.1", "port": port},
        "paths": {"runs_dir": root / "runs", "mosquitto_dir": root / "tools" / "mosquitto"},
        "ACN_TOKEN": "token-must-not-appear",
    }


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix=".broker-test-", dir=Path(__file__).parent)
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.config = config_for(self.root)

    def _fake_executable(self):
        folder = self.config["paths"]["mosquitto_dir"]
        folder.mkdir(parents=True)
        (folder / "mosquitto.exe").touch()

    def test_render_uses_effective_port_and_loopback_only(self):
        self.config["mqtt"]["port"] = 19845  # load_config 合并本机覆盖后的有效值。
        text = broker.render_broker_config(self.config)
        self.assertEqual(text, "listener 19845 127.0.0.1\nallow_anonymous true\npersistence false\nlog_dest stdout\n")
        self.assertNotIn("token-must-not-appear", text)
        self.assertNotIn("0.0.0.0", text)

    def test_real_loader_env_override_reaches_rendered_listener(self):
        local_env = self.root / "local.env"
        local_env.write_text("EV_MQTT_PORT=19847\nACN_TOKEN=token-must-not-appear\n", encoding="utf-8")
        for environment, expected_port in (({}, 19847), ({"EV_MQTT_PORT": "19848"}, 19848)):
            with self.subTest(port=expected_port), patch.dict(os.environ, environment, clear=True):
                effective = broker.load_config(env_path=local_env)
            text = broker.render_broker_config(effective)
            self.assertIn(f"listener {expected_port} 127.0.0.1\n", text)
            self.assertNotIn("token-must-not-appear", text)

    def test_invalid_host_and_port_are_rejected(self):
        for host in ("0.0.0.0", "localhost", "::", "192.168.1.1", None):
            with self.subTest(host=host):
                self.config["mqtt"]["host"] = host
                with self.assertRaises(ValueError):
                    broker.render_broker_config(self.config)
        self.config["mqtt"]["host"] = "127.0.0.1"
        for port in (True, False, 1.0, "1884", 0, -1, 65536, None):
            with self.subTest(port=port):
                self.config["mqtt"]["port"] = port
                with self.assertRaises(ValueError):
                    broker.render_broker_config(self.config)

    def test_default_write_is_atomic_repeatable_and_keeps_template(self):
        template = self.root / "config" / "mosquitto.conf"
        template.parent.mkdir()
        template.write_text("template remains unchanged\n", encoding="utf-8")
        target = broker.write_broker_config(self.config)
        self.assertEqual(target, self.root / "runs" / "broker" / "mosquitto-runtime.conf")
        expected = broker.render_broker_config(self.config).encode("utf-8")
        self.assertEqual(target.read_bytes(), expected)
        self.assertFalse(target.read_bytes().startswith(b"\xef\xbb\xbf"))
        self.assertEqual(broker.write_broker_config(self.config).read_bytes(), expected)
        self.assertEqual(template.read_text(encoding="utf-8"), "template remains unchanged\n")
        self.assertEqual(list(target.parent.glob(".mosquitto-*.tmp")), [])

    def test_relative_explicit_output_is_anchored_at_project(self):
        target = broker.write_broker_config(self.config, "generated/mqtt.conf")
        self.assertEqual(target, self.root / "generated" / "mqtt.conf")

    def test_explicit_output_cannot_replace_template(self):
        template = self.root / "config" / "mosquitto.conf"
        template.parent.mkdir()
        template.write_text("keep", encoding="utf-8")
        with self.assertRaises(ValueError):
            broker.write_broker_config(self.config, template)
        self.assertEqual(template.read_text(encoding="utf-8"), "keep")

    def test_invalid_config_does_not_create_output_directory(self):
        self.config["mqtt"]["port"] = False
        with self.assertRaises(ValueError):
            broker.write_broker_config(self.config)
        self.assertFalse((self.root / "runs").exists())

    def test_check_prints_whitelist_without_writes_or_process(self):
        self.config["mqtt"]["port"] = 19846
        output = io.StringIO()
        with patch.object(broker, "load_config", return_value=self.config) as load, \
                patch.object(broker, "write_broker_config") as write, \
                patch.object(broker.subprocess, "Popen") as start, \
                redirect_stdout(output):
            self.assertEqual(broker.main(["--check", "--config", "config/alternative.yaml"]), 0)
        load.assert_called_once_with(Path("config/alternative.yaml"))
        write.assert_not_called()
        start.assert_not_called()
        self.assertIn("listener 19846 127.0.0.1", output.getvalue())
        self.assertNotIn("token-must-not-appear", output.getvalue())
        self.assertFalse((self.root / "runs").exists())

    def test_default_and_explicit_start_share_loader(self):
        for arguments in ([], ["--start"]):
            with self.subTest(arguments=arguments), \
                    patch.object(broker, "load_config", return_value=self.config) as load, \
                    patch.object(broker, "_run_broker", return_value=0) as run:
                self.assertEqual(broker.main(arguments), 0)
                load.assert_called_once_with(None)
                run.assert_called_once_with(self.config)

    def test_occupied_port_does_not_write_or_start_or_kill(self):
        self._fake_executable()
        error = io.StringIO()
        with patch.object(broker, "load_config", return_value=self.config), \
                patch.object(broker, "_check_port_available", side_effect=RuntimeError("端口已被占用")), \
                patch.object(broker, "write_broker_config") as write, \
                patch.object(broker.subprocess, "Popen") as start, \
                redirect_stderr(error):
            self.assertEqual(broker.main(["--start"]), 1)
        write.assert_not_called()
        start.assert_not_called()
        self.assertIn("端口已被占用", error.getvalue())

    def test_missing_executable_does_not_write_or_probe(self):
        with patch.object(broker, "resolve_mosquitto", side_effect=RuntimeError("Mosquitto missing")), \
                patch.object(broker, "_check_port_available") as probe:
            with self.assertRaises(RuntimeError):
                broker._run_broker(self.config)
        probe.assert_not_called()
        self.assertFalse((self.root / "runs").exists())

    def test_ctrl_c_stops_only_the_spawned_child_without_new_console(self):
        self._fake_executable()
        child = Mock()
        child.wait.side_effect = [KeyboardInterrupt(), 0]
        child.poll.return_value = None
        output = io.StringIO()
        with patch.object(broker, "_check_port_available"), \
                patch.object(broker.subprocess, "Popen", return_value=child) as start, \
                redirect_stdout(output), redirect_stderr(io.StringIO()):
            self.assertEqual(broker._run_broker(self.config), 130)
        child.terminate.assert_called_once_with()
        child.kill.assert_not_called()
        args, kwargs = start.call_args
        self.assertEqual(args[0][0], str(self.config["paths"]["mosquitto_dir"] / "mosquitto.exe"))
        self.assertEqual(kwargs["cwd"], self.root)
        self.assertEqual(kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertIs(kwargs["stdout"], output)

    def test_slow_own_child_is_killed_only_after_terminate_timeout(self):
        child = Mock()
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired("own-broker", 5), 0]
        broker._stop_own_process(child)
        child.terminate.assert_called_once_with()
        child.kill.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
