import unittest
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from run_paper_backtest import run_market


class PaperFundingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.start = 1_800_000_000_000
        self.hour = 3_600_000
        self.event_time = self.start + self.hour
        self.trade = {
            "status": "CLOSED",
            "direction": "LONG",
            "entry_candle_time": self.start,
            "exit_candle_time": self.start + 2 * self.hour,
            "target_hit_candle_times": [None, None, None],
            "position_size": {"underlying_quantity": 2.0},
            "gross_r": 1.0,
            "fold": 1,
            "costs": {
                "net_pnl_before_funding": 10.0,
                "net_pnl": None,
                "funding_included": False,
            },
        }
        self.result = {
            "trades": [self.trade],
            "folds": [{"fold": 1, "trades": {}}],
            "summary": {},
        }
        self.rules = {
            "market": "XAU/USD",
            "instrument_type": "USDT_PERPETUAL",
            "symbol": "XAU-SWAP-USDT",
            "quantity_unit": "CONTRACTS",
            "lot_size_unit": "BASE_ASSET",
            "tick_size": "0.1",
            "contract_multiplier": "0.01",
            "min_qty": "0.01",
            "max_qty": "2000",
            "step_size": "0.01",
            "underlying_step_size": "0.01",
            "min_trade_precision": "0.1",
        }
        self.args = SimpleNamespace(
            warmup=250,
            test_window=250,
            step=250,
            balance=1000.0,
            risk_percent=1.0,
        )

    def _patches(self, funding_complete=True):
        return [
            patch("run_paper_backtest.fetch_historical_toobit", return_value=[]),
            patch("run_paper_backtest.merge_low_timeframe_history", return_value=[]),
            patch("run_paper_backtest.auxiliary_history_start", side_effect=lambda start, timeframe, main, warmup: start),
            patch("run_paper_backtest.fetch_market_rules", return_value=self.rules),
            patch("run_paper_backtest.PaperMetrics.configured_cost_model", return_value={
                "fee_rate": 0.001, "slippage_bps": 2, "source": "TEST"
            }),
            patch("run_paper_backtest.ProductionSignalProvider", return_value=MagicMock()),
            patch(
                "run_paper_backtest.WalkForwardBacktester.run",
                side_effect=lambda **kwargs: deepcopy(self.result),
            ),
            patch("run_paper_backtest.fetch_historical_funding_rates", return_value={
                "records": [{
                    "id": 9,
                    "settle_time": self.event_time,
                    "settle_rate": 0.001,
                    "funding_type": 0,
                }],
                "pagination_complete": funding_complete,
                "reached_start": True,
                "end_coverage_complete": funding_complete,
                "newest_settlement_time": self.event_time,
                "latest_period_ms": 8 * self.hour,
                "source": "TEST_FUNDING",
            }),
            patch("run_paper_backtest.fetch_historical_mark_prices", return_value={
                "candles": [{"time": self.event_time, "open": 2500.0}],
                "source": "TEST_MARK",
            }),
            patch("run_paper_backtest.load_archived_mark_price_history", return_value={
                "candles": [], "coverage_start_time": None,
                "coverage_end_time": None, "gap_count": 0,
                "source": "TEST_ARCHIVE",
            }),
        ]

    def test_complete_historical_funding_updates_both_timeframe_summaries(self):
        with ExitStack() as stack:
            for patcher in self._patches():
                stack.enter_context(patcher)
            result = run_market(
                "XAU/USD", self.args, self.start, self.start + 3 * self.hour
            )

        self.assertEqual(set(result["timeframes"]), {"4h", "1h"})
        for timeframe in ("4h", "1h"):
            report = result["timeframes"][timeframe]
            trade = report["trades"][0]
            self.assertTrue(trade["costs"]["funding_included"])
            self.assertAlmostEqual(trade["costs"]["funding_pnl"], -5.0)
            self.assertAlmostEqual(trade["costs"]["net_pnl"], 5.0)
            self.assertAlmostEqual(report["summary"]["net_pnl"], 5.0)
            self.assertEqual(
                report["summary"]["net_pnl_status"],
                "COMPLETE_WITH_HISTORICAL_FUNDING",
            )
            self.assertEqual(
                report["funding_data"]["mark_price_method"],
                "PREFER_1M_OPEN_FALLBACK_15M_OPEN_ONLY_AT_EXACT_SETTLEMENT_TIMESTAMP_NOT_TICK_EXACT",
            )

    def test_incomplete_funding_withholds_net_for_both_timeframes(self):
        with ExitStack() as stack:
            for patcher in self._patches(funding_complete=False):
                stack.enter_context(patcher)
            result = run_market(
                "XAU/USD", self.args, self.start, self.start + 3 * self.hour
            )

        for timeframe in ("4h", "1h"):
            report = result["timeframes"][timeframe]
            trade = report["trades"][0]
            self.assertFalse(trade["costs"]["funding_included"])
            self.assertIsNone(trade["costs"]["net_pnl"])
            self.assertEqual(
                trade["costs"]["funding_status"],
                "FUNDING_HISTORY_INCOMPLETE",
            )
            self.assertIsNone(report["summary"]["net_pnl"])
            self.assertEqual(report["summary"]["funding_excluded_trades"], 1)


if __name__ == "__main__":
    unittest.main()
