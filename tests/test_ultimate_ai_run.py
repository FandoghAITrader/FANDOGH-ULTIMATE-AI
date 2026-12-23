
import unittest
from unittest.mock import Mock, patch

import ultimate_ai
from ultimate_ai import UltimateAI


class UltimateAIRunTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.telegram = Mock()
        self.bot.performance = Mock()

        self.bot.deliver_pending_notifications = Mock()
        self.bot.normalize_candles = Mock(
            return_value=[{"close": 100}]
        )
        self.bot.evaluate_market_performance = Mock()
        self.bot.analyze_market = Mock(return_value=None)
        self.bot.register_and_send = Mock()

    @staticmethod
    def market_results():
        return {
            market: {
                "status": "OK",
                "candles": [{"close": 100}],
                "age_minutes": 1.0,
                "timeframes": {},
            }
            for market in UltimateAI.MARKETS
        }

    @patch("ultimate_ai.fetch_market_data")
    def test_run_processes_both_available_markets(self, fetch_data):
        fetch_data.return_value = self.market_results()

        self.bot.run()

        fetch_data.assert_called_once()
        self.assertEqual(
            self.bot.normalize_candles.call_count,
            len(UltimateAI.MARKETS),
        )
        self.assertEqual(
            self.bot.evaluate_market_performance.call_count,
            len(UltimateAI.MARKETS),
        )
        self.assertEqual(
            self.bot.analyze_market.call_count,
            len(UltimateAI.MARKETS),
        )

        self.bot.deliver_pending_notifications.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()
        self.bot.register_and_send.assert_not_called()

    @patch("ultimate_ai.fetch_market_data")
    def test_run_registers_only_approved_payloads(self, fetch_data):
        fetch_data.return_value = self.market_results()

        approved_payload = {
            "market": "BTC/USD",
            "signal": "LONG",
        }

        self.bot.analyze_market.side_effect = [
            approved_payload,
            None,
        ]

        self.bot.run()

        self.bot.register_and_send.assert_called_once_with(
            approved_payload
        )
        self.assertEqual(
            self.bot.analyze_market.call_count,
            len(UltimateAI.MARKETS),
        )

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    @patch("ultimate_ai.fetch_market_data")
    def test_run_saves_and_closes_after_market_data_failure(
        self,
        fetch_data,
    ):
        fetch_data.side_effect = RuntimeError(
            "Simulated market data failure"
        )

        self.bot.run()

        fetch_data.assert_called_once()
        self.bot.deliver_pending_notifications.assert_called_once()

        self.bot.normalize_candles.assert_not_called()
        self.bot.evaluate_market_performance.assert_not_called()
        self.bot.analyze_market.assert_not_called()
        self.bot.register_and_send.assert_not_called()

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    @patch("ultimate_ai.fetch_market_data")
    def test_run_skips_unavailable_market_and_continues(
        self,
        fetch_data,
    ):
        results = self.market_results()
        results["BTC/USD"] = {
            "status": "ERROR",
            "error": "Simulated unavailable market",
        }
        fetch_data.return_value = results

        self.bot.run()

        self.bot.normalize_candles.assert_called_once()
        self.bot.evaluate_market_performance.assert_called_once()
        self.bot.analyze_market.assert_called_once()

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
