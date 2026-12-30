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

    def test_real_sweep_fvg_signal_is_counted_only_in_its_oos_fold(self):
        data = frame(40)
        data.loc[26, ["open", "high", "low", "close"]] = [99.5, 100.0, 98.0, 99.8]
        data.loc[30, ["open", "high", "low", "close"]] = [102.5, 103.0, 102.0, 102.8]
        data.loc[31, ["open", "high", "low", "close"]] = [103.0, 104.0, 102.5, 103.5]
        data.loc[32, ["open", "high", "low", "close"]] = [103.5, 114.0, 103.0, 113.0]
        report = walk_forward_replay(
            data, "BTC/USD", CONTEXT, 0.0, 0.0,
            folds=2, warmup_rows=30,
        )
        self.assertEqual(report["folds"][0]["closed_trades"], 1)
        self.assertEqual(report["folds"][1]["closed_trades"], 0)
        self.assertEqual(report["closed_trade_count"], 1)
        self.assertEqual(report["overall_oos"]["total_net_r"], 2.0)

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

    def test_report_contains_reproducible_data_and_cost_metadata(self):
        report = walk_forward_replay(
            frame(50), "BTC/USD", CONTEXT, 0.0006, 2.0,
            folds=2, warmup_rows=30,
        )
        self.assertEqual(len(report["data_sha256"]), 64)
        self.assertEqual(report["data_source"], "TOOBIT_PERPETUAL")
        self.assertEqual(report["fee_rate_per_side"], 0.0006)
        self.assertEqual(report["slippage_bps_per_side"], 2.0)
        self.assertEqual(report["coverage_start_time"], 1_000)
        self.assertEqual(report["coverage_end_time"], 1_000 + 49 * 60_000)
        self.assertIn("FUNDING_EXCLUDED", report["cost_model"])

    def test_rejects_non_integer_or_infinite_timestamps(self):
        for value in (float("inf"), 1_000.5):
            bad = frame(50)
            bad.loc[0, "time"] = value
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    walk_forward_replay(
                        bad, "BTC/USD", CONTEXT, 0.0006, 2.0,
                        folds=2, warmup_rows=30,
                    )

    def test_rejects_wrong_perpetual_provenance(self):
        bad_context = dict(CONTEXT, data_source="SPOT")
        with self.assertRaisesRegex(ValueError, "Toobit USDT perpetual"):
            walk_forward_replay(
                frame(50), "BTC/USD", bad_context, 0.0006, 2.0,
                folds=2, warmup_rows=30,
            )

    def test_rejects_non_finite_or_negative_execution_costs(self):
        for fee, slippage in ((float("nan"), 2.0), (-0.001, 2.0), (0.0006, float("inf")), (0.0006, -1.0)):
            with self.subTest(fee=fee, slippage=slippage):
                with self.assertRaises(ValueError):
                    walk_forward_replay(
                        frame(50), "BTC/USD", CONTEXT, fee, slippage,
                        folds=2, warmup_rows=30,
                    )

    def test_rejects_inconsistent_or_non_finite_ohlcv(self):
        bad_high = frame(50)
        bad_high.loc[5, "high"] = 90.0
        bad_nan = frame(50)
        bad_nan.loc[7, "volume"] = float("nan")
        for bad in (bad_high, bad_nan):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "OHLCV"):
                    walk_forward_replay(
                        bad, "BTC/USD", CONTEXT, 0.0006, 2.0,
                        folds=2, warmup_rows=30,
                    )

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
