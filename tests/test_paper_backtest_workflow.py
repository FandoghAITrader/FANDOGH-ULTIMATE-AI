import unittest
from pathlib import Path

from run_paper_backtest import (
    auxiliary_history_start,
    AUXILIARY_CONTEXT_CANDLES,
    SIGNAL_TIMEFRAMES,
    LOW_TIMEFRAME_CONTEXT_CANDLES,
    selected_signal_timeframes,
    all_requested_backtests_succeeded,
    validate_toobit_perpetual_rules,
)
from market_data import INTERVALS


class PaperBacktestWorkflowTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.workflow = (root / ".github" / "workflows" / "paper-walk-forward-backtest.yml").read_text(encoding="utf-8")
        self.guide = (root / "PAPER_BACKTEST_GUIDE.md").read_text(encoding="utf-8")

    @staticmethod
    def successful_market():
        return {
            "mode": "PAPER_BACKTEST_ONLY",
            "timeframes": {
                timeframe: {
                    "mode": "PAPER_BACKTEST_ONLY",
                    "summary": {"closed_trades": 3},
                    "test_window_complete": True,
                    "test_window_status": "COMPLETE",
                }
                for timeframe in SIGNAL_TIMEFRAMES
            },
        }


    @staticmethod
    def futures_rules(market="BTC/USD"):
        symbol = "BTC-SWAP-USDT" if market == "BTC/USD" else "XAU-SWAP-USDT"
        return {
            "market": market,
            "symbol": symbol,
            "instrument_type": "USDT_PERPETUAL",
            "quantity_unit": "CONTRACTS",
            "lot_size_unit": "BASE_ASSET",
            "tick_size": "0.1",
            "contract_multiplier": "0.001" if market == "BTC/USD" else "0.01",
            "min_qty": "0.001",
            "max_qty": "1000",
            "step_size": "0.001",
            "underlying_step_size": "0.001",
            "min_trade_precision": "0.001",
        }

    def test_exact_toobit_perpetual_contract_rules_are_accepted(self):
        validated = validate_toobit_perpetual_rules(
            "BTC/USD", self.futures_rules("BTC/USD")
        )
        self.assertEqual(validated["validated_instrument"], "TOOBIT_USDT_PERPETUAL")
        self.assertEqual(validated["validated_contract_symbol"], "BTC-SWAP-USDT")

    def test_xau_requires_its_exact_perpetual_contract(self):
        validated = validate_toobit_perpetual_rules(
            "XAU/USD", self.futures_rules("XAU/USD")
        )
        self.assertEqual(validated["symbol"], "XAU-SWAP-USDT")

    def test_spot_metadata_is_rejected(self):
        rules = self.futures_rules()
        rules.update({
            "symbol": "BTCUSDT",
            "instrument_type": "SPOT",
            "quantity_unit": "BASE_ASSET",
        })
        with self.assertRaisesRegex(ValueError, "do not match"):
            validate_toobit_perpetual_rules("BTC/USD", rules)

    def test_wrong_contract_symbol_is_rejected(self):
        rules = self.futures_rules()
        rules["symbol"] = "BTCUSDT"
        with self.assertRaisesRegex(ValueError, "do not match"):
            validate_toobit_perpetual_rules("BTC/USD", rules)

    def test_invalid_or_missing_contract_multiplier_is_rejected(self):
        for value in (None, 0, -1, float("nan"), True, "bad"):
            rules = self.futures_rules()
            rules["contract_multiplier"] = value
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "contract_multiplier"):
                    validate_toobit_perpetual_rules("BTC/USD", rules)

    def test_incomplete_exchange_rules_are_rejected(self):
        rules = self.futures_rules()
        del rules["underlying_step_size"]
        with self.assertRaisesRegex(ValueError, "underlying_step_size"):
            validate_toobit_perpetual_rules("BTC/USD", rules)

    def test_all_requested_markets_and_timeframes_must_succeed(self):
        reports = {"BTC/USD": self.successful_market(), "XAU/USD": self.successful_market()}
        self.assertTrue(all_requested_backtests_succeeded(reports, ("BTC/USD", "XAU/USD")))

    def test_one_failed_market_makes_overall_backtest_fail(self):
        reports = {
            "BTC/USD": self.successful_market(),
            "XAU/USD": {"mode": "PAPER_BACKTEST_ONLY", "status": "ERROR", "error": "data unavailable"},
        }
        self.assertFalse(all_requested_backtests_succeeded(reports, ("BTC/USD", "XAU/USD")))

    def test_one_failed_timeframe_makes_overall_backtest_fail(self):
        failed_market = self.successful_market()
        failed_market["timeframes"]["4h"] = {
            "mode": "PAPER_BACKTEST_ONLY", "status": "ERROR", "error": "incomplete history"
        }
        self.assertFalse(
            all_requested_backtests_succeeded({"BTC/USD": failed_market}, ("BTC/USD",))
        )

    def test_missing_market_or_timeframe_is_not_reported_as_success(self):
        self.assertFalse(
            all_requested_backtests_succeeded({"BTC/USD": self.successful_market()}, ("BTC/USD", "XAU/USD"))
        )
        partial = self.successful_market()
        del partial["timeframes"]["1h"]
        self.assertFalse(all_requested_backtests_succeeded({"BTC/USD": partial}, ("BTC/USD",)))

    def test_partial_out_of_sample_window_makes_overall_backtest_fail(self):
        partial = self.successful_market()
        partial["timeframes"]["1h"]["test_window_complete"] = False
        partial["timeframes"]["1h"]["test_window_status"] = "PARTIAL"
        self.assertFalse(
            all_requested_backtests_succeeded({"BTC/USD": partial}, ("BTC/USD",))
        )

    def test_missing_out_of_sample_coverage_is_not_reported_as_success(self):
        incomplete = self.successful_market()
        del incomplete["timeframes"]["1h"]["test_window_complete"]
        self.assertFalse(
            all_requested_backtests_succeeded({"BTC/USD": incomplete}, ("BTC/USD",))
        )

    def test_backtest_covers_both_production_signal_timeframes(self):
        self.assertEqual(SIGNAL_TIMEFRAMES, ("4h", "1h"))
        self.assertIn("4h", self.guide)
        self.assertIn("1h", self.guide)

    def test_lower_timeframes_start_after_signal_warmup_with_indicator_context(self):
        start = 1_800_000_000_000
        warmup = 250
        first_eligible_close = start + (warmup + 1) * INTERVALS["1h"]
        for timeframe in ("15m", "5m"):
            expected = (
                first_eligible_close
                - INTERVALS[timeframe] * LOW_TIMEFRAME_CONTEXT_CANDLES
            )
            self.assertEqual(
                auxiliary_history_start(start, timeframe, "1h", warmup),
                expected,
            )

    def test_selected_timeframe_limits_production_replay_scope(self):
        class Args:
            timeframe = "1h"
        self.assertEqual(selected_signal_timeframes(Args()), ("1h",))
        Args.timeframe = "4h"
        self.assertEqual(selected_signal_timeframes(Args()), ("4h",))
        Args.timeframe = "ALL"
        self.assertEqual(selected_signal_timeframes(Args()), SIGNAL_TIMEFRAMES)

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
        self.assertIn("--timeframe", self.workflow)
        self.assertIn("1h", self.workflow)
        self.assertIn("4h", self.workflow)

    def test_guide_discloses_futures_only_and_strategy_attribution_limits(self):
        self.assertIn("USDT-M perpetual contracts", self.guide)
        self.assertIn("does **not** claim isolated counterfactual performance", self.guide)
        self.assertIn("200 completed candles", self.guide)
        self.assertNotIn("BTC spot", self.guide)

    def test_perpetual_net_pnl_funding_limitation_is_documented(self):
        self.assertIn("historical funding payments", self.guide)
        self.assertIn("withholds final net PnL", self.guide)


if __name__ == "__main__":
    unittest.main()
