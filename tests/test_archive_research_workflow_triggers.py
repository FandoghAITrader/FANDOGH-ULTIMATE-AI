import unittest
from pathlib import Path


class ArchiveResearchWorkflowTriggerTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        workflows = root / ".github" / "workflows"
        self.audit = (workflows / "toobit-archive-integrity-audit.yml").read_text(encoding="utf-8")
        self.research = (workflows / "available-history-research.yml").read_text(encoding="utf-8")

    def test_integrity_audit_runs_after_successful_main_archive(self):
        for workflow in (self.audit, self.research):
            self.assertIn("workflow_run:", workflow)
            self.assertIn("- Toobit Low-Timeframe Candle Archive", workflow)
            self.assertIn("types:", workflow)
            self.assertIn("- completed", workflow)
            self.assertIn("github.event.workflow_run.conclusion == 'success'", workflow)
            self.assertIn("github.event.workflow_run.head_branch == 'main'", workflow)

    def test_research_remains_read_only(self):
        self.assertIn("permissions:\n  contents: read", self.research)
        self.assertIn("production_signal_engine_used", Path(__file__).resolve().parents[1].joinpath(
            "scripts", "run_available_history_research.py"
        ).read_text(encoding="utf-8"))

    def test_manual_and_daily_integrity_audit_triggers_are_preserved(self):
        self.assertIn("workflow_dispatch:", self.audit)
        self.assertIn('cron: "17 0 * * *"', self.audit)

    def test_manual_and_data_change_research_triggers_are_preserved(self):
        self.assertIn("workflow_dispatch:", self.research)
        self.assertIn("push:", self.research)
        self.assertIn('"data/market_history/**"', self.research)


if __name__ == "__main__":
    unittest.main()
