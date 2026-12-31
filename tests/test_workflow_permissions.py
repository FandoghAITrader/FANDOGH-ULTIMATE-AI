import unittest
from pathlib import Path


class WorkflowPermissionBoundaryTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        workflows = root / ".github" / "workflows"
        self.workflow = (workflows / "run.yml").read_text(encoding="utf-8")
        self.regression = (workflows / "regression.yml").read_text(encoding="utf-8")
        self.full_suite = (workflows / "full_project_tests.yml").read_text(encoding="utf-8")
        self.four_hour = (workflows / "four_hour_best_paper_signal.yml").read_text(encoding="utf-8")
        self.watchdog = (workflows / "paper_watchdog.yml").read_text(encoding="utf-8")
        self.historical_audit = (workflows / "paper-state-instrument-audit.yml").read_text(encoding="utf-8")
        self.analysis, remainder = self.workflow.split(
            "  publish-paper-state:", 1
        )
        self.publisher, self.delivery = remainder.split(
            "  deliver-paper-notifications:", 1
        )

    def test_four_hour_workflow_scopes_write_permissions_to_state_jobs(self):
        self.assertIn("permissions:\n  contents: read", self.four_hour)
        analysis, delivery = self.four_hour.split("  deliver-paper-notifications:", 1)
        self.assertIn("best-paper-signal:\n    needs: require-main", analysis)
        self.assertIn("permissions:\n      contents: write", analysis)
        self.assertIn("permissions:\n      contents: write", delivery)

    def test_four_hour_secret_and_state_writer_requires_main_preflight(self):
        four_hour = self.four_hour
        self.assertIn("require-main:", four_hour)
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', four_hour)
        self.assertIn("best-paper-signal:\n    needs: require-main", four_hour)
        self.assertIn("deliver-paper-notifications:\n    needs: best-paper-signal", four_hour)

    def test_privileged_watchdogs_gate_non_main_dispatch_and_scope_permissions(self):
        for workflow_name in ("paper_watchdog.yml", "execution-watchdog.yml"):
            content = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / workflow_name).read_text(encoding="utf-8")
            self.assertIn("require-main:", content)
            self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', content)
            self.assertIn("needs: require-main", content)
            self.assertIn("permissions:\n  contents: read", content)
        paper_watchdog = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "paper_watchdog.yml").read_text(encoding="utf-8")
        execution_watchdog = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "execution-watchdog.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:\n      actions: write", paper_watchdog)
        self.assertIn("permissions:\n      actions: write", execution_watchdog)
        self.assertIn("issues: write", execution_watchdog)
        self.assertIn("if: ${{ github.event_name != 'workflow_run' || (github.event.workflow_run.head_branch == 'main' && github.event.workflow_run.pull_requests != null && github.event.workflow_run.pull_requests[0] == null && (github.event.workflow_run.event == 'push' || github.event.workflow_run.event == 'schedule' || github.event.workflow_run.event == 'workflow_dispatch')) }}", execution_watchdog)
        self.assertIn("workflow_run.pull_requests != null", execution_watchdog)
        self.assertIn("workflow_run.event == 'push'", execution_watchdog)
        self.assertIn("workflow_run.event == 'schedule'", execution_watchdog)
        self.assertIn("workflow_run.event == 'workflow_dispatch'", execution_watchdog)
        self.assertIn("workflow_run.pull_requests[0] == null", execution_watchdog)
        self.assertIn("workflow_run.head_branch == 'main'", execution_watchdog)

    def test_secret_and_write_enabled_archives_are_restricted_to_main(self):
        root = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        candle = (root / "archive-toobit-history.yml").read_text(encoding="utf-8")
        orderbook = (root / "archive-toobit-orderbook.yml").read_text(encoding="utf-8")
        sentinel = (root / "sentinel-x.yml").read_text(encoding="utf-8")

        self.assertIn("contents: read", candle)
        self.assertIn("require-main:", candle)
        self.assertIn("if: github.event_name != 'pull_request'", candle)
        self.assertIn("needs: [validate, require-main]", candle)
        self.assertIn("permissions:\n      contents: write", candle)

        self.assertIn("permissions:\n  contents: read", orderbook)
        self.assertIn("require-main:", orderbook)
        self.assertIn("needs: require-main", orderbook)
        self.assertIn("permissions:\n      contents: write", orderbook)

        self.assertIn("if: github.event_name == 'pull_request' || github.ref == 'refs/heads/main'", sentinel)
        self.assertIn("if: github.event_name != 'pull_request'", sentinel)

    def test_schedule_watchdog_can_only_dispatch_guarded_recovery(self):
        self.assertIn("permissions:\n  contents: read", self.watchdog)
        self.assertIn("watchdog:\n    needs: require-main", self.watchdog)
        self.assertIn("permissions:\n      actions: write", self.watchdog)
        self.assertIn("python paper_watchdog.py", self.watchdog)
        self.assertNotIn("paper-state", self.watchdog)
        self.assertNotIn("contents: write", self.watchdog)
        self.assertNotIn("issues: write", self.watchdog)

    def test_historical_paper_audit_is_read_only_and_publishes_its_report(self):
        self.assertIn("permissions:\n  contents: read", self.historical_audit)
        self.assertNotIn("contents: write", self.historical_audit)
        self.assertIn("python paper_historical_integrity_audit.py", self.historical_audit)
        self.assertIn("data/market_history", self.historical_audit)
        self.assertIn("fandogh-historical-paper-integrity", self.historical_audit)
        self.assertIn("retention-days: 30", self.historical_audit)

    def test_state_compaction_requires_exact_backup_sha_in_all_publishers(self):
        for workflow in (self.workflow, self.four_hour):
            self.assertIn("PAPER_STATE_HISTORY_BACKUP_SHA", workflow)
            self.assertIn("vars.PAPER_STATE_HISTORY_BACKUP_SHA", workflow)
        root = Path(__file__).resolve().parents[1]
        publisher = (root / "paper_state_publisher.py").read_text(encoding="utf-8")
        self.assertIn('BACKUP_SHA_APPROVAL_ENV = "PAPER_STATE_HISTORY_BACKUP_SHA"', publisher)
        self.assertIn("expected_sha.lower() == approved_backup_sha", publisher)

    def test_all_paper_state_secret_and_write_jobs_require_main_preflight(self):
        self.assertIn("require-main:", self.workflow)
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', self.workflow)
        self.assertIn("paper-analysis:\n    needs: require-main", self.analysis)
        self.assertIn("publish-paper-state:\n    needs: paper-analysis", self.workflow)
        self.assertIn("deliver-paper-notifications:\n    needs: [paper-analysis, publish-paper-state]", self.workflow)
        self.assertLess(
            self.workflow.index("name: Reject non-main execution"),
            self.workflow.index("name: Restore encrypted state"),
        )
        self.assertLess(
            self.workflow.index("name: Reject non-main execution"),
            self.workflow.index("name: Publish encrypted state"),
        )

    def test_all_remaining_secret_bearing_manual_workflows_require_main(self):
        root = Path(__file__).resolve().parents[1] / ".github" / "workflows"
        workflow_jobs = {
            "create-full-backup.yml": ("source-snapshot", "full-history"),
            "opportunity_audit_report.yml": ("opportunity-report",),
            "paper-edge-review.yml": ("edge-review",),
            "paper-state-instrument-audit.yml": ("read-only-audit",),
            "research_pipeline.yml": ("research",),
        }
        for filename, jobs in workflow_jobs.items():
            content = (root / filename).read_text(encoding="utf-8")
            self.assertIn("require-main:", content, filename)
            self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', content, filename)
            for job in jobs:
                self.assertIn(f"{job}:\n    needs: require-main", content, f"{filename}:{job}")

    def test_full_backup_contains_a_verified_paper_state_history_bundle(self):
        content = (
            Path(__file__).resolve().parents[1]
            / ".github"
            / "workflows"
            / "create-full-backup.yml"
        ).read_text(encoding="utf-8")
        self.assertIn('git -C "$GITHUB_WORKSPACE/paper-state" bundle create', content)
        self.assertIn('bundle verify', content)
        self.assertIn('git clone --mirror', content)
        self.assertIn('fsck --full', content)
        self.assertIn('FANDOGH_PAPER_STATE_HISTORY.bundle', content)
        self.assertIn('PAPER_STATE_BUNDLE_REFS.txt', content)
        self.assertIn('retention-days: 90', content)
        self.assertIn('secrets.FANDOGH_BACKUP_REPO_TOKEN', content)
        self.assertIn('gh release create', content)
        self.assertIn('gh release download', content)
        self.assertIn('sha256sum --check SHA256SUMS.txt', content)
        self.assertIn('fandogh-remote-paper-state-restore', content)
        self.assertIn('fandogh-remote-full-history-restore', content)

    def test_failure_triage_scopes_issue_write_to_main_gated_job(self):
        content = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "failure-triage.yml").read_text(encoding="utf-8")
        self.assertIn("require-main:", content)
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', content)
        self.assertIn("triage:\n    needs: require-main", content)
        self.assertIn("issues: write", content)
        self.assertIn("      issues: write", content)
        self.assertNotIn("permissions:\n  issues: write", content)

    def test_external_multi_ai_review_is_manual_only_and_main_gated(self):
        content = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "multi_ai_review.yml").read_text(encoding="utf-8")
        triggers = content.split("permissions:", 1)[0]
        self.assertIn("workflow_dispatch:", triggers)
        self.assertNotIn("pull_request_target:", triggers)
        self.assertIn("require-main:", content)
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', content)
        self.assertIn("independent-review:\n    needs: require-main", content)

    def test_two_hour_secret_bearing_manual_monitor_requires_main(self):
        content = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "two_hour_status_report.yml").read_text(encoding="utf-8")
        self.assertIn("require-main:", content)
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', content)
        self.assertIn("live-monitor:\n    needs: require-main", content)

    def test_analysis_job_has_read_only_repository_permissions(self):
        self.assertIn("permissions:\n      contents: read", self.analysis)
        self.assertNotIn("contents: write", self.analysis)
        self.assertIn("persist-credentials: false", self.analysis)

    def test_only_state_publisher_and_delivery_jobs_have_repository_write_permission(self):
        self.assertIn("needs: paper-analysis", self.publisher)
        self.assertIn("actions: read", self.publisher)
        self.assertIn("contents: write", self.publisher)
        self.assertIn("needs: [paper-analysis, publish-paper-state]", self.delivery)
        self.assertIn("contents: write", self.delivery)
        self.assertNotIn("contents: write", self.analysis)

    def test_analysis_defers_telegram_until_the_encrypted_state_is_published(self):
        self.assertIn('PAPER_DEFER_TELEGRAM_DELIVERY: "1"', self.analysis)
        self.assertIn("python durable_notification_dispatch.py", self.delivery)
        self.assertLess(
            self.workflow.index("name: Publish encrypted state"),
            self.workflow.index("name: Claim, publish, deliver, and publish notification outcomes"),
        )

    def test_four_hour_writer_uses_the_same_state_lock_and_durable_dispatch(self):
        self.assertIn("group: fandogh-paper-state", self.four_hour)
        self.assertIn('PAPER_DEFER_TELEGRAM_DELIVERY: "1"', self.four_hour)
        self.assertIn("python durable_notification_dispatch.py", self.four_hour)
        self.assertIn("paper_state_publisher.py .paper-state", self.four_hour)

    def test_only_encrypted_state_is_passed_between_jobs(self):
        self.assertIn("name: encrypted-paper-state", self.analysis)
        for filename in (
            "performance.json.enc",
            "report_state.json.enc",
            "opportunities.json.enc",
        ):
            self.assertIn(f".paper-state/{filename}", self.analysis)
        self.assertIn("retention-days: 1", self.analysis)
        artifact_step = self.analysis.split(
            "name: Upload encrypted state artifact", 1
        )[1]
        for filename in (
            "performance.json",
            "report_state.json",
            "opportunities.json",
        ):
            self.assertNotIn(f".paper-state/{filename}\n", artifact_step)

    def test_obsolete_cache_restore_is_not_used(self):
        self.assertNotIn("actions/cache/restore", self.workflow)
        self.assertNotIn("Restore legacy paper state", self.workflow)

    def test_analysis_fails_closed_when_state_branch_lookup_fails(self):
        branch_check = self.analysis.split(
            "name: Check encrypted state branch", 1
        )[1].split("name: Fetch encrypted state", 1)[0]
        self.assertIn("if ! STATE_REF=$(", branch_check)
        self.assertIn("ls-remote --heads origin refs/heads/paper-state", branch_check)
        self.assertIn("Unable to check the encrypted state branch", branch_check)
        self.assertIn("exit 1", branch_check)
        self.assertIn('[ -n "$STATE_REF" ]', branch_check)

    def test_publisher_fails_closed_when_state_branch_lookup_fails(self):
        root = Path(__file__).resolve().parents[1]
        publisher = (root / "paper_state_publisher.py").read_text(encoding="utf-8")
        self.assertIn('"ls-remote", "--heads", "origin"', publisher)
        self.assertIn("if remote_lines", publisher)
        self.assertIn("force-with-lease=refs/heads/", publisher)
        self.assertIn("PAPER-state branch changed during fetch", publisher)

    def test_scheduled_analysis_keeps_full_test_suites_out_of_the_hot_path(self):
        commands = (
            'python -m unittest discover -s tests -v',
            'python -m unittest discover -s tests/tests -p "test*.py" -v',
            'python -m unittest discover -s tests/test_system_integration.py/tests -p "test*.py" -v',
            'python -m unittest discover -s tests -p "system_integration_test.py" -v',
        )
        for command in commands:
            self.assertNotIn(command, self.analysis)
        self.assertIn("cache: pip", self.analysis)
        self.assertIn("pip install -r requirements.txt", self.analysis)
        self.assertNotIn("upgrade pip", self.analysis)
        self.assertIn("cache: pip", self.delivery)
        self.assertIn("pip install -r requirements.txt", self.delivery)
        self.assertNotIn("upgrade pip", self.delivery)

    def test_full_suite_runs_when_the_scheduled_scan_workflow_changes(self):
        self.assertIn('".github/workflows/run.yml"', self.full_suite)
        self.assertIn('pull_request:', self.full_suite)
        self.assertIn('python -m unittest discover -s tests -v', self.full_suite)

    def test_regression_and_full_suite_discover_both_integration_test_sets(self):
        nested = 'python -m unittest discover -s tests/test_system_integration.py/tests -p "test*.py" -v'
        legacy = 'python -m unittest discover -s tests -p "system_integration_test.py" -v'
        for workflow in (self.regression, self.full_suite):
            self.assertIn(nested, workflow)
            self.assertIn(legacy, workflow)

    def test_checkout_precedes_artifact_download_in_publisher(self):
        checkout = self.publisher.index(
            "name: Checkout project for state publishing"
        )
        download = self.publisher.index(
            "name: Download encrypted state artifact"
        )
        self.assertLess(checkout, download)


    def test_paper_state_runtime_workflows_use_shallow_checkouts_and_fetches(self):
        root = Path(__file__).resolve().parents[1]
        four_hour = (root / ".github" / "workflows" / "four_hour_best_paper_signal.yml").read_text(encoding="utf-8")
        for filename, content, checkout_count, fetch_count in (
            ("run.yml", self.workflow, 3, 2),
            ("four_hour_best_paper_signal.yml", four_hour, 2, 2),
        ):
            with self.subTest(workflow=filename):
                self.assertEqual(content.count("fetch-depth: 1"), checkout_count)
                self.assertNotIn("fetch-depth: 0", content)
                self.assertEqual(
                    content.count("fetch --depth=1 origin +refs/heads/paper-state:refs/remotes/origin/paper-state"),
                    fetch_count,
                )
                self.assertNotIn("fetch origin paper-state", content)

        for filename in (
            "monthly_paper_summary.yml",
            "paper-edge-review.yml",
            "two_hour_status_report.yml",
            "opportunity_audit_report.yml",
        ):
            content = (root / ".github" / "workflows" / filename).read_text(encoding="utf-8")
            with self.subTest(workflow=filename):
                self.assertIn("fetch-depth: 1", content)
                self.assertNotIn("fetch-depth: 0", content)
                self.assertIn(
                    "fetch --depth=1 origin +refs/heads/paper-state:refs/remotes/origin/paper-state",
                    content,
                )
                self.assertNotIn("git fetch origin paper-state", content)
                self.assertIn("persist-credentials: false", content)

        dispatch = (root / "durable_notification_dispatch.py").read_text(encoding="utf-8")
        publisher = (root / "paper_state_publisher.py").read_text(encoding="utf-8")
        self.assertIn("publish_state_snapshot", dispatch)
        self.assertIn('"fetch",\n                "--depth=1",\n                "origin"', publisher)
        self.assertIn('f"--force-with-lease=refs/heads/{BRANCH}:{expected_sha}"', publisher)
        self.assertNotIn("switch -C paper-state --no-track origin/paper-state", self.workflow)


if __name__ == "__main__":
    unittest.main()
