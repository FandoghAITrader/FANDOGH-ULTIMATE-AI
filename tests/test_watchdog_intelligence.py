import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".github", "scripts"))
from watchdog_intelligence import diagnose_failure, assess_operational_risk, collect_independent_incidents, is_expected_synthetic_failure, is_expected_security_review_block, select_recent_security_review_runs


class WatchdogIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 29, 0, 0, tzinfo=timezone.utc)

    def test_diagnoses_rate_limit_from_explicit_log_evidence(self):
        result = diagnose_failure({"name": "archive"}, log_excerpt="HTTP 429 API rate limit")
        self.assertEqual(result["category"], "rate_limit")
        self.assertEqual(result["confidence"], "medium")
        self.assertIn("backoff", result["recommended_action"])

    def test_diagnoses_data_quality_and_prescribes_quarantine(self):
        result = diagnose_failure({"name": "archive"}, log_excerpt="stale data coverage gap")
        self.assertEqual(result["category"], "data_quality")
        self.assertIn("Quarantine", result["recommended_action"])

    def test_unknown_failure_is_not_overconfident(self):
        result = diagnose_failure({"name": "mystery"}, jobs=[])
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertTrue(result["is_heuristic"])

    def test_failed_steps_are_included_as_evidence(self):
        result = diagnose_failure({"name": "workflow"}, jobs=[{"steps": [
            {"name": "Run unit tests", "conclusion": "failure"}
        ]}])
        self.assertTrue(any("Run unit tests" in item for item in result["evidence"]))

    def test_security_review_run_selection_is_recent_bounded_and_newest_first(self):
        now = datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc)
        base = {
            "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
        }
        runs = [
            dict(base, id=1, created_at="2026-12-31T21:59:00Z"),
            dict(base, id=2, created_at="2026-12-31T21:58:00Z"),
            dict(base, id=3, created_at="2026-12-31T21:57:00Z"),
            dict(base, id=4, created_at="2026-12-31T10:00:00Z"),
            dict(base, id=5, created_at="invalid"),
            dict(base, id=6, event="schedule", created_at="2026-12-31T21:59:30Z"),
            dict(base, id=7, created_at="2026-12-31T21:59:30"),
        ]
        selected = select_recent_security_review_runs(runs, now=now, limit=2)
        self.assertEqual([run["id"] for run in selected], [1, 2])

    def test_security_review_run_selection_fails_closed_on_bad_inputs(self):
        self.assertEqual(select_recent_security_review_runs(None), [])
        self.assertEqual(select_recent_security_review_runs([], limit=0), [])
        self.assertEqual(
            select_recent_security_review_runs(
                [{"name": "FANDOGH Pull Request Security Gate"}],
                now=datetime(2026, 12, 31, 22, 0),
            ),
            [],
        )

    def test_security_gate_manual_review_block_is_recognized_from_exact_report(self):
        run = {
            "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
        }
        report = {
            "status": "blocked",
            "base_ref": "main",
            "changed_files": ["paper_watchdog.py"],
            "reasons": ["manual_security_review_required:paper_watchdog.py"],
            "diff_sha256": "a" * 64,
            "automatic_merge": False,
            "paper_only": True,
            "exchange_orders": False,
        }
        log = "2026-12-31T21:26:44Z " + __import__("json").dumps(report)
        result = is_expected_security_review_block(run, log)
        self.assertEqual(result, report)

    def test_security_gate_review_block_requires_complete_consistent_trusted_report(self):
        run = {
            "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
        }
        valid = {
            "status": "blocked",
            "base_ref": "main",
            "changed_files": ["paper_watchdog.py"],
            "reasons": ["manual_security_review_required:paper_watchdog.py"],
            "diff_sha256": "a" * 64,
            "automatic_merge": False,
            "paper_only": True,
            "exchange_orders": False,
        }
        invalid_reports = [
            dict(valid, base_ref="feature"),
            dict(valid, changed_files=[]),
            dict(valid, changed_files=["other.py"]),
            dict(valid, automatic_merge=True),
            dict(valid, paper_only=False),
            dict(valid, exchange_orders=True),
            {key: value for key, value in valid.items() if key != "changed_files"},
            dict(valid, changed_files=["../paper_watchdog.py"]),
            dict(valid, changed_files=["paper" + chr(92) + "watchdog.py"]),
        ]
        for report in invalid_reports:
            with self.subTest(report=report):
                log = "trusted report " + __import__("json").dumps(report)
                self.assertIsNone(is_expected_security_review_block(run, log))

    def test_security_gate_infrastructure_failure_is_not_suppressed(self):
        run = {
            "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
        }
        reports = [
            {"status": "blocked", "reasons": ["candidate_diff_collection_failed:RuntimeError"],
             "diff_sha256": "b" * 64},
            {"status": "blocked",
             "reasons": ["manual_security_review_required:paper_watchdog.py", "unsafe_execution_marker:eval"],
             "diff_sha256": "c" * 64},
            {"status": "blocked",
             "reasons": ["manual_security_review_required:paper_watchdog.py"],
             "diff_sha256": "g" * 64},
        ]
        for report in reports:
            with self.subTest(report=report):
                log = "timestamp " + __import__("json").dumps(report)
                self.assertIsNone(is_expected_security_review_block(run, log))
        self.assertIsNone(is_expected_security_review_block(
            dict(run, name="Another workflow"),
            "timestamp " + __import__("json").dumps({
                "status": "blocked",
                "reasons": ["manual_security_review_required:paper_watchdog.py"],
                "diff_sha256": "d" * 64,
            }),
        ))

    def test_repeated_failures_raise_operational_risk(self):
        runs = [{
            "name": "FANDOGH ULTIMATE AI", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=i * 10)).isoformat()
        } for i in range(3)]
        result = assess_operational_risk(runs, self.now)
        self.assertEqual(result["level"], "high")
        self.assertEqual(result["failed_runs"], 3)
        self.assertFalse(result["is_prediction"])

    def test_expected_sentinel_handoff_failure_is_excluded_from_operational_risk(self):
        run = {
            "name": "FANDOGH Sentinel Failure Handoff E2E",
            "event": "workflow_dispatch", "head_branch": "main",
            "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(),
        }
        healthy_run = {
            "name": "FANDOGH Failure Triage", "event": "schedule",
            "status": "completed", "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=4)).isoformat(),
        }
        result = assess_operational_risk([run, healthy_run], self.now)
        self.assertTrue(is_expected_synthetic_failure(run))
        self.assertEqual(result["failed_runs"], 0)
        self.assertEqual(result["recent_3h_failures"], 0)
        # One healthy sample is insufficient for a NORMAL risk classification.
        # The synthetic failure is excluded; WATCH is retained due to limited sample size.
        self.assertEqual(result["level"], "watch")
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["completed_runs"], 1)

    def test_pr_security_gate_failures_are_not_runtime_operational_risk(self):
        failed_gate = {
            "name": "FANDOGH Pull Request Security Gate",
            "event": "workflow_run",
            "status": "completed",
            "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(),
        }
        healthy = {
            "name": "FANDOGH Failure Triage",
            "event": "schedule",
            "status": "completed",
            "conclusion": "success",
            "created_at": (self.now - timedelta(minutes=4)).isoformat(),
        }
        result = assess_operational_risk([failed_gate, healthy], self.now)
        self.assertEqual(result["failed_runs"], 0)
        self.assertEqual(result["recent_3h_failures"], 0)
        self.assertEqual(result["score"], 0)

    def test_pr_security_gate_failures_are_excluded_from_runtime_incident_ledger(self):
        gate_incident = {
            "kind": "workflow_failure",
            "workflow_name": "FANDOGH Pull Request Security Gate",
            "run_id": 990,
        }
        runtime_incident = {
            "kind": "workflow_failure",
            "workflow_name": "FANDOGH ULTIMATE AI",
            "run_id": 991,
        }
        result = collect_independent_incidents([gate_incident, runtime_incident])
        self.assertEqual([item["run_id"] for item in result], [991])

    def test_unrelated_or_scheduled_failures_are_not_suppressed(self):
        base = {
            "name": "FANDOGH Sentinel Failure Handoff E2E",
            "head_branch": "main", "status": "completed",
            "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=5)).isoformat(),
        }
        self.assertFalse(is_expected_synthetic_failure(dict(base, event="schedule")))
        missing_branch = dict(base, event="workflow_dispatch")
        missing_branch.pop("head_branch")
        self.assertFalse(is_expected_synthetic_failure(missing_branch))
        self.assertFalse(is_expected_synthetic_failure(dict(base, name="FANDOGH ULTIMATE AI", event="workflow_dispatch")))
        self.assertEqual(assess_operational_risk([dict(base, event="schedule")], self.now)["failed_runs"], 1)

    def test_rising_failures_in_latest_three_hours_trigger_watch(self):
        runs = [{
            "name": "Archive", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(minutes=30 + i * 20)).isoformat()
        } for i in range(2)]
        result = assess_operational_risk(runs, self.now)
        self.assertEqual(result["failure_trend"], "increasing")
        self.assertEqual(result["level"], "watch")
        self.assertEqual(result["recent_3h_failures"], 2)

    def test_failed_test_step_label_does_not_claim_root_cause(self):
        result = diagnose_failure({"name": "workflow"}, jobs=[{"steps": [
            {"name": "Run root test suite", "conclusion": "failure"}
        ]}])
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_test_step_name_inside_log_is_not_diagnostic_proof(self):
        result = diagnose_failure(
            {"name": "workflow"},
            log_excerpt="##[group]Run root test suite",
        )
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_malformed_top_level_inputs_fail_closed(self):
        for runs in (None, {}, "not-a-list", [None, "bad"]):
            result = assess_operational_risk(runs, self.now)
            self.assertEqual(result["failed_runs"], 0)
        for incidents in (None, {}, "bad", [None, "bad"]):
            self.assertEqual(collect_independent_incidents(incidents), [])

    def test_conflicting_signatures_are_ambiguous_and_block_repair(self):
        result = diagnose_failure(
            {"name": "archive"},
            log_excerpt="API rate limit exceeded: HTTP 429; connection reset by peer",
        )
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertTrue(result["ambiguous"])
        self.assertFalse(result["repair_allowed"])
        self.assertEqual({x["category"] for x in result["candidate_categories"]},
                         {"rate_limit", "network"})

    def test_candidate_categories_are_ranked_by_unique_evidence(self):
        result = diagnose_failure(
            {"name": "archive"},
            log_excerpt=("secondary rate limit; secondary rate limit; too many requests; "
                         "connection reset by peer"),
        )
        candidates = result["candidate_categories"]
        self.assertEqual(candidates[0]["category"], "rate_limit")
        self.assertEqual(candidates[0]["matched_signatures"], 2)
        self.assertEqual(candidates[1]["category"], "network")
        self.assertTrue(result["ambiguous"])
        self.assertFalse(result["repair_allowed"])

    def test_malformed_job_steps_are_ignored_safely(self):
        result = diagnose_failure({"name": "workflow"}, jobs=[
            None, {"steps": None}, {"steps": "malformed"},
            {"steps": [{"name": "opaque", "conclusion": "failure"}]},
        ])
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_generic_status_or_tool_name_is_not_a_root_cause(self):
        result = diagnose_failure(
            {"name": "workflow", "display_title": "pytest job returned 403"},
            log_excerpt="pytest started; request returned 403",
        )
        self.assertEqual(result["category"], "unknown")
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_metadata_only_signature_has_low_confidence(self):
        result = diagnose_failure(
            {"name": "workflow", "display_title": "API rate limit exceeded"},
            jobs=[{"steps": [{"name": "retry after rate limit", "conclusion": "failure"}]}],
        )
        self.assertEqual(result["category"], "rate_limit")
        self.assertEqual(result["confidence"], "low")
        self.assertFalse(result["repair_allowed"])

    def test_single_specific_log_signature_has_provenance(self):
        result = diagnose_failure(
            {"name": "archive"},
            log_excerpt="GitHub API rate limit exceeded: HTTP 429",
        )
        self.assertEqual(result["confidence"], "medium")
        self.assertFalse(result["ambiguous"])
        self.assertTrue(result["repair_allowed"])
        self.assertTrue(any("log_excerpt" in item for item in result["evidence"]))
        self.assertEqual(result["diagnosis_version"], 2)

    def test_incident_deduplication_rejects_unhashable_keys(self):
        incidents = [
            {"kind": ["bad"], "run_id": 1},
            {"kind": "failed_run", "run_id": ["bad"]},
            {"kind": "failed_run", "run_id": 1},
        ]
        result = collect_independent_incidents(incidents)
        self.assertEqual(result, [{"kind": "failed_run", "run_id": 1}])

    def test_old_runs_are_excluded_from_risk_window(self):
        runs = [{
            "name": "old", "status": "completed", "conclusion": "failure",
            "created_at": (self.now - timedelta(hours=8)).isoformat()
        }]
        self.assertEqual(assess_operational_risk(runs, self.now)["failed_runs"], 0)


    def test_cancelled_and_skipped_runs_do_not_raise_operational_risk(self):
        runs = [{
            "name": "FANDOGH Failure Triage", "status": "completed", "conclusion": conclusion,
            "created_at": (self.now - timedelta(minutes=5 + index)).isoformat()
        } for index, conclusion in enumerate(["cancelled", "skipped", "success"])]
        result = assess_operational_risk(runs, self.now)
        self.assertEqual(result["failed_runs"], 0)
        self.assertEqual(result["recent_3h_failures"], 0)
        self.assertEqual(result["level"], "normal")

    def test_prior_cancelled_and_skipped_runs_do_not_count_as_failures(self):
        runs = [{
            "name": "Archive", "status": "completed", "conclusion": conclusion,
            "created_at": (self.now - timedelta(hours=4, minutes=index)).isoformat()
        } for index, conclusion in enumerate(["cancelled", "skipped"])]
        result = assess_operational_risk(runs, self.now)
        self.assertEqual(result["prior_3h_failures"], 0)
        self.assertEqual(result["failed_runs"], 0)

    def test_timed_out_and_action_required_runs_remain_failures(self):
        runs = [{
            "name": "Archive", "status": "completed", "conclusion": conclusion,
            "created_at": (self.now - timedelta(minutes=5 + index)).isoformat()
        } for index, conclusion in enumerate(["timed_out", "action_required"])]
        result = assess_operational_risk(runs, self.now)
        self.assertEqual(result["failed_runs"], 2)
        self.assertEqual(result["level"], "watch")

    def test_incidents_are_independent_and_deduplicated(self):
        items = [{"kind": "failed_run", "run_id": 1}, {"kind": "archive_failed_run", "run_id": 2},
                 {"kind": "failed_run", "run_id": 1}]
        result = collect_independent_incidents(items)
        self.assertEqual(len(result), 2)
        self.assertEqual({item["kind"] for item in result}, {"failed_run", "archive_failed_run"})


if __name__ == "__main__":
    unittest.main()
