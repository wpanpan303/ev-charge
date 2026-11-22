"""A回放入口的边界：人工标签、真实模式、来源哈希与相互隔离。"""
import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from src.common.config import load_config
from src.edge.check_model import _package_handoff, _real_events, run_fixture


class ModelRunnerTests(unittest.TestCase):
    def test_fixture_has_expected_energy_and_separate_artifacts(self):
        with tempfile.TemporaryDirectory() as temp:
            config = load_config(env_path=Path(temp) / "empty.env")
            config["paths"]["runs_dir"] = Path(temp)
            result = run_fixture(config)
            self.assertEqual(result["data_mode"], "fixture")
            self.assertAlmostEqual(result["total_delivered_energy_kwh"], 7)
            self.assertAlmostEqual(result["peak_power_kw"], 6)
            self.assertTrue((Path(temp) / "chapter9/fixture/example_plan.json").is_file())
            sessions = [json.loads(line) for line in (Path(temp) / "chapter9/fixture/sessions.jsonl").read_text(encoding="utf-8").splitlines()]
            actual = {s["session_id"]: s["delivered_energy_kwh"] for s in sessions}
            self.assertEqual(set(actual), {"fixture_A", "fixture_B", "fixture_C"})
            for sid, expected in {"fixture_A": 2, "fixture_B": 4, "fixture_C": 1}.items():
                self.assertAlmostEqual(actual[sid], expected, places=9)

    def test_real_replay_never_silently_uses_fixture_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            config = load_config(env_path=Path(temp) / "empty.env")
            config["data_mode"] = "fixture"
            with self.assertRaises(ValueError):
                _real_events(config)

    def test_changed_raw_input_is_rejected_before_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            config = load_config(env_path=Path(temp) / "empty.env")
            raw = Path(temp) / "changed.json"
            raw.write_text("[]", encoding="utf-8")
            config["paths"]["raw_data"] = raw
            manifest = Path(temp) / "manifest.json"
            manifest.write_text(json.dumps({"status": "complete", "source_sha256": "0" * 64}), encoding="utf-8")
            config["paths"]["manifest"] = manifest
            with self.assertRaises(ValueError):
                _real_events(config)

    def test_handoff_package_has_only_A_sources_and_artificial_examples(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            (output / "fixture").mkdir()
            for name in ("example_snapshot.json", "example_plan.json", "example_execution_report.json"):
                (output / "fixture" / name).write_text("{}", encoding="utf-8")
            (output / "model_check.md").write_text("# Test acceptance", encoding="utf-8")
            sentinel = "fake-token-" + output.name
            (output / ".env").write_text("ACN_TOKEN=" + sentinel, encoding="utf-8")
            archive = _package_handoff(output)
            with ZipFile(archive) as package:
                names = set(package.namelist())
                self.assertIn("src/edge/engine.py", names)
                self.assertIn("examples/example_plan.json", names)
                self.assertFalse(any(".env" in name or ".venv" in name or "data/raw/" in name
                                     or name.startswith("src/algorithms/") or name.startswith("src/cloud/") for name in names))
                self.assertFalse(any(sentinel.encode() in package.read(name) for name in names))


if __name__ == "__main__":
    unittest.main()
