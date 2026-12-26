import unittest
from pathlib import Path

from run_paper_backtest import auxiliary_history_start, AUXILIARY_CONTEXT_CANDLES
from market_data import INTERVALS


class PaperBacktestWorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.workflow = (root / ".github" / "workflows" / "paper-walk-forward-backtest.yml").read_text(encoding="utf-8")
        self.guide = (root / "PAPER_BACKTEST_GUIDE.md").read_text(encoding="utf-8")

    def test_auxiliary_timeframes_receive_pre_test_indicator_warmup(self):
        start = 1_800_000_000_000
        for timeframe in ("1d", "4h"):
            expected = start - INTERVALS[timeframe] * AUXILIARY_CONTEXT_CANDLES
            self.assertEqual(auxiliary_history_start(start, timeframe), expected)

    def test_auxiliary_warmup_rejects_main_or_unknown_timeframe(self):
        with self.assertRaises(ValueError):
            auxiliary_history_start(1_800_000_000_000, "1h")
        with self.assertRaises(ValueError):
            auxiliary_history_start(1_800_000_000_000, "2h")

    def test_cost_model_uses_vip0_taker_fee_and_slippage_matrix(self):
        self.assertIn('PAPER_BTC_FEE_RATE: "0.0008"', self.workflow)
        self.assertIn('PAPER_XAU_FEE_RATE: "0.0008"', self.workflow)
        for scenario in (2, 5, 10):
            self.assertIn(str(scenario), self.workflow)
        self.assertIn("matrix.slippage_bps", self.workflow)
        self.assertIn("0.08%", self.guide)
        self.assertIn("2, 5, and 10 basis points", self.guide)

    def test_backtest_workflow_has_no_order_submission_credentials(self):
        self.assertIn("contents: read", self.workflow)
        self.assertNotIn("TOOBIT_API_KEY", self.workflow)
        self.assertNotIn("TOOBIT_API_SECRET", self.workflow)
        self.assertIn("python run_paper_backtest.py", self.workflow)

    def test_guide_discloses_perpetual_markets_and_strategy_attribution_limits(self):
        self.assertIn("BTC and XAU", self.guide)
        self.assertIn("LONG and SHORT", self.guide)
        self.assertIn("does **not** claim isolated counterfactual performance", self.guide)
        self.assertIn("200 completed candles", self.guide)

    def test_perpetual_net_pnl_funding_limitation_is_documented(self):
        self.assertIn("historical funding payments", self.guide)
        self.assertIn("withholds final net PnL", self.guide)


if __name__ == "__main__":
    unittest.main()
