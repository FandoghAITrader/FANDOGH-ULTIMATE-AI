import os
import tempfile
import unittest

from performance_engine import PerformanceEngine
from paper_metrics import PaperMetrics


class QuarantinedPaperInstrumentTests(unittest.TestCase):
    def test_instrument_mismatch_cannot_be_manually_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            filename = os.path.join(directory, "performance.json")
            engine = PerformanceEngine(filename=filename)
            record = {
                "id": 7,
                "market": "BTC/USD",
                "mode": "PAPER_ONLY",
                "direction": "LONG",
                "entry": 100.0,
                "stop_loss": 90.0,
                "take_profits": [110.0, 120.0, 130.0],
                "status": "REVIEW_REQUIRED",
                "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
                "position_size": {
                    "risk_budget": 10.0,
                    "instrument_type": "SPOT",
                    "quantity_unit": "BASE_ASSET",
                },
                "market_context": {"data_source": "TOOBIT_SPOT"},
            }
            engine.records = [record]
            engine.save()

            with self.assertRaisesRegex(ValueError, "quarantined"):
                engine.close_signal(7, "WIN", 110.0)

            self.assertEqual(engine.records[0]["status"], "REVIEW_REQUIRED")
            self.assertEqual(
                engine.records[0]["evaluation_status"],
                "INSTRUMENT_SOURCE_MISMATCH",
            )
            self.assertEqual(
                engine.records[0]["position_size"]["risk_budget"],
                10.0,
            )
            self.assertIsNone(engine.records[0].get("exit_price"))

    def test_instrument_mismatch_is_excluded_from_gross_metrics(self):
        record = {
            "id": 8,
            "market": "BTC/USD",
            "mode": "PAPER_ONLY",
            "direction": "LONG",
            "entry": 100.0,
            "stop_loss": 90.0,
            "take_profits": [110.0, 120.0, 130.0],
            "status": "CLOSED",
            "result": "WIN",
            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
            "exit_price": 110.0,
            "highest_target_hit": 1,
            "position_size": {"underlying_quantity": 1.0},
            "cost_model": {
                "fee_rate": 0.0005,
                "slippage_bps": 1.0,
            },
        }
        self.assertIsNone(PaperMetrics.trade_r_multiple(record))
        self.assertIsNone(PaperMetrics.trade_net_metrics(record))


if __name__ == "__main__":\n    unittest.main()