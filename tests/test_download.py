"""下载器的分页、来源凭证和失败边界；全部HTTP响应均为人工构造。"""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import requests

from src.common.config import load_config
from src.data import download
from src.data.normalize import normalize


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="acn-download-test-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        with patch.dict(os.environ, {}, clear=True):
            self.config = load_config(env_path=self.root / "absent.env")
        self.config["project_root"] = self.root
        self.target = self.root / "raw" / "downloaded.json"
        self.config["paths"]["raw_data"] = self.target
        self.config["acn"]["start_time_utc"] = "2019-05-01T00:00:00Z"
        self.config["acn"]["end_time_utc"] = "2019-05-02T00:00:00Z"
        self.token = "unit-test-token-not-a-real-credential"
        self.environment = patch.dict(os.environ, {"ACN_TOKEN": self.token}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.client = Mock()
        self.plan = download.query_plan(self.config)

    @staticmethod
    def row(sid="s1", arrival="Wed, 01 May 2019 00:00:00 GMT", energy=1):
        return {"sessionID": sid, "stationID": "station-" + sid, "connectionTime": arrival,
                "disconnectTime": "Thu, 02 May 2019 02:00:00 GMT",
                "timezone": "America/Los_Angeles", "kWhDelivered": energy, "userInputs": []}

    def href(self, page=2, **overrides):
        values = dict(self.plan["parameters"], page=str(page))
        values.update(overrides)
        return "sessions/caltech?" + urlencode(values)

    @staticmethod
    def response(rows, total=1, page=1, next_href=None):
        payload = {"_items": rows, "_meta": {"total": total, "page": page}, "_links": {}}
        if next_href is not None:
            payload["_links"]["next"] = {"href": next_href}
        response = Mock()
        response.status_code = 200
        response.content = json.dumps(payload, ensure_ascii=False, indent=4).encode("utf-8") + b"\n"
        return response

    def assert_no_artifacts(self):
        self.assertFalse(self.target.exists())
        self.assertFalse(self.target.with_name(self.target.name + ".source.json").exists())
        self.assertFalse(self.target.with_name(self.target.name + ".pages").exists())
        if self.target.parent.exists():
            self.assertEqual(list(self.target.parent.glob(".acn-download-*")), [])

    def test_two_pages_auth_raw_bytes_hashes_and_normalizer_compatibility(self):
        first = self.response([self.row()], total=2, next_href=self.href())
        second = self.response([self.row("s2", "Wed, 01 May 2019 23:59:59 GMT")], total=2, page=2)
        self.client.get.side_effect = [first, second]
        result = download.download(self.config, session=self.client)
        self.assertEqual(result["record_count"], 2)
        self.assertEqual(result["page_count"], 2)
        raw = self.target.read_bytes()
        aggregate = json.loads(raw)
        self.assertEqual(aggregate["_meta"]["connection_time_interval"], "[start,end)")
        normalized = normalize(aggregate)
        self.assertEqual(normalized["summary"]["accepted_session_count"], 2)
        self.assertEqual(normalized["summary"]["query_window_utc"]["start_utc"], "2019-05-01T00:00:00Z")
        receipt = json.loads(Path(result["source_file"]).read_text(encoding="utf-8"))
        self.assertEqual(receipt["raw_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertTrue(receipt["pagination_complete"])
        self.assertNotIn(self.token, json.dumps(result) + json.dumps(receipt) + raw.decode())
        for original, page in zip([first, second], receipt["pages"]):
            page_bytes = (Path(result["pages_directory"]) / page["filename"]).read_bytes()
            self.assertEqual(page_bytes, original.content)
            self.assertEqual(hashlib.sha256(page_bytes).hexdigest(), page["sha256"])
            original.close.assert_called_once()
        for call in self.client.get.call_args_list:
            self.assertEqual(call.kwargs["auth"], (self.token, ""))
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertEqual(call.kwargs["timeout"], 30)

    def test_query_rejects_nonofficial_roots_before_loading_token_or_connecting(self):
        for base in ("https://other.example/api/v1", "https://ev.caltech.edu/other",
                     "https://ev.caltech.edu:8443/api/v1", "http://ev.caltech.edu/api/v1"):
            with self.subTest(base=base), patch.object(download, "load_token") as token:
                self.config["acn"]["api_base_url"] = base
                with self.assertRaisesRegex(download.DownloadError, "官方"):
                    download.download(self.config, session=self.client)
                token.assert_not_called()
                self.client.get.assert_not_called()
                self.assert_no_artifacts()

    def test_query_uses_half_open_window_and_minimum_inclusive(self):
        self.config["acn"]["minimum_energy_kwh"] = 0
        plan = download.query_plan(self.config)
        where = plan["parameters"]["where"]
        self.assertIn('connectionTime >= "Wed, 01 May 2019 00:00:00 GMT"', where)
        self.assertIn('connectionTime < "Thu, 02 May 2019 00:00:00 GMT"', where)
        self.assertNotIn("connectionTime <=", where)
        self.assertIn("kWhDelivered >= 0", where)
        self.client.get.return_value = self.response([self.row(energy=0)])
        self.assertEqual(download.download(self.config, session=self.client)["record_count"], 1)

    def test_response_at_exclusive_end_is_rejected_without_silent_filtering(self):
        self.client.get.return_value = self.response([self.row(arrival="Thu, 02 May 2019 00:00:00 GMT")])
        with self.assertRaisesRegex(download.DownloadError, "窗口"):
            download.download(self.config, session=self.client)
        self.assert_no_artifacts()

    def test_missing_token_does_not_connect_or_create_output_directory(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(download.DownloadError, "ACN_TOKEN"):
            download.download(self.config, session=self.client)
        self.client.get.assert_not_called()
        self.assertFalse(self.target.parent.exists())

    def test_process_token_precedes_local_file_and_blank_process_falls_back(self):
        (self.root / ".env").write_text("ACN_TOKEN=local-test-token\n", encoding="utf-8")
        with patch.dict(os.environ, {"ACN_TOKEN": " process-test-token "}, clear=True):
            self.assertEqual(download.load_token(self.root), "process-test-token")
            self.assertEqual(os.environ["ACN_TOKEN"], " process-test-token ")
        with patch.dict(os.environ, {"ACN_TOKEN": " "}, clear=True):
            self.assertEqual(download.load_token(self.root), "local-test-token")
            self.assertEqual(os.environ["ACN_TOKEN"], " ")

    def test_http_auth_error_body_is_never_echoed_or_persisted(self):
        response = Mock(status_code=401, content=("rejected:" + self.token).encode())
        self.client.get.return_value = response
        with self.assertRaises(download.DownloadError) as caught:
            download.download(self.config, session=self.client)
        self.assertNotIn(self.token, str(caught.exception))
        self.assert_no_artifacts()

    def test_network_error_cli_redacts_exception_and_returns_failure(self):
        self.client.get.side_effect = requests.Timeout("secret=" + self.token)
        output, errors = io.StringIO(), io.StringIO()
        with patch.object(download, "load_config", return_value=self.config), \
                patch.object(download.requests, "Session", return_value=self.client), \
                redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(download.main([]), 1)
        self.assertNotIn(self.token, output.getvalue() + errors.getvalue())
        self.assertIn("网络", errors.getvalue())
        self.client.close.assert_called_once()
        self.assert_no_artifacts()

    def test_redirect_is_rejected_without_following_or_echoing_body(self):
        self.client.get.return_value = Mock(status_code=302, content=self.token.encode())
        with self.assertRaises(download.DownloadError):
            download.download(self.config, session=self.client)
        self.assertEqual(self.client.get.call_count, 1)
        self.assert_no_artifacts()

    def test_next_link_must_stay_at_same_https_origin_and_endpoint(self):
        bad_links = ["https://other.example/api/v1/" + self.href(),
                     "http://ev.caltech.edu/api/v1/" + self.href(),
                     "https://ev.caltech.edu:8443/api/v1/" + self.href(),
                     "https://user:password@ev.caltech.edu/api/v1/" + self.href(),
                     self.href().replace("sessions/caltech", "sessions/jpl")]
        for href in bad_links:
            with self.subTest(href=href):
                self.client.reset_mock()
                self.client.get.return_value = self.response([self.row()], total=2, next_href=href)
                with self.assertRaises(download.DownloadError):
                    download.download(self.config, session=self.client)
                self.assertEqual(self.client.get.call_count, 1)
                self.assert_no_artifacts()

    def test_next_link_cannot_change_query_or_add_unapproved_parameters(self):
        for override in ({"where": "kWhDelivered > 100"}, {"sort": "-connectionTime"},
                         {"token": self.token}, {"max_results": "100"}):
            with self.subTest(parameter=next(iter(override))):
                self.client.get.return_value = self.response([self.row()], total=2, next_href=self.href(**override))
                with self.assertRaisesRegex(download.DownloadError, "查询条件"):
                    download.download(self.config, session=self.client)
                self.assert_no_artifacts()

    def test_pagination_loop_and_skipped_pages_fail(self):
        for page in (1, 3):
            with self.subTest(page=page):
                self.client.get.return_value = self.response([self.row()], total=2, next_href=self.href(page))
                with self.assertRaisesRegex(download.DownloadError, "循环或遗漏"):
                    download.download(self.config, session=self.client)
                self.assert_no_artifacts()

    def test_page_limit_does_not_commit_partial_download(self):
        self.client.get.return_value = self.response([self.row()], total=2, next_href=self.href())
        with self.assertRaisesRegex(download.DownloadError, "上限"):
            download.download(self.config, session=self.client, max_pages=1)
        self.assert_no_artifacts()

    def test_claimed_total_mismatch_fails_instead_of_saving_partial_json(self):
        self.client.get.return_value = self.response([self.row()], total=2)
        with self.assertRaisesRegex(download.DownloadError, "总数不一致"):
            download.download(self.config, session=self.client)
        self.assert_no_artifacts()

    def test_total_changed_between_pages_fails(self):
        self.client.get.side_effect = [self.response([self.row()], total=2, next_href=self.href()),
                                       self.response([self.row("s2")], total=3, page=2)]
        with self.assertRaisesRegex(download.DownloadError, "发生变化"):
            download.download(self.config, session=self.client)
        self.assert_no_artifacts()

    def test_duplicate_sessions_across_pages_are_not_silently_deduplicated(self):
        self.client.get.side_effect = [self.response([self.row()], total=2, next_href=self.href()),
                                       self.response([self.row()], total=2, page=2)]
        with self.assertRaisesRegex(download.DownloadError, "重复sessionID"):
            download.download(self.config, session=self.client)
        self.assert_no_artifacts()

    def test_existing_raw_source_or_pages_are_never_overwritten(self):
        self.target.parent.mkdir()
        for path in [self.target, self.target.with_name(self.target.name + ".source.json"),
                     self.target.with_name(self.target.name + ".pages")]:
            with self.subTest(name=path.name):
                path.write_bytes(b"old data sentinel")
                with self.assertRaisesRegex(download.DownloadError, "拒绝覆盖"):
                    download.download(self.config, session=self.client)
                self.assertEqual(path.read_bytes(), b"old data sentinel")
                path.unlink()
        self.client.get.assert_not_called()

    def test_publish_failure_rolls_back_only_its_own_new_artifacts(self):
        self.client.get.return_value = self.response([self.row()])
        self.root.joinpath("keep.json").write_bytes(b"keep existing unrelated data")
        original_link = os.link
        calls = []

        def fail_second_link(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise OSError("injected failure containing " + self.token)
            return original_link(source, target)

        with patch.object(download.os, "link", side_effect=fail_second_link), \
                self.assertRaises(download.DownloadError) as caught:
            download.download(self.config, session=self.client)
        self.assertNotIn(self.token, str(caught.exception))
        self.assertEqual((self.root / "keep.json").read_bytes(), b"keep existing unrelated data")
        self.assert_no_artifacts()

    def test_output_is_anchored_at_project_and_does_not_change_default_path(self):
        self.client.get.return_value = self.response([self.row()])
        result = download.download(self.config, "alternate/api.json", session=self.client)
        self.assertEqual(Path(result["raw_file"]), self.root / "alternate" / "api.json")
        self.assertEqual(self.config["paths"]["raw_data"], self.target)
        self.assertFalse(self.target.exists())

    def test_timeseries_plan_uses_ts_endpoint_and_single_record_pages(self):
        self.config["acn"]["include_timeseries"] = True
        plan = download.query_plan(self.config)
        self.assertEqual(plan["endpoint"], "https://ev.caltech.edu/api/v1/sessions/caltech/ts")
        self.assertEqual(plan["parameters"]["max_results"], "1")

    def test_dry_run_and_check_config_do_not_load_token_or_connect(self):
        self.config["ACN_TOKEN"] = self.token
        for flag in ("--dry-run", "--check-config"):
            with self.subTest(flag=flag), patch.object(download, "load_config", return_value=self.config), \
                    patch.object(download, "load_token") as token, \
                    patch.object(download.requests, "Session") as client, \
                    redirect_stdout(io.StringIO()) as output:
                self.assertEqual(download.main([flag]), 0)
            token.assert_not_called()
            client.assert_not_called()
            self.assertNotIn(self.token, output.getvalue())
            self.assertFalse(self.target.parent.exists())

    def test_malformed_json_and_empty_queries_leave_no_artifacts(self):
        malformed = Mock(status_code=200, content=("not JSON " + self.token).encode())
        for response in (malformed, self.response([], total=0)):
            with self.subTest(empty=response is not malformed):
                self.client.get.return_value = response
                with self.assertRaises(download.DownloadError) as caught:
                    download.download(self.config, session=self.client)
                self.assertNotIn(self.token, str(caught.exception))
                self.assert_no_artifacts()


if __name__ == "__main__":
    unittest.main()
