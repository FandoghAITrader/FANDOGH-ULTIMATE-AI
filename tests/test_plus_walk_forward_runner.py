import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from plus_walk_forward_runner import (
    _write_json_atomic,
    run_historical_walk_forward,
)


class WalkForwardRunnerTests(unittest.TestCase):
    def _snapshot(self):
        candles = pd.DataFrame({
            "time": [1_000, 61_000, 121_000],
            "open": [100.0, 100.0, 100.0],
            "high": [101.0, 101.0, 101.0],
            "low": [99.0, 99.0, 99.0],
            "close": [100.0, 100.0, 100.0],
            "volume": [10.0, 10.0, 10.0],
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
                "timeframe": "1h",
            },
            "requested_start_time": 1_000,
            "requested_end_time": 121_000,
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
        }

    def test_runs_only_on_verified_snapshot_and_marks_paper_boundary(self):
        expected = {
            "market": "BTC/USD",
            "timeframe": "1h",
            "fold_count": 2,
            "test_candles": 2,
            "closed_trade_count": 0,
            "open_at_fold_boundaries": 0,
            "overall_oos": {"expectancy_net_r": None},
            "mode": "PAPER_RESEARCH_ONLY",
            "decision_effect": "NONE",
            "orders_submitted": 0,
        }
        with patch(
            "plus_walk_forward_runner.fetch_historical_research_snapshot",
            return_value=self._snapshot(),
        ) as fetch, patch(
            "plus_walk_forward_runner.walk_forward_replay",
            return_value=expected,
        ) as replay:
            report = run_historical_walk_forward(
                "BTC/USD", "1h", 1_000, 121_000, 0.0006, 2.0,
                folds=2, warmup_rows=30,
            )
        fetch.assert_called_once_with("BTC/USD", "1h", 1_000, 121_000)
        replay.assert_called_once()
        self.assertEqual(report["orders_submitted"], 0)
        self.assertEqual(report["decision_effect"], "NONE")
        self.assertTrue(report["trading_rules_verified"])
        self.assertEqual(report["requested_coverage"]["start_time_ms"], 1_000)

    def test_rejects_snapshot_with_wrong_market_or_mode(self):
        bad = self._snapshot()
        bad["mode"] = "LIVE"
        with patch(
            "plus_walk_forward_runner.fetch_historical_research_snapshot",
            return_value=bad,
        ):
            with self.assertRaisesRegex(ValueError, "verified PAPER"):
                run_historical_walk_forward(
                    "BTC/USD", "1h", 1_000, 121_000, 0.0006, 2.0,
                    folds=2, warmup_rows=30,
                )

    def test_atomic_report_writer_produces_valid_json(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "nested" / "report.json"
            result = _write_json_atomic(destination, {"orders_submitted": 0, "ok": True})
            self.assertEqual(result, destination)
            self.assertEqual(json.loads(destination.read_text()), {
                "orders_submitted": 0, "ok": True,
            })
            self.assertFalse(destination.with_name("report.json.tmp").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
