import os
import sys
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from sentinel_report import (\n    apply_orderbook_quality, build_checks, build_collection_checks, build_incidents,\n    fetch_workflow_runs,\n)
from watchdog_supervisor import (
    aggregate_health,
    build_supervisor_report,
    evaluate_component,
    incident_fingerprint,
    remediation_decision,
)


class SentinelSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 29, 0, 0, tzinfo=timezone.utc)

    def test_all_fresh_healthy_checks_are_healthy(self):
        checks = [
            {"name": "telegram", "status": "healthy", "observed_at": self.now.isoformat(), "max_age_seconds": 60},
            {"name": "market_data", "status": "healthy", "observed_at": self.now.isoformat(), "max_age_seconds": 120},
        ]
        self.assertEqual(aggregate_health(checks, self.now)["overall"], "healthy")

    def test_unknown_or_missing_checks_never_count_as_healthy(self):
        self.assertEqual(aggregate_health([], self.now)["overall"], "unknown")
        self.assertEqual(aggregate_health([{"name": "unknown"}], self.now)["overall"], "unknown")
        self.assertEqual(aggregate_health([
            {"name": "good", "status": "healthy"},
            {"name": "not_measured", "status": "unknown"},
        ], self.now)["overall"], "degraded")

    def test_stale_healthy_check_is_degraded(self):
        old = self.now - timedelta(seconds=121)
        result = evaluate_component({
            "name": "depth_archive", "status": "healthy",
            "observed_at": old.isoformat(), "max_age_seconds": 120,
        }, self.now)
        self.assertTrue(result["stale"])
        self.assertEqual(result["status"], "degraded")

    def test_failed_check_makes_overall_failed(self):
        result = aggregate_health([
            {"name": "data", "status": "healthy"},
            {"name": "risk", "status": "failed", "severity": "high"},
        ], self.now)
        self.assertEqual(result["overall"], "failed")
        self.assertEqual(result["worst_component"], "risk")

    def test_invalid_status_is_unknown_not_healthy(self):
        result = evaluate_component({"name": "module", "status": "greenish"}, self.now)
        self.assertEqual(result["status"], "unknown")

    def test_archive_retry_policy_is_narrow_and_never_executes(self):
        decision = remediation_decision(
            "Toobit Perpetual Order Book Archive", "schedule", "main",
            "failure", 1, 120, "retry_failed_jobs",
        )
        self.assertEqual(decision["decision"], "eligible_for_bounded_retry")
        self.assertFalse(decision["execute"])

    def test_archive_retry_rejects_repeated_attempt_old_run_and_manual_event(self):
        base = ("Toobit Low-Timeframe Candle Archive", "schedule", "main", "failure", 1, 120)
        self.assertEqual(remediation_decision(*base[:-2], 2, 120)["decision"], "diagnose_only")
        self.assertEqual(remediation_decision(*base[:-1], 901)["decision"], "diagnose_only")
        self.assertEqual(remediation_decision(base[0], "workflow_dispatch", *base[2:])["decision"], "diagnose_only")

    def test_paper_workflow_never_gets_auto_retry(self):
        result = remediation_decision(
            "FANDOGH ULTIMATE AI", "schedule", "main", "failure", 1, 60,
            "retry_failed_jobs",
        )
        self.assertEqual(result["decision"], "diagnose_and_prepare_pr")
        self.assertFalse(result["execute"])

    def test_forbidden_actions_are_blocked(self):
        for action in ("place_order", "enable_live_trading", "ingest_spot_data",
                       "release_quarantined_risk", "force_push"):
            with self.subTest(action=action):
                result = remediation_decision("unknown", "schedule", "main",
                                              "failure", 1, 10, action)
                self.assertEqual(result["decision"], "blocked")

    def test_incident_fingerprint_is_stable_and_distinguishes_runs(self):
        incident = {"kind": "failed_run", "run_id": 12, "conclusion": "failure"}
        self.assertEqual(incident_fingerprint(incident), incident_fingerprint(dict(incident)))
        self.assertNotEqual(incident_fingerprint(incident),
                            incident_fingerprint(dict(incident, run_id=13)))

    def test_report_deduplicates_incidents_and_declares_safety_invariants(self):
        incident = {"kind": "archive_failed", "run_id": 55, "detail": "timeout"}
        report = build_supervisor_report(
            [{"name": "archive", "status": "healthy", "observed_at": self.now.isoformat(),
              "max_age_seconds": 600}],
            [incident, dict(incident)], self.now,
        )
        self.assertEqual(report["product"], "FANDOGH SENTINEL X")
        self.assertEqual(report["incident_count"], 1)
        self.assertFalse(report["autonomous_execution"])
        self.assertFalse(report["paper_state_mutation"])
        self.assertFalse(report["exchange_order_access"])
        self.assertFalse(report["spot_data_allowed"])
        self.assertTrue(report["merge_requires_approval"])



    def test_collector_selects_latest_scheduled_main_run_only(self):
        runs = [
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
             "status": "completed", "conclusion": "failure",
             "created_at": (self.now - timedelta(minutes=8)).isoformat(), "id": 10},
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "main",
             "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 11},
            {"name": "FANDOGH ULTIMATE AI", "event": "workflow_dispatch", "head_branch": "main",
             "status": "completed", "conclusion": "failure",
             "created_at": self.now.isoformat(), "id": 12},
            {"name": "FANDOGH ULTIMATE AI", "event": "schedule", "head_branch": "feature",
             "status": "completed", "conclusion": "failure",
             "created_at": self.now.isoformat(), "id": 13},
        ]
        checks = build_checks(runs, self.now)
        paper = next(item for item in checks if item["name"] == "FANDOGH ULTIMATE AI")
        self.assertEqual(paper["status"], "healthy")
        self.assertIn("run_id=11", paper["detail"])


    def test_collector_monitors_paper_schedule_watchdog_and_detects_staleness(self):
        runs = [{
            "name": "FANDOGH PAPER Schedule Watchdog", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=13)).isoformat(), "id": 47,
            "html_url": "https://github.com/example/run/47",
        }]
        checks = build_checks(runs, self.now)
        watchdog = next(
            item for item in checks
            if item["name"] == "FANDOGH PAPER Schedule Watchdog"
        )
        self.assertEqual(watchdog["status"], "healthy")
        self.assertIn("run_id=47", watchdog["detail"])
        health = aggregate_health(checks, self.now)
        monitored = next(
            item for item in health["components"]
            if item["name"] == "FANDOGH PAPER Schedule Watchdog"
        )
        self.assertEqual(monitored["status"], "degraded")
        self.assertTrue(monitored["stale"])

    def test_missing_paper_schedule_watchdog_is_unknown_not_healthy(self):
        checks = build_checks([], self.now)
        watchdog = next(
            item for item in checks
            if item["name"] == "FANDOGH PAPER Schedule Watchdog"
        )
        self.assertEqual(watchdog["status"], "unknown")

    def test_failed_schedule_and_collection_views_deduplicate_by_run_id(self):
        checks = [
            {
                "name": "Toobit Perpetual Order Book Archive",
                "status": "failed", "severity": "high", "run_id": 901,
                "detail": "scheduled archive failed",
                "evidence_ref": "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/901",
            },
            {
                "name": "Toobit Perpetual Order Book Collection",
                "status": "failed", "severity": "critical", "run_id": 901,
                "detail": "collection failed with quality evidence",
                "evidence_ref": "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/901",
            },
        ]
        with patch.dict(os.environ, {
            "GITHUB_REPOSITORY": "FandoghAITrader/FANDOGH-ULTIMATE-AI"
        }):
            incidents = build_incidents(checks)
        self.assertEqual(len(incidents), 1)
        self.assertEqual(incidents[0]["component"], "Toobit Perpetual Order Book Collection")
        self.assertEqual(incidents[0]["severity"], "critical")

    def test_collection_checks_are_unknown_without_main_branch_runs(self):
        checks = build_collection_checks([], self.now)
        self.assertEqual(
            {item["name"] for item in checks},
            {"Toobit Perpetual Order Book Collection", "Toobit Low-Timeframe Candle Collection"},
        )
        self.assertTrue(all(item["status"] == "unknown" for item in checks))

    def test_collector_reports_missing_workflow_as_unknown(self):
        checks = build_checks([], self.now)
        self.assertTrue(checks)
        self.assertTrue(all(item["status"] == "unknown" for item in checks))

    def test_collector_uses_latest_manual_orderbook_recovery_for_quality(self):
        runs = [
            {"name": "Toobit Perpetual Order Book Archive", "event": "schedule",
             "head_branch": "main", "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=18)).isoformat(), "id": 43},
            {"name": "Toobit Perpetual Order Book Archive", "event": "workflow_dispatch",
             "head_branch": "main", "status": "completed", "conclusion": "success",
             "created_at": (self.now - timedelta(minutes=3)).isoformat(), "id": 44},
        ]
        checks = build_checks(runs, self.now) + build_collection_checks(runs, self.now)
        schedule = next(item for item in checks
                        if item["name"] == "Toobit Perpetual Order Book Archive")
        collection = next(item for item in checks
                          if item["name"] == "Toobit Perpetual Order Book Collection")
        self.assertIn("event=schedule", schedule["detail"])
        self.assertIn("run_id=43", schedule["detail"])
        self.assertTrue(evaluate_component(schedule, self.now)["stale"])
        self.assertEqual(collection["status"], "healthy")
        self.assertIn("event=workflow_dispatch", collection["detail"])
        self.assertIn("run_id=44", collection["detail"])

    def test_collector_uses_latest_manual_candle_recovery_for_quality(self):
        runs = [
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "schedule",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=40)).isoformat(), "id": 52,
            },
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=1)).isoformat(), "id": 53,
            },
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
                "head_branch": "feature/test", "status": "completed", "conclusion": "success",
                "created_at": self.now.isoformat(), "id": 54,
            },
        ]
        checks = build_checks(runs, self.now) + build_collection_checks(runs, self.now)
        schedule = next(item for item in checks
                        if item["name"] == "Toobit Low-Timeframe Candle Archive")
        collection = next(item for item in checks
                          if item["name"] == "Toobit Low-Timeframe Candle Collection")
        self.assertIn("event=schedule", schedule["detail"])
        self.assertIn("run_id=52", schedule["detail"])
        self.assertTrue(evaluate_component(schedule, self.now)["stale"])
        self.assertEqual(collection["status"], "healthy")
        self.assertIn("event=workflow_dispatch", collection["detail"])
        self.assertIn("run_id=53", collection["detail"])

    def test_collector_reports_failed_latest_scheduled_run(self):
        runs = [{
            "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
            "head_branch": "main", "status": "completed", "conclusion": "failure",
            "created_at": self.now.isoformat(), "id": 44,
            "html_url": "https://github.com/example/run/44",
        }]
        checks = build_checks(runs, self.now)
        orderbook = next(item for item in checks
                         if item["name"] == "Toobit Perpetual Order Book Archive")
        self.assertEqual(orderbook["status"], "failed")
        self.assertEqual(orderbook["evidence_ref"], "https://github.com/example/run/44")

    def test_collector_downgrades_queued_workflow_to_degraded(self):
        runs = [{
            "name": "FANDOGH Failure Triage", "event": "schedule",
            "head_branch": "main", "status": "queued", "conclusion": None,
            "created_at": self.now.isoformat(), "id": 45,
        }]
        checks = build_checks(runs, self.now)
        triage = next(item for item in checks if item["name"] == "FANDOGH Failure Triage")
        self.assertEqual(triage["status"], "degraded")


    def test_future_timestamp_is_degraded_not_fresh(self):
        future = self.now + timedelta(minutes=5)
        result = evaluate_component({
            "name": "clock_skew", "status": "healthy",
            "observed_at": future.isoformat(), "max_age_seconds": 600,
        }, self.now)
        self.assertTrue(result["stale"])
        self.assertTrue(result["future_timestamp"])
        self.assertEqual(result["status"], "degraded")

    def test_failed_component_outranks_unknown_even_with_lower_severity(self):
        result = aggregate_health([
            {"name": "unknown_critical", "status": "unknown", "severity": "critical"},
            {"name": "failed_low", "status": "failed", "severity": "low"},
        ], self.now)
        self.assertEqual(result["worst_component"], "failed_low")

    def test_collector_includes_workflow_run_triggered_integrity_audit(self):
        runs = [{
            "name": "Toobit Archive Integrity Audit", "event": "workflow_run",
            "head_branch": "main", "status": "completed", "conclusion": "success",
            "created_at": self.now.isoformat(), "id": 46,
        }]
        checks = build_checks(runs, self.now)
        audit = next(item for item in checks if item["name"] == "Toobit Archive Integrity Audit")
        self.assertEqual(audit["status"], "healthy")
        self.assertIn("event=workflow_run", audit["detail"])


    def test_orderbook_green_workflow_is_degraded_when_artifact_is_sparse(self):
        checks = [{
            "name": "Toobit Perpetual Order Book Collection",
            "status": "healthy", "severity": "high", "detail": "workflow success",
        }]
        report = {
            "overall_status": "INCOMPLETE_OR_STALE_COVERAGE",
            "markets": [
                {"market": "BTC", "status": "SPARSE", "cadence_ok": False,
                 "freshness_ok": True, "depth_quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC"},
                {"market": "XAU", "status": "SPARSE", "cadence_ok": False,
                 "freshness_ok": True, "depth_quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC"},
            ],
        }
        apply_orderbook_quality(checks, report)
        self.assertEqual(checks[0]["status"], "degraded")
        self.assertIn("btc_xau_regular=False", checks[0]["detail"])

    def test_orderbook_is_healthy_only_when_both_market_artifacts_pass(self):
        checks = [{
            "name": "Toobit Perpetual Order Book Collection",
            "status": "healthy", "severity": "high", "detail": "workflow success",
        }]
        report = {
            "overall_status": "INTEGRITY_OK_FRESH_REGULAR",
            "markets": [
                {"market": "BTC", "status": "FRESH_AND_REGULAR", "cadence_ok": True,
                 "freshness_ok": True, "depth_quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC"},
                {"market": "XAU", "status": "FRESH_AND_REGULAR", "cadence_ok": True,
                 "freshness_ok": True, "depth_quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC"},
            ],
        }
        apply_orderbook_quality(checks, report)
        self.assertEqual(checks[0]["status"], "healthy")
        self.assertIn("btc_xau_regular=True", checks[0]["detail"])

    def test_missing_orderbook_artifact_never_confirms_healthy_coverage(self):
        checks = [{
            "name": "Toobit Perpetual Order Book Collection",
            "status": "healthy", "severity": "high", "detail": "workflow success",
        }]
        apply_orderbook_quality(checks, None)
        self.assertEqual(checks[0]["status"], "degraded")
        self.assertIn("quality artifact unavailable", checks[0]["detail"])

    def test_orderbook_integrity_error_is_failed(self):
        checks = [{
            "name": "Toobit Perpetual Order Book Collection",
            "status": "healthy", "severity": "high", "detail": "workflow success",
        }]
        apply_orderbook_quality(checks, {
            "overall_status": "INTEGRITY_ERROR",
            "markets": [],
        })
        self.assertEqual(checks[0]["status"], "failed")
        self.assertEqual(checks[0]["severity"], "critical")


    def test_collector_uses_recent_manual_recovery_for_read_only_archives(self):
        runs = [
            {
                "name": "Toobit Perpetual Order Book Archive", "event": "schedule",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=30)).isoformat(), "id": 50,
            },
            {
                "name": "Toobit Perpetual Order Book Archive", "event": "workflow_dispatch",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=2)).isoformat(), "id": 51,
            },
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "schedule",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=40)).isoformat(), "id": 52,
            },
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=1)).isoformat(), "id": 53,
            },
            {
                "name": "Toobit Low-Timeframe Candle Archive", "event": "workflow_dispatch",
                "head_branch": "feature/test", "status": "completed", "conclusion": "success",
                "created_at": self.now.isoformat(), "id": 54,
            },
        ]
        checks = build_checks(runs, self.now) + build_collection_checks(runs, self.now)
        orderbook_schedule = next(item for item in checks
                                  if item["name"] == "Toobit Perpetual Order Book Archive")
        orderbook_collection = next(item for item in checks
                                     if item["name"] == "Toobit Perpetual Order Book Collection")
        candle_schedule = next(item for item in checks
                               if item["name"] == "Toobit Low-Timeframe Candle Archive")
        candle_collection = next(item for item in checks
                                 if item["name"] == "Toobit Low-Timeframe Candle Collection")
        self.assertTrue(evaluate_component(orderbook_schedule, self.now)["stale"])
        self.assertTrue(evaluate_component(candle_schedule, self.now)["stale"])
        self.assertEqual(orderbook_collection["status"], "healthy")
        self.assertIn("run_id=51", orderbook_collection["detail"])
        self.assertEqual(candle_collection["status"], "healthy")
        self.assertIn("run_id=53", candle_collection["detail"])

    def test_manual_recovery_does_not_replace_paper_scheduled_health(self):
        runs = [
            {
                "name": "FANDOGH ULTIMATE AI", "event": "schedule",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=30)).isoformat(), "id": 55,
            },
            {
                "name": "FANDOGH ULTIMATE AI", "event": "workflow_dispatch",
                "head_branch": "main", "status": "completed", "conclusion": "success",
                "created_at": self.now.isoformat(), "id": 56,
            },
        ]
        checks = build_checks(runs, self.now)
        paper = next(item for item in checks if item["name"] == "FANDOGH ULTIMATE AI")
        # build_checks records the latest qualifying scheduled run; freshness
        # is evaluated by the supervisor layer, not by the collector itself.
        evaluated = evaluate_component(paper, self.now)
        self.assertEqual(evaluated["status"], "degraded")
        self.assertTrue(evaluated["stale"])
        self.assertIn("run_id=55", paper["detail"])

    def test_collector_matches_dual_horizon_signal_runs_by_workflow_path(self):
        runs = [
            {
                "name": "FANDOGH Best PAPER Signal | 37 * * * *",
                "display_title": "FANDOGH Best PAPER Signal | 37 * * * *",
                "path": ".github/workflows/four_hour_best_paper_signal.yml",
                "event": "schedule",
                "head_branch": "main",
                "status": "completed",
                "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=5)).isoformat(),
                "id": 101,
            },
            {
                "name": "FANDOGH Best PAPER Signal | 17 */4 * * *",
                "display_title": "FANDOGH Best PAPER Signal | 17 */4 * * *",
                "path": ".github/workflows/four_hour_best_paper_signal.yml",
                "event": "schedule",
                "head_branch": "main",
                "status": "completed",
                "conclusion": "success",
                "created_at": (self.now - timedelta(minutes=20)).isoformat(),
                "id": 102,
            },
            {
                "name": "FANDOGH Best PAPER Signal | 37 * * * *",
                "display_title": "FANDOGH Best PAPER Signal | 37 * * * *",
                "path": ".github/workflows/four_hour_best_paper_signal.yml",
                "event": "workflow_dispatch",
                "head_branch": "main",
                "status": "completed",
                "conclusion": "success",
                "created_at": self.now.isoformat(),
                "id": 103,
            },
        ]
        checks = build_checks(runs, self.now)
        one_hour = next(
            item for item in checks if item["name"] == "FANDOGH Best PAPER Signal 1H"
        )
        four_hour = next(
            item for item in checks if item["name"] == "FANDOGH Best PAPER Signal 4H"
        )
        self.assertEqual(one_hour["status"], "healthy")
        self.assertIn("run_id=101", one_hour["detail"])
        self.assertEqual(four_hour["status"], "healthy")
        self.assertIn("run_id=102", four_hour["detail"])


    @patch("sentinel_report.github_get")
    def test_run_collection_uses_independent_workflow_windows(self, github_get_mock):
        workflow_listing = {
            "workflows": [
                {
                    "id": 501,
                    "name": "FANDOGH Best 1H and 4H PAPER Signals",
                    "path": ".github/workflows/four_hour_best_paper_signal.yml",
                },
                {
                    "id": 502,
                    "name": "FANDOGH SENTINEL X",
                    "path": ".github/workflows/sentinel_x.yml",
                },
            ]
        }
        four_hour_run = {
            "id": 404,
            "name": "FANDOGH Best PAPER Signal | 17 */4 * * *",
            "display_title": "FANDOGH Best PAPER Signal | 17 */4 * * *",
            "path": ".github/workflows/four_hour_best_paper_signal.yml",
            "event": "schedule",
            "head_branch": "main",
            "status": "completed",
            "conclusion": "success",
            "created_at": self.now.isoformat(),
        }
        sentinel_run = {
            "id": 505,
            "name": "FANDOGH SENTINEL X",
            "event": "schedule",
            "head_branch": "main",
            "status": "completed",
            "conclusion": "success",
            "created_at": self.now.isoformat(),
        }
        github_get_mock.side_effect = [
            workflow_listing,
            {"workflow_runs": [four_hour_run]},
            {"workflow_runs": [sentinel_run]},
        ]

        runs = fetch_workflow_runs(
            "FandoghAITrader/FANDOGH-ULTIMATE-AI", "test-token"
        )

        self.assertEqual({run["id"] for run in runs}, {404, 505})
        requested = [call.args[0] for call in github_get_mock.call_args_list]
        self.assertIn(
            "/repos/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/workflows/501/runs?branch=main&per_page=100",
            requested,
        )
        self.assertIn(
            "/repos/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/workflows/502/runs?branch=main&per_page=100",
            requested,
        )
        self.assertFalse(any(path.endswith("/actions/runs?branch=main&per_page=100") for path in requested))

    @patch("sentinel_report.github_get")
    def test_run_collection_fails_closed_when_workflow_api_fails(self, github_get_mock):
        from urllib.error import URLError

        github_get_mock.side_effect = [
            {
                "workflows": [{
                    "id": 501,
                    "name": "FANDOGH Best 1H and 4H PAPER Signals",
                    "path": ".github/workflows/four_hour_best_paper_signal.yml",
                }]
            },
            URLError("temporary GitHub API outage"),
        ]

        with self.assertRaises(URLError):
            fetch_workflow_runs(
                "FandoghAITrader/FANDOGH-ULTIMATE-AI", "test-token"
            )

    @patch("sentinel_report.github_get")
    def test_run_collection_rejects_malformed_workflow_run_response(self, github_get_mock):
        github_get_mock.side_effect = [
            {
                "workflows": [{
                    "id": 501,
                    "name": "FANDOGH Best 1H and 4H PAPER Signals",
                    "path": ".github/workflows/four_hour_best_paper_signal.yml",
                }]
            },
            {"unexpected": []},
        ]

        with self.assertRaises(ValueError):
            fetch_workflow_runs(
                "FandoghAITrader/FANDOGH-ULTIMATE-AI", "test-token"
            )

if __name__ == "__main__":
    unittest.main()
