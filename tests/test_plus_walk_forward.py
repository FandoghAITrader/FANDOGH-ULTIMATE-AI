import unittest
from unittest.mock import patch

import pandas as pd

from plus_walk_forward import walk_forward_replay


CONTEXT = {
    "status": "OK",
    "data_source": "TOOBIT_PERPETUAL",
    "source_symbol": "BTC-SWAP-USDT",
    "instrument_type": "USDT_PERPETUAL",
}


def frame(rows=50):
    close = [100.0] * rows
    return pd.DataFrame({
        "time": [1_000 + i * 60_000 for i in range(rows)],
        "open": close,
        "high": [value + 0.5 for value in close],
        "low": [value - 0.5 for value in close],
        "close": close,
        "volume": [100.0] * rows,
    })


class WalkForwardTests(unittest.TestCase):
    def test_creates_chronological_expanding_oos_folds(self):
        calls = []

        def fake_strategy(data, **kwargs):
            calls.append((len(data), kwargs["start_index"]))
            return {"trades": []}

        with patch("plus_walk_forward.shadow_sweep_fvg", side_effect=fake_strategy):
            report = walk_forward_replay(
                frame(50), "BTC/USD", CONTEXT, 0.0006, 2.0,
                folds=4, warmup_rows=30,
            )
        self.assertEqual(calls, [(35, 30), (40, 35), (45, 40), (50, 45)])
        self.assertEqual(report["fold_count"], 4)
        self.assertEqual(report["test_candles"], 20)
        self.assertEqual(report["overall_oos"]["closed_trades"], 0)
        self.assertEqual(report["decision_effect"], "NONE")
        self.assertEqual(report["orders_submitted"], 0)
        self.assertFalse(report["profitability_claim"])

    def test_rejects_trades_from_warmup_or_outside_fold(self):
        def fake_strategy(data, **kwargs):
            return {"trades": [{
                "status": "CLOSED", "signal_index": kwargs["start_index"] - 1,
                "net_r": 1.0,
            }]}

        with patch("plus_walk_forward.shadow_sweep_fvg", side_effect=fake_strategy):
            with self.assertRaisesRegex(ValueError, "outside"):
                walk_forward_replay(
                    frame(50), "BTC/USD", CONTEXT, 0.0006, 2.0,
                    folds=2, warmup_rows=30,
                )

    def test_open_at_fold_end_is_not_counted_as_closed(self):
        def fake_strategy(data, **kwargs):
            return {"trades": [{
                "status": "OPEN_AT_END", "signal_index": kwargs["start_index"],
                "net_r": None,
            }]}

        with patch("plus_walk_forward.shadow_sweep_fvg", side_effect=fake_strategy):
            report = walk_forward_replay(
                frame(50), "BTC/USD", CONTEXT, 0.0006, 2.0,
                folds=2, warmup_rows=30,
            )
        self.assertEqual(report["overall_oos"]["closed_trades"], 0)
        self.assertEqual(report["open_at_fold_boundaries"], 2)

    def test_rejects_invalid_timestamp_or_fold_configuration(self):
        bad = frame(50)
        bad.loc[10, "time"] = bad.loc[9, "time"]
        with self.assertRaises(ValueError):
            walk_forward_replay(bad, "BTC/USD", CONTEXT, 0.0006, 2.0)
        with self.assertRaises(ValueError):
            walk_forward_replay(frame(50), "BTC/USD", CONTEXT, 0.0006, 2.0, folds=1)
        with self.assertRaises(ValueError):
            walk_forward_replay(frame(50), "BTC/USD", CONTEXT, 0.0006, 2.0, warmup_rows=29)


if __name__ == "__main__":
    unittest.main(verbosity=2)
