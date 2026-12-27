import unittest
from pathlib import Path


class WorkflowPermissionBoundaryTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        workflows = root / ".github" / "workflows"
        self.workflow = (workflows / "run.yml").read_text(encoding="utf-8")
        self.regression = (workflows / "regression.yml").read_text(encoding="utf-8")
        self.full_suite = (workflows / "full_project_tests.yml").read_text(encoding="utf-8")
        self.analysis, self.publisher = self.workflow.split(
            "  publish-paper-state:", 1
        )

    def test_analysis_job_has_read_only_repository_permissions(self):
        self.assertIn("permissions:\n      contents: read", self.analysis)
        self.assertNotIn("contents: write", self.analysis)
        self.assertIn("persist-credentials: false", self.analysis)

    def test_only_publisher_job_has_repository_write_permission(self):
        self.assertIn("needs: paper-analysis", self.publisher)
        self.assertIn("actions: read", self.publisher)
        self.assertIn("contents: write", self.publisher)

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
        publisher_step = self.publisher.split(
            "name: Publish encrypted state", 1
        )[1]
        self.assertIn("if ! STATE_REF=$(", publisher_step)
        self.assertIn("ls-remote --heads origin refs/heads/paper-state", publisher_step)
        self.assertIn("Unable to check the encrypted state branch", publisher_step)
        self.assertIn("exit 1", publisher_step)
        self.assertIn('[ -n "$STATE_REF" ]', publisher_step)

    def test_scheduled_analysis_runs_all_preflight_tests_before_state_restore(self):
        commands = (
            'python -m unittest discover -s tests -v',
            'python -m unittest discover -s tests/tests -p "test*.py" -v',
            'python -m unittest discover -s tests/test_system_integration.py/tests -p "test*.py" -v',
            'python -m unittest discover -s tests -p "system_integration_test.py" -v',
        )
        restore_index = self.workflow.index("name: Restore encrypted state")
        cycle_index = self.workflow.index("name: Run FANDOGH paper analysis cycle")
        for command in commands:
            self.assertIn(command, self.analysis)
            self.assertLess(self.analysis.index(command), restore_index)
            self.assertLess(self.analysis.index(command), cycle_index)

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


if __name__ == "__main__":
    unittest.main()
