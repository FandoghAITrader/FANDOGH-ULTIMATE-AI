import ast
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from paper_watchdog import (
    artifact_exists,
    dispatch_execution_watchdog,
    evaluate_schedule_health,
    evaluate_monitored_workflows,
    should_send_alert,
)


class PaperWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)

    def test_github_outputs_and_telegram_message_use_real_newlines(self):
        source = (Path(__file__).resolve().parents[1] / "paper_watchdog.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        string_values = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        self.assertIn("alert=false\n", string_values)
        self.assertNotIn(r"alert=false\n", string_values)
        self.assertTrue(any(value.startswith("🚨 FANDOGH ULTIMATE AI — PAPER WATCHDOG\n") for value in string_values))
        self.assertFalse(any(value.startswith(r"🚨 FANDOGH ULTIMATE AI — PAPER WATCHDOG\n") for value in string_values))


    def test_watchdog_workflow_uploads_hidden_dedup_marker(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "paper_watchdog.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("path: .paper-watchdog-alert", workflow)
        self.assertIn("include-hidden-files: true", workflow)
        self.assertIn("push:", workflow)
        self.assertIn('"paper_watchdog.py"', workflow)

    def test_artifact_lookup_scans_beyond_old_ten_page_limit(self):
        def fake_request(url, token):
            page = int(url.rsplit("page=", 1)[1])
            if page <= 10:
                return {"artifacts": [{"name": f"other-{page}", "expired": False}] * 100}
            if page == 11:
                return {"artifacts": [{"name": "target-alert", "expired": False}]}
            raise AssertionError("lookup should stop after the short page")

        with patch("paper_watchdog._request_json", side_effect=fake_request):
            self.assertTrue(artifact_exists("owner/repo", "token", "target-alert"))

    def test_artifact_lookup_rejects_malformed_response(self):
        with patch("paper_watchdog._request_json", return_value={"unexpected": []}):
            with self.assertRaises(RuntimeError):
                artifact_exists("owner/repo", "token", "target-alert")

    def test_dedup_lookup_failure_sends_alert_instead_of_suppressing(self):
        with patch("paper_watchdog.artifact_exists", side_effect=RuntimeError("API unavailable")):
            self.assertTrue(should_send_alert("owner/repo", "token", "alert-key"))

    def test_existing_dedup_marker_suppresses_duplicate_alert(self):
        with patch("paper_watchdog.artifact_exists", return_value=True):
            self.assertFalse(should_send_alert("owner/repo", "token", "alert-key"))

    def test_missing_dedup_marker_allows_alert(self):
        with patch("paper_watchdog.artifact_exists", return_value=False):
            self.assertTrue(should_send_alert("owner/repo", "token", "alert-key"))

    def test_orderbook_stale_is_not_masked_by_healthy_candle_archive(self):
        healthy = [{"id": 101, "event": "schedule", "status": "completed",
                    "conclusion": "success",
                    "created_at": (self.now - timedelta(minutes=5)).isoformat()}]
        stale = [{"id": 99, "event": "schedule", "status": "completed",
                  "conclusion": "success",
                  "created_at": (self.now - timedelta(minutes=40)).isoformat()}]
        result = evaluate_monitored_workflows({
            "Toobit Order Book archive": stale,
            "Toobit candle/mark archive": healthy,
        }, now=self.now)
        self.assertTrue(result["stale"])
        self.assertIn("Toobit Order Book archive", result["stale_workflows"])
        self.assertNotIn("Toobit candle/mark archive", result["stale_workflows"])

    def test_all_monitored_workflows_healthy(self):
        recent = [{"id": 102, "event": "schedule", "status": "completed",
                   "conclusion": "success",
                   "created_at": (self.now - timedelta(minutes=3)).isoformat()}]
        result = evaluate_monitored_workflows({
            "PAPER analysis": recent,
            "Toobit Order Book archive": recent,
            "Toobit candle/mark archive": recent,
        }, now=self.now)
        self.assertFalse(result["stale"])

    def test_recent_success_is_healthy(self):
        runs = [{
            "id": 11,
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=8)).isoformat(),
        }]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertFalse(result["stale"])
        self.assertEqual(result["last_success_id"], 11)

    def test_stale_success_returns_deterministic_alert_key(self):
        runs = [{
            "id": 12,
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=35)).isoformat(),
        }]
        first = evaluate_schedule_health(runs, now=self.now)
        second = evaluate_schedule_health(runs, now=self.now)
        self.assertTrue(first["stale"])
        self.assertEqual(first["alert_key"], second["alert_key"])
        self.assertEqual(first["last_success_id"], 12)

    def test_recent_in_progress_run_prevents_false_overdue_alert(self):
        runs = [
            {
                "id": 13,
                "event": "schedule",
                "status": "in_progress",
                "conclusion": None,
                "created_at": (self.now - timedelta(minutes=4)).isoformat(),
            },
            {
                "id": 12,
                "event": "schedule",
                "status": "completed",
                "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=10)).isoformat(),
            },
        ]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertFalse(result["stale"])
        self.assertEqual(result["reason"], "scheduled run is currently in progress")

    def test_recent_success_does_not_hide_a_missed_schedule_interval(self):
        runs = [
            {"id": 13, "event": "schedule", "status": "in_progress",
             "conclusion": None, "created_at": (self.now - timedelta(minutes=4)).isoformat()},
            {"id": 12, "event": "schedule", "status": "completed",
             "conclusion": "success", "created_at": (self.now - timedelta(minutes=10)).isoformat()},
            {"id": 11, "event": "schedule", "status": "completed",
             "conclusion": "success", "created_at": (self.now - timedelta(minutes=40)).isoformat()},
        ]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertTrue(result["stale"])
        self.assertEqual(result["reason"], "missed scheduled-run interval")
        self.assertEqual(result["cadence_gap_count"], 1)
        self.assertEqual(result["max_cadence_gap_minutes"], 30.0)
        self.assertIn("cadence", result["alert_key"])

    def test_same_cadence_gap_keeps_one_alert_identity_across_reminder_buckets(self):
        runs = [
            {"id": 20, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=100)).isoformat()},
            {"id": 21, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=60)).isoformat()},
        ]
        first = evaluate_schedule_health(runs, now=self.now)
        later = evaluate_schedule_health(
            runs, now=self.now + timedelta(minutes=30)
        )
        self.assertTrue(first["stale"])
        self.assertTrue(later["stale"])
        self.assertEqual(first["reason"], "missed scheduled-run interval")
        self.assertEqual(first["alert_key"], later["alert_key"])

    def test_different_cadence_gap_has_a_different_alert_identity(self):
        runs_a = [
            {"id": 30, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=100)).isoformat()},
            {"id": 31, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=60)).isoformat()},
        ]
        runs_b = [
            {"id": 32, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=90)).isoformat()},
            {"id": 33, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=50)).isoformat()},
        ]
        first = evaluate_schedule_health(runs_a, now=self.now)
        second = evaluate_schedule_health(runs_b, now=self.now)
        self.assertNotEqual(first["alert_key"], second["alert_key"])

    def test_new_gap_changes_alert_identity_even_when_first_gap_is_unchanged(self):
        first_gap = [
            {"id": 40, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=120)).isoformat()},
            {"id": 41, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=90)).isoformat()},
        ]
        second_gap = first_gap + [
            {"id": 42, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=40)).isoformat()},
            {"id": 43, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=10)).isoformat()},
        ]
        first = evaluate_schedule_health(first_gap, now=self.now)
        second = evaluate_schedule_health(second_gap, now=self.now)
        self.assertTrue(first["stale"])
        self.assertTrue(second["stale"])
        self.assertNotEqual(first["alert_key"], second["alert_key"])

    def test_expiring_older_gap_does_not_reissue_alert_for_newest_gap(self):
        older = [
            {"id": 50, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(hours=5, minutes=40)).isoformat()},
            {"id": 51, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(hours=5, minutes=10)).isoformat()},
        ]
        newest = [
            {"id": 52, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(hours=2)).isoformat()},
            {"id": 53, "event": "schedule", "status": "completed",
             "conclusion": "success",
             "created_at": (self.now - timedelta(hours=1, minutes=30)).isoformat()},
        ]
        first = evaluate_schedule_health(older + newest, now=self.now)
        later = evaluate_schedule_health(
            older + newest, now=self.now + timedelta(hours=2)
        )
        self.assertTrue(first["stale"])
        self.assertTrue(later["stale"])
        self.assertEqual(first["alert_key"], later["alert_key"])

    def test_schedule_gap_crossing_six_hour_window_boundary_is_detected(self):
        runs = [{
            "id": 1, "event": "schedule", "status": "completed",
            "conclusion": "success",
            "created_at": (self.now - timedelta(hours=6, minutes=5)).isoformat(),
        }]
        for index in range(66):
            created = self.now - timedelta(hours=5, minutes=30) + timedelta(minutes=5 * index)
            runs.append({
                "id": 2 + index, "event": "schedule",
                "status": "completed", "conclusion": "success",
                "created_at": created.isoformat(),
            })
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertTrue(result["stale"])
        self.assertEqual(result["reason"], "missed scheduled-run interval")
        self.assertEqual(result["cadence_gap_count"], 1)
        self.assertEqual(result["max_cadence_gap_minutes"], 35.0)

    def test_regular_recent_runs_with_active_run_do_not_trigger_cadence_alert(self):
        runs = [
            {"id": 13, "event": "schedule", "status": "in_progress",
             "conclusion": None, "created_at": (self.now - timedelta(minutes=4)).isoformat()},
            {"id": 12, "event": "schedule", "status": "completed",
             "conclusion": "success", "created_at": (self.now - timedelta(minutes=10)).isoformat()},
        ]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertFalse(result["stale"])
        self.assertEqual(result["reason"], "scheduled run is currently in progress")
        self.assertEqual(result["cadence_gap_count"], 0)

    def test_no_successful_run_is_stale(self):
        runs = [{
            "id": 14,
            "event": "schedule",
            "status": "completed",
            "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=25)).isoformat(),
        }]
        result = evaluate_schedule_health(runs, now=self.now)
        self.assertTrue(result["stale"])
        self.assertIsNone(result["last_success_id"])


    def test_empty_http_204_dispatch_response_is_accepted(self):
        from paper_watchdog import _request_json

        class EmptyResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, traceback):
                return False

            def read(self):
                return b""

        with patch("paper_watchdog.urlopen", return_value=EmptyResponse()):
            self.assertIsNone(
                _request_json(
                    "https://api.github.com/repos/owner/repo/actions/workflows/execution-watchdog.yml/dispatches",
                    "token",
                    method="POST",
                    payload={"ref": "main"},
                )
            )

    def test_dispatch_execution_watchdog_uses_guarded_workflow_dispatch(self):
        from paper_watchdog import GITHUB_API

        with patch("paper_watchdog._request_json") as request:
            dispatch_execution_watchdog("owner/repo", "token")
        request.assert_called_once_with(
            f"{GITHUB_API}/repos/owner/repo/actions/workflows/execution-watchdog.yml/dispatches",
            "token",
            method="POST",
            payload={"ref": "main"},
        )

    def test_healthy_watchdog_does_not_dispatch_recovery(self):
        import os
        import tempfile
        from datetime import datetime, timezone
        from unittest.mock import patch
        from pathlib import Path
        from paper_watchdog import main

        now = datetime.now(timezone.utc).isoformat()
        healthy_runs = {
            "workflow_runs": [{
                "id": 100,
                "event": "schedule",
                "status": "completed",
                "conclusion": "success",
                "created_at": now,
                "run_started_at": now,
                "updated_at": now,
            }]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = str(Path(temp_dir) / "output.txt")
            with patch.dict(os.environ, {
                "GITHUB_REPOSITORY": "owner/repo",
                "GH_TOKEN": "token",
                "BOT_TOKEN": "bot",
                "CHAT_ID": "chat",
                "GITHUB_OUTPUT": output_path,
            }), patch("paper_watchdog._request_json", return_value=healthy_runs), \
                 patch("paper_watchdog.dispatch_execution_watchdog") as dispatch, \
                 patch("paper_watchdog.send_telegram_alert") as send:
                main()

        dispatch.assert_not_called()
        send.assert_not_called()

    def test_main_sends_once_and_persists_marker_before_suppressing_repeat(self):
        import os
        import tempfile
        from paper_watchdog import main

        stale_runs = {
            "workflow_runs": [{
                "id": 1,
                "event": "schedule",
                "status": "completed",
                "conclusion": "failure",
                "created_at": "2020-01-01T00:00:00Z",
            }]
        }
        original_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as temp_dir:
            try:
                os.chdir(temp_dir)
                output_path = os.path.join(temp_dir, "github-output.txt")
                with patch.dict(os.environ, {
                    "GITHUB_REPOSITORY": "owner/repo",
                    "GH_TOKEN": "github-token",
                    "BOT_TOKEN": "telegram-token",
                    "CHAT_ID": "chat-id",
                    "GITHUB_OUTPUT": output_path,
                }), patch("paper_watchdog._request_json", return_value=stale_runs), \
                     patch("paper_watchdog.artifact_exists", side_effect=[False, True]) as lookup, \
                     patch("paper_watchdog.send_telegram_alert") as send, \
                     patch(
                         "paper_watchdog.dispatch_execution_watchdog",
                         side_effect=RuntimeError("dispatch unavailable"),
                     ) as dispatch:
                    main()
                    marker_path = Path(temp_dir) / ".paper-watchdog-alert"
                    self.assertTrue(marker_path.is_file())
                    marker_value = marker_path.read_text(encoding="utf-8").strip()
                    self.assertTrue(marker_value.startswith("fandogh-watchdog-"))
                    main()

                self.assertEqual(send.call_count, 1)
                self.assertEqual(dispatch.call_count, 1)
                self.assertEqual(lookup.call_count, 2)
                self.assertEqual(lookup.call_args_list[0].args[2], lookup.call_args_list[1].args[2])
                output = Path(output_path).read_text(encoding="utf-8")
                self.assertIn("alert=true\n", output)
                self.assertIn(f"artifact_name={marker_value}\n", output)
                self.assertTrue(output.endswith("alert=false\n"))
            finally:
                os.chdir(original_cwd)


if __name__ == "__main__":
    unittest.main(verbosity=2)
