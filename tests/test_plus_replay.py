import unittest

import pandas as pd

from plus_replay import _trade_metrics, build_replay_report


class PlusReplayReportTests(unittest.TestCase):
    def _snapshot(self):
        rows = 40
        close = [100.0] * rows
        candles = pd.DataFrame({
            "time": list(range(1, rows + 1)),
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
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
