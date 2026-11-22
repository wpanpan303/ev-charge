"""验证统一配置真正控制清洗输入、产物路径和同步目标，而非只改变摘要。"""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import yaml

from src.common import config as config_module
from src.data import normalize as normalizer
from test_normalize import request, session


class ProjectIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        original = config_module.PROJECT_ROOT
        self.base = self.root / "config/base.yaml"
        self.data = self.root / "config/data.yaml"
        self.base.write_bytes((original / "config/base.yaml").read_bytes())
        self.data.write_bytes((original / "config/data.yaml").read_bytes())
        default = self.root / "data/raw/acn_caltech_raw.json"
        default.parent.mkdir(parents=True)
        default.write_text(json.dumps([session(sid="default", inputs=[request()])]), encoding="utf-8")
        self.alternative = self.root / "data/raw/other.json"
        self.alternative.write_text(json.dumps([session(sid="env-source", inputs=[request()])]), encoding="utf-8")
        (self.root / ".env").write_text("ACN_TOKEN=FAKE_DO_NOT_OUTPUT\nEV_RAW_DATA_PATH=data/raw/other.json\nEV_DATASET_PATH=data/custom/events-custom.jsonl\n", encoding="utf-8")

    def run_main(self, *args):
        with ExitStack() as stack:
            stack.enter_context(mock.patch.object(config_module, "PROJECT_ROOT", self.root))
            stack.enter_context(mock.patch.object(normalizer, "PROJECT_ROOT", self.root))
            stack.enter_context(mock.patch.dict(os.environ, {}, clear=True))
            stack.enter_context(mock.patch("sys.argv", ["normalize", "--config", str(self.base), *args]))
            output = stack.enter_context(redirect_stdout(io.StringIO()))
            normalizer.main()
            self.assertNotIn("FAKE_DO_NOT_OUTPUT", output.getvalue())

    def test_env_selects_actual_input_and_custom_event_file(self):
        before = self.alternative.read_bytes()
        self.run_main("--audit")
        events = [json.loads(line) for line in (self.root / "data/custom/events-custom.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual({e["session_id"] for e in events}, {"env-source"})
        manifest = json.loads((self.root / "data/raw/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["source_file"], "other.json")
        self.assertEqual(manifest["outputs"]["events.jsonl"]["path"], "data/custom/events-custom.jsonl")
        self.assertTrue((self.root / "data/processed/history.jsonl").is_file())
        self.assertEqual(self.alternative.read_bytes(), before)

    def test_explicit_cli_input_and_tolerance_override_config(self):
        explicit = self.root / "explicit.json"
        explicit.write_text(json.dumps([session(sid="cli-source", inputs=[request()])]), encoding="utf-8")
        self.run_main("--input", str(explicit), "--early-input-tolerance-seconds", "1.5")
        events = [json.loads(line) for line in (self.root / "data/custom/events-custom.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual({e["session_id"] for e in events}, {"cli-source"})
        summary = json.loads((self.root / "data/processed/audit_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["early_input_tolerance_seconds"], 1.5)

    def test_sync_changes_data_queries_only_not_model_file(self):
        raw = {"_meta": {"site": "caltech", "start": "2019-05-01T09:00:00Z", "end": "2019-05-01T12:00:00Z"},
               "_items": [session(inputs=[request()])]}
        self.alternative.write_text(json.dumps(raw), encoding="utf-8")
        before_base = self.base.read_bytes()
        before_data = yaml.safe_load(self.data.read_text(encoding="utf-8"))
        self.run_main("--sync-config")
        after = yaml.safe_load(self.data.read_text(encoding="utf-8"))
        self.assertEqual(self.base.read_bytes(), before_base)
        self.assertEqual(after["acn"]["start_time_utc"], "2019-05-01T09:00:00Z")
        self.assertEqual(after["acn"]["end_time_utc"], "2019-05-01T12:00:00Z")
        before_data["acn"]["start_time_utc"], before_data["acn"]["end_time_utc"] = after["acn"]["start_time_utc"], after["acn"]["end_time_utc"]
        self.assertEqual(after, before_data)


if __name__ == "__main__":
    unittest.main()
