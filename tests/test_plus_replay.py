import unittest
from unittest.mock import patch

import pandas as pd

from plus_replay import (
    _trade_metrics, _validate_contract_quantity, build_replay_report, run_historical_replay,
)


class PlusReplayReportTests(unittest.TestCase):
    def _snapshot(self):
        rows = 40
        close = [100.0] * rows
        candles = pd.DataFrame({
            "time": [1_000 + index * 60_000 for index in range(rows)],
            "open": close,
            "high": [value + 0.5 for value in close],
            "low": [value - 0.5 for value in close],
            "close": close,
            "volume": [100.0] * rows,
        })
        return {
            "market": "BTC/USD",
            "timeframe": "1h",
            "candles": candles,
            "market_context": {
                "status": "OK",
                "data_source": "TOOBIT_PERPETUAL",
                "source_symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
            },
            "trading_rules": {
                "market": "BTC/USD",
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": "1",
                "quantity_unit": "CONTRACTS",
                "lot_size_unit": "BASE_ASSET",
                "step_size": "0.1",
                "min_qty": "0.1",
                "max_qty": "100",
            },
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
        }

    def _closed_trade(self):
        return {
            "side": "LONG",
            "signal_index": 0,
            "entry_index": 1,
            "exit_index": 3,
            "entry": 110.0,
            "stop": 100.0,
            "target": 130.0,
            "exit_reason": "TARGET",
            "gross_r": 2.0,
            "estimated_cost_r": 0.5,
            "net_r": 1.5,
            "status": "CLOSED",
        }

    def _funding(self):
        return {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "source": "TOOBIT_PUBLIC_HISTORICAL_FUNDING_RATE",
            "pagination_complete": True,
            "start_time": 61_000,
            "end_time": 181_000,
            "records": [{
                "id": 77,
                "symbol": "BTC-SWAP-USDT",
                "settle_time": 121_000,
                "settle_rate": 0.001,
                "source": "TOOBIT_HISTORY_FUNDING_RATE",
            }],
        }

    def _marks(self):
        return {
            "market": "BTC/USD",
            "symbol": "BTC-SWAP-USDT",
            "interval": "1m",
            "source": "TOOBIT_HISTORICAL_MARK_PRICE_KLINES",
            "empty_page_ranges": [],
            "candles": [{"time": 121_000, "open": 100.0, "close": 100.1}],
        }

    def test_report_is_reproducible_paper_only_and_funding_explicitly_excluded(self):
        first = build_replay_report(self._snapshot(), 0.0006, 2.0)
        second = build_replay_report(self._snapshot(), 0.0006, 2.0)
        self.assertEqual(first["coverage"]["sha256"], second["coverage"]["sha256"])
        self.assertEqual(first["mode"], "PAPER_RESEARCH_ONLY")
        self.assertEqual(first["decision_effect"], "NONE")
        self.assertEqual(first["orders_submitted"], 0)
        self.assertFalse(first["profitability_claim"])
        self.assertFalse(first["cost_model"]["funding_included"])
        self.assertEqual(first["cost_model"]["funding_status"], "NOT_APPLIED")
        self.assertIn("LONG", first["by_side"])
        self.assertIn("SHORT", first["by_side"])

    def test_trade_metrics_calculate_profit_factor_and_drawdown_in_r(self):
        metrics = _trade_metrics([
            {"status": "CLOSED", "net_r": 2.0},
            {"status": "CLOSED", "net_r": -1.0},
            {"status": "CLOSED", "net_r": -1.0},
            {"status": "OPEN_AT_END", "net_r": None},
        ])
        self.assertEqual(metrics["closed_trades"], 3)
        self.assertEqual(metrics["profit_factor"], 1.0)
        self.assertEqual(metrics["max_drawdown_r"], 2.0)
        self.assertEqual(metrics["total_net_r"], 0.0)

    def test_rejects_snapshot_that_can_affect_production_decisions(self):
        snapshot = self._snapshot()
        snapshot["decision_effect"] = "MODIFY_SIGNAL"
        with self.assertRaises(ValueError):
            build_replay_report(snapshot, 0.0006, 2.0)

    def test_rejects_invalid_cost_assumptions(self):
        with self.assertRaises(ValueError):
            build_replay_report(self._snapshot(), -0.1, 2.0)
        with self.assertRaises(ValueError):
            build_replay_report(self._snapshot(), 0.0006, float("nan"))

    def test_funding_adjustment_uses_exact_settlement_mark_and_reports_adjusted_metrics(self):
        with patch("plus_replay.shadow_sweep_fvg", return_value={
            "trades": [self._closed_trade()],
            "assumptions": {"funding_included": False},
        }):
            report = build_replay_report(
                self._snapshot(), 0.0006, 2.0,
                funding_history=self._funding(),
                mark_price_history=self._marks(),
                quantity_contracts=1.0,
            )
        self.assertTrue(report["cost_model"]["funding_included"])
        self.assertEqual(report["cost_model"]["funding_status"], "APPLIED")
        self.assertEqual(report["cost_model"]["funding_event_count"], 1)
        self.assertAlmostEqual(report["trades"][0]["net_r_after_funding"], 1.49)
        self.assertAlmostEqual(report["overall_after_funding"]["expectancy_net_r"], 1.49)
        self.assertEqual(report["orders_submitted"], 0)

    def test_missing_exact_settlement_mark_fails_closed(self):
        marks = self._marks()
        marks["candles"] = []
        with patch("plus_replay.shadow_sweep_fvg", return_value={
            "trades": [self._closed_trade()], "assumptions": {},
        }):
            with self.assertRaises(ValueError):
                build_replay_report(
                    self._snapshot(), 0.0006, 2.0,
                    funding_history=self._funding(),
                    mark_price_history=marks,
                    quantity_contracts=1.0,
                )

    def test_run_historical_replay_fetches_funding_and_1m_marks_for_exact_trade_window(self):
        snapshot = self._snapshot()
        trade = self._closed_trade()
        with patch("plus_replay.fetch_historical_research_snapshot", return_value=snapshot), \
             patch("plus_replay.shadow_sweep_fvg", return_value={
                 "trades": [trade], "assumptions": {"funding_included": False},
             }), \
             patch("market_data.fetch_historical_funding_rates", return_value=self._funding()) as funding_fetch, \
             patch("market_data.fetch_historical_mark_prices", return_value=self._marks()) as mark_fetch:
            report = run_historical_replay(
                "BTC/USD", "1h", 1_000, 2_500_000, 0.0006, 2.0, 1.0,
            )
        funding_fetch.assert_called_once_with("BTC/USD", 61_000, 181_000)
        mark_fetch.assert_called_once_with("BTC/USD", 61_000, 181_000, interval="1m")
        self.assertEqual(report["cost_model"]["funding_status"], "APPLIED")
        self.assertEqual(report["cost_model"]["funding_event_count"], 1)
        self.assertEqual(report["trades"][0]["funding"]["status"], "OK")
        self.assertEqual(report["assumptions"]["raw_shadow_replay_funding_included"], False)
        self.assertEqual(report["assumptions"]["funding_adjustment_applied"], True)
        self.assertEqual(report["assumptions"]["funding_adjustment_scope"],
                         "CLOSED_TRADES_WITH_POSITIVE_HOLDING_DURATION")
        self.assertEqual(report["orders_submitted"], 0)

    def test_no_closed_trades_skips_funding_and_mark_price_downloads(self):
        snapshot = self._snapshot()
        with patch("plus_replay.fetch_historical_research_snapshot", return_value=snapshot), \
             patch("plus_replay.shadow_sweep_fvg", return_value={
                 "trades": [{"status": "OPEN_AT_END", "side": "LONG"}],
                 "assumptions": {},
             }), \
             patch("market_data.fetch_historical_funding_rates") as funding_fetch, \
             patch("market_data.fetch_historical_mark_prices") as mark_fetch:
            report = run_historical_replay(
                "BTC/USD", "1h", 1_000, 2_500_000, 0.0006, 2.0,
            )
        funding_fetch.assert_not_called()
        mark_fetch.assert_not_called()
        self.assertEqual(report["cost_model"]["funding_status"], "NOT_APPLIED")
        self.assertEqual(report["orders_submitted"], 0)

    def test_zero_duration_closed_trade_requires_no_funding_download(self):
        snapshot = self._snapshot()
        trade = self._closed_trade()
        trade["exit_index"] = trade["entry_index"]
        with patch("plus_replay.fetch_historical_research_snapshot", return_value=snapshot), \
             patch("plus_replay.shadow_sweep_fvg", return_value={
                 "trades": [trade], "assumptions": {},
             }), \
             patch("market_data.fetch_historical_funding_rates") as funding_fetch, \
             patch("market_data.fetch_historical_mark_prices") as mark_fetch:
            report = run_historical_replay(
                "BTC/USD", "1h", 1_000, 2_500_000, 0.0006, 2.0,
            )
        funding_fetch.assert_not_called()
        mark_fetch.assert_not_called()
        self.assertEqual(report["cost_model"]["funding_status"], "NOT_REQUIRED_NO_SETTLEMENTS")
        self.assertEqual(report["trades"][0]["net_r_after_funding"], report["trades"][0]["net_r"])
        self.assertEqual(report["trades"][0]["funding"]["funding_event_count"], 0)

    def test_mixed_zero_and_positive_duration_trades_adjust_only_eligible_trade(self):
        zero = self._closed_trade()
        zero["exit_index"] = zero["entry_index"]
        positive = self._closed_trade()
        positive["side"] = "SHORT"
        with patch("plus_replay.shadow_sweep_fvg", return_value={
            "trades": [zero, positive], "assumptions": {},
        }):
            report = build_replay_report(
                self._snapshot(), 0.0006, 2.0,
                funding_history=self._funding(),
                mark_price_history=self._marks(),
                quantity_contracts=1.0,
            )
        self.assertEqual(report["cost_model"]["funding_event_count"], 1)
        self.assertEqual(report["trades"][0]["funding"]["status"],
                         "NOT_REQUIRED_NO_SETTLEMENTS")
        self.assertEqual(report["trades"][0]["net_r_after_funding"], 1.5)
        self.assertEqual(report["trades"][1]["funding"]["status"], "OK")
        self.assertAlmostEqual(report["trades"][1]["net_r_after_funding"], 1.51)

    def test_historical_replay_requires_quantity_before_requesting_funding(self):
        snapshot = self._snapshot()
        with patch("plus_replay.fetch_historical_research_snapshot", return_value=snapshot), \
             patch("plus_replay.shadow_sweep_fvg", return_value={
                 "trades": [self._closed_trade()], "assumptions": {},
             }), \
             patch("market_data.fetch_historical_funding_rates") as funding_fetch, \
             patch("market_data.fetch_historical_mark_prices") as mark_fetch:
            with self.assertRaisesRegex(ValueError, "quantity-contracts"):
                run_historical_replay(
                    "BTC/USD", "1h", 1_000, 2_500_000, 0.0006, 2.0,
                )
        funding_fetch.assert_not_called()
        mark_fetch.assert_not_called()

    def test_contract_quantity_must_match_exchange_lot_size(self):
        rules = self._snapshot()["trading_rules"]
        self.assertEqual(_validate_contract_quantity(1.0, rules), 1.0)
        with self.assertRaises(ValueError):
            _validate_contract_quantity(1.05, rules)
        with self.assertRaises(ValueError):
            _validate_contract_quantity(0.01, rules)


if __name__ == "__main__":
    unittest.main(verbosity=2)
