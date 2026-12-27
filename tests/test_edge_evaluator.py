import unittest

from edge_evaluator import evaluate_edge, _confidence_band


def closed_trade(
    signal_id,
    market="BTC/USD",
    timeframe="1h",
    strategy="TREND_FOLLOWING",
    regime="BULLISH",
    confidence=75,
    won=True,
):
    record = {
        "id": signal_id,
        "mode": "PAPER_ONLY",
        "status": "CLOSED",
        "market": market,
        "timeframe": timeframe,
        "strategy": strategy,
        "direction": "LONG",
        "entry": 100.0,
        "stop_loss": 90.0,
        "take_profits": [110.0, 120.0, 130.0],
        "highest_target_hit": 3 if won else 0,
        "result": "WIN" if won else "LOSS",
        "evaluation_status": "TP3_TOUCHED" if won else "STOP_LOSS_TOUCHED",
        "confidence": confidence,
        "created_at": f"2026-12-{(signal_id % 27) + 1:02d}T10:00:00+00:00",
        "closed_at": f"2026-12-{(signal_id % 27) + 1:02d}T11:00:00+00:00",
        "market_context": {"market_trend": regime},
    }
    return record


class EdgeEvaluatorTests(unittest.TestCase):
    def test_splits_per_market_timeframe_strategy_regime_and_confidence(self):
        records = [
            closed_trade(1, market="BTC/USD", timeframe="1h", strategy="TREND_FOLLOWING"),
            closed_trade(2, market="XAU/USD", timeframe="4h", strategy="BREAKOUT", regime="BEARISH", won=False),
            {
                "id": 3, "mode": "PAPER_ONLY", "status": "OPEN",
                "market": "BTC/USD", "timeframe": "1h",
            },
            {
                "id": 4, "mode": "LIVE", "status": "CLOSED",
                "market": "BTC/USD", "timeframe": "1h",
            },
        ]
        report = evaluate_edge(records)
        self.assertEqual(report["paper_records"], 3)
        self.assertEqual(report["closed_signals"], 2)
        self.assertEqual(report["measured_signals"], 2)
        self.assertEqual(report["open_records"], 1)
        self.assertIn("BTC/USD", report["dimensions"]["market"])
        self.assertIn("XAU/USD", report["dimensions"]["market"])
        self.assertIn("1H", report["dimensions"]["timeframe"])
        self.assertIn("BREAKOUT", report["dimensions"]["strategy"])
        self.assertIn("BEARISH", report["dimensions"]["regime"])
        self.assertIn("70_79", report["dimensions"]["confidence_band"])

    def test_small_samples_are_never_labelled_actionable(self):
        report = evaluate_edge([closed_trade(1)])
        self.assertEqual(report["evidence_level"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(
            report["dimensions"]["market"]["BTC/USD"]["evidence_level"],
            "INSUFFICIENT_SAMPLE",
        )
        self.assertIsNotNone(report["sample_warning"])

    def test_thirty_measured_trades_reach_actionable_sample(self):
        report = evaluate_edge([closed_trade(i) for i in range(1, 31)])
        self.assertEqual(report["measured_signals"], 30)
        self.assertEqual(report["evidence_level"], "ACTIONABLE_SAMPLE")

    def test_unmeasurable_closed_records_are_counted_as_excluded(self):
        invalid = closed_trade(1)
        invalid["take_profits"] = [101.0]
        report = evaluate_edge([invalid])
        self.assertEqual(report["closed_signals"], 1)
        self.assertEqual(report["measured_signals"], 0)
        self.assertEqual(report["excluded_signals"], 1)

    def test_invalid_input_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_edge({"not": "a list"})
        with self.assertRaises(ValueError):
            evaluate_edge([closed_trade(1), None])

    def test_confidence_band_boundaries(self):
        self.assertEqual(_confidence_band({"confidence": 60}), "60_69")
        self.assertEqual(_confidence_band({"confidence": 70}), "70_79")
        self.assertEqual(_confidence_band({"confidence": 90}), "90_100")
        self.assertEqual(_confidence_band({"confidence": 101}), "UNKNOWN")
        self.assertEqual(_confidence_band({"confidence": True}), "UNKNOWN")


if __name__ == "__main__":
    unittest.main(verbosity=2)
