import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from ultimate_ai import UltimateAI


def paper_report(market="BTC/USD", budget=10.0, cap=20.0):
    return {
        "market": market,
        "direction": "LONG",
        "entry": 100.0,
        "stop_loss": 95.0,
        "take_profits": [105.0, 110.0, 115.0],
        "aggregate_risk_cap": cap,
        "risk": {
            "direction": "LONG",
            "entry": 100.0,
            "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "position_size": {
                "quantity": budget / 5.0,
                "quantity_unit": "BASE_ASSET",
                "underlying_quantity": budget / 5.0,
                "estimated_stop_loss": budget * 0.95,
                "risk_budget": budget,
                "instrument_type": "SPOT",
                "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
            },
        },
    }


class AggregateRiskReservationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(self.temp_dir.name, "performance.json")
        self.engine = PerformanceEngine(self.filename)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_multiple_positions_same_market_fit_under_aggregate_cap(self):
        first = self.engine.register_signal(paper_report("BTC/USD", 10, 20))
        second = self.engine.register_signal(paper_report("BTC/USD", 10, 20))
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(len(self.engine.records), 2)

    def test_new_position_is_rejected_when_aggregate_cap_would_be_exceeded(self):
        self.engine.register_signal(paper_report("BTC/USD", 10, 20))
        self.engine.register_signal(paper_report("XAU/USD", 10, 20))
        third = self.engine.register_signal(paper_report("BTC/USD", 0.5, 20))
        self.assertIsNone(third)
        self.assertEqual(len(self.engine.records), 2)

    def test_review_required_position_keeps_its_full_risk_reservation(self):
        signal_id = self.engine.register_signal(paper_report("BTC/USD", 10, 20))
        self.engine.records[0]["status"] = "REVIEW_REQUIRED"
        self.engine.save()

        accepted = self.engine.register_signal(paper_report("XAU/USD", 10, 20))
        rejected = self.engine.register_signal(paper_report("BTC/USD", 0.5, 20))

        self.assertIsNotNone(signal_id)
        self.assertIsNotNone(accepted)
        self.assertIsNone(rejected)

    def test_active_legacy_position_without_sizing_fails_closed(self):
        self.engine.register_signal({
            "market": "BTC/USD",
            "direction": "LONG",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
        })
        result = self.engine.register_signal(paper_report("XAU/USD", 10, 20))
        self.assertIsNone(result)

    def test_candidate_with_missing_risk_metadata_is_rejected(self):
        report = paper_report()
        del report["risk"]["position_size"]
        result = self.engine.register_signal(report)
        self.assertIsNone(result)


class PortfolioRiskBudgetTests(unittest.TestCase):
    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.PAPER_BALANCE = 1000.0
        self.bot.MAX_AGGREGATE_RISK_PERCENT = 2.0
        self.bot.risk_engine = SimpleNamespace(max_risk_percent=1.0)
        self.bot.performance = Mock()
        self.bot.performance.records_snapshot.return_value = []

    @staticmethod
    def active_record(status="OPEN", budget=10.0):
        return {
            "status": status,
            "position_size": {
                "risk_budget": budget,
                "estimated_stop_loss": budget * 0.9,
            },
        }

    def test_empty_portfolio_allows_one_percent_per_trade(self):
        result = self.bot.portfolio_risk_budget()
        self.assertEqual(result["available"], 10.0)
        self.assertEqual(result["aggregate_cap"], 20.0)

    def test_existing_position_leaves_residual_portfolio_budget(self):
        self.bot.performance.records_snapshot.return_value = [
            self.active_record("OPEN", 15.0)
        ]
        result = self.bot.portfolio_risk_budget()
        self.assertEqual(result["active_reserved"], 15.0)
        self.assertEqual(result["available"], 5.0)

    def test_active_reservation_logs_lifecycle_diagnostics(self):
        record = self.active_record("OPEN", 10.0)
        record.update({
            "id": 42,
            "market": "BTC/USD",
            "timeframe": "1h",
            "direction": "LONG",
            "created_at": "2026-12-27T10:00:00+00:00",
            "evaluation_status": "NO_LEVEL_TOUCHED",
            "last_evaluated_candle_time": 1798365600000,
        })
        self.bot.performance.records_snapshot.return_value = [record]

        with self.assertLogs("FANDOGH_ULTIMATE_AI", level="INFO") as captured:
            result = self.bot.portfolio_risk_budget()

        self.assertEqual(result["active_reserved"], 10.0)
        output = "\\n".join(captured.output)
        self.assertIn("record_id=42", output)
        self.assertIn("market=BTC/USD", output)
        self.assertIn("timeframe=1h", output)
        self.assertIn("status=OPEN", output)
        self.assertIn("evaluation_status=NO_LEVEL_TOUCHED", output)
        self.assertIn("risk_budget=10.0000", output)

    def test_review_required_position_counts_toward_portfolio_cap(self):
        self.bot.performance.records_snapshot.return_value = [
            self.active_record("REVIEW_REQUIRED", 10.0)
        ]
        result = self.bot.portfolio_risk_budget()
        self.assertEqual(result["available"], 10.0)

    def test_missing_active_position_metadata_fails_closed(self):
        self.bot.performance.records_snapshot.return_value = [
            {"status": "OPEN", "position_size": None}
        ]
        self.assertIsNone(self.bot.portfolio_risk_budget())

    def test_closed_position_does_not_consume_risk_budget(self):
        self.bot.performance.records_snapshot.return_value = [
            self.active_record("CLOSED", 20.0)
        ]
        result = self.bot.portfolio_risk_budget()
        self.assertEqual(result["available"], 10.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
