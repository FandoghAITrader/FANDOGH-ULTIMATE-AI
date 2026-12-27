import unittest
from pathlib import Path

from run_paper_backtest import (
    auxiliary_history_start,
    AUXILIARY_CONTEXT_CANDLES,
    SIGNAL_TIMEFRAMES,
)
from market_data import INTERVALS


class PaperBacktestWorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.workflow = (root / ".github" / "workflows" / "paper-walk-forward-backtest.yml").read_text(encoding="utf-8")
        self.guide = (root / "PAPER_BACKTEST_GUIDE.md").read_text(encoding="utf-8")

    def test_backtest_covers_both_production_signal_timeframes(self):
        self.assertEqual(SIGNAL_TIMEFRAMES, ("4h", "1h"))
        self.assertIn("4h", self.guide)
        self.assertIn("1h", self.guide)

    def test_lower_timeframes_start_at_test_boundary_to_avoid_unavailable_history(self):
        start = 1_800_000_000_000
        for timeframe in ("15m", "5m"):
            self.assertEqual(auxiliary_history_start(start, timeframe), start)

    def test_higher_timeframes_keep_pre_test_indicator_warmup_for_1h(self):
        start = 1_800_000_000_000
        for timeframe in ("1d", "4h"):
            expected = start - INTERVALS[timeframe] * AUXILIARY_CONTEXT_CANDLES
            self.assertEqual(auxiliary_history_start(start, timeframe), expected)

    def test_4h_backtest_includes_1h_as_auxiliary_context(self):
        start = 1_800_000_000_000
        expected = start - INTERVALS["1h"] * AUXILIARY_CONTEXT_CANDLES
        self.assertEqual(auxiliary_history_start(start, "1h", "4h"), expected)
        with self.assertRaises(ValueError):
            auxiliary_history_start(start, "4h", "4h")

    def test_auxiliary_warmup_rejects_unknown_timeframe(self):
        with self.assertRaises(ValueError):
            auxiliary_history_start(1_800_000_000_000, "2h")

    def test_cost_inputs_use_shared_repository_variables(self):
        for name in (
            "PAPER_BTC_FEE_RATE",
            "PAPER_BTC_SLIPPAGE_BPS",
            "PAPER_XAU_FEE_RATE",
            "PAPER_XAU_SLIPPAGE_BPS",
        ):
            self.assertIn(f"{name}: ${{{{ vars.{name} }}}}", self.workflow)
            self.assertIn(f"`{name}`", self.guide)

    def test_backtest_workflow_has_no_order_submission_credentials(self):
        self.assertIn("contents: read", self.workflow)
        self.assertNotIn("TOOBIT_API_KEY", self.workflow)
        self.assertNotIn("TOOBIT_API_SECRET", self.workflow)
        self.assertIn("python run_paper_backtest.py", self.workflow)

    def test_guide_discloses_spot_short_and_strategy_attribution_limits(self):
        self.assertIn("cannot be shorted", self.guide)
        self.assertIn("does **not** claim isolated counterfactual performance", self.guide)
        self.assertIn("200 completed candles", self.guide)

    def test_perpetual_net_pnl_funding_limitation_is_documented(self):
        self.assertIn("historical funding payments", self.guide)
        self.assertIn("withholds final net PnL", self.guide)


if __name__ == "__main__":
    unittest.main()
