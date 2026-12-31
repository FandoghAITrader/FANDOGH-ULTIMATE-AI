import unittest
from pathlib import Path


class ProfitabilityEvidenceWorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.workflow = (root / ".github" / "workflows" / "paper-edge-evidence.yml").read_text(encoding="utf-8")
        self.readme = (root / "README.md").read_text(encoding="utf-8")

    def test_workflow_runs_production_paper_backtest_for_both_markets(self):
        self.assertIn("run_paper_backtest.py", self.workflow)
        self.assertIn("--market ALL", self.workflow)
        self.assertIn("--days 21", self.workflow)
        self.assertIn("--timeframe 1h", self.workflow)
        self.assertIn("--warmup 250", self.workflow)
        self.assertIn("--test-window 250", self.workflow)
        self.assertIn("PAPER_BTC_FEE_RATE", self.workflow)
        self.assertIn("PAPER_XAU_FEE_RATE", self.workflow)

    def test_workflow_is_recurring_and_uploads_reports(self):
        self.assertIn("schedule:", self.workflow)
        self.assertIn("workflow_dispatch:", self.workflow)
        self.assertIn("upload-artifact", self.workflow)
        self.assertIn("retention-days: 30", self.workflow)

    def test_workflow_is_read_only_and_has_no_order_credentials(self):
        self.assertIn("contents: read", self.workflow)
        self.assertNotIn("TOOBIT_API_KEY", self.workflow)
        self.assertNotIn("TOOBIT_API_SECRET", self.workflow)

    def test_documentation_explains_evidence_gate_and_limitations(self):
        self.assertIn("profitability_evidence", self.readme)
        self.assertIn("30 closed trades", self.readme)
        self.assertIn("10 independent UTC entry days", self.readme)
        self.assertIn("not a guarantee", self.readme.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
