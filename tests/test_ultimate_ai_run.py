import unittest
import time
from unittest.mock import Mock, patch, call

import ultimate_ai
from ultimate_ai import UltimateAI


class UltimateAIRunTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.telegram = Mock()
        self.bot.performance = Mock()
        self.bot.deliver_pending_notifications = Mock()
        self.bot.normalize_candles = Mock(side_effect=lambda candles: candles)
        self.bot.evaluate_market_performance = Mock()
        self.bot.analyze_market = Mock(return_value=None)
        self.bot.register_and_send = Mock()

    @staticmethod
    def market_results():
        now_ms = int(time.time() * 1000)
        def candle(open_time):
            return {
                "time": open_time, "open": 100, "high": 101,
                "low": 99, "close": 100, "volume": 10,
            }
        return {
            market: {
                "status": "OK",
                "candles": [candle(now_ms - 960_000)],
                "age_minutes": 1.0,
                "timeframes": {
                    "1h": [candle(now_ms - 3_660_000)],
                    "4h": [candle(now_ms - 14_460_000)],
                },
            }
            for market in UltimateAI.MARKETS
        }

    @patch("ultimate_ai.fetch_market_data")
    def test_run_processes_both_markets_and_both_signal_timeframes(self, fetch_data):
        fetch_data.return_value = self.market_results()
        self.bot.run()
        fetch_data.assert_called_once()
        self.assertEqual(self.bot.normalize_candles.call_count, len(UltimateAI.MARKETS) * 3)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, len(UltimateAI.MARKETS) * 3)
        self.assertEqual(self.bot.analyze_market.call_count, len(UltimateAI.MARKETS) * 2)
        self.bot.deliver_pending_notifications.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()
        self.bot.register_and_send.assert_not_called()

    @patch("ultimate_ai.fetch_market_data")
    def test_run_registers_only_approved_payloads(self, fetch_data):
        fetch_data.return_value = self.market_results()
        approved_payload = {"market": "BTC/USD", "signal": "LONG", "timeframe": "4h", "quality_score": 82.0}
        self.bot.analyze_market.side_effect = [approved_payload, None, None, None]
        self.bot.run()
        self.bot.register_and_send.assert_called_once_with(approved_payload)
        self.assertEqual(self.bot.analyze_market.call_count, len(UltimateAI.MARKETS) * 2)
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    @patch("ultimate_ai.fetch_market_data")
    def test_run_dispatches_best_candidate_per_timeframe_across_both_markets(self, fetch_data):
        fetch_data.return_value = self.market_results()
        btc_four_hour = {
            "market": "BTC/USD", "signal": "LONG",
            "timeframe": "4h", "quality_score": 74.0,
        }
        btc_hourly = {
            "market": "BTC/USD", "signal": "SHORT",
            "timeframe": "1h", "quality_score": 91.0,
        }
        xau_four_hour = {
            "market": "XAU/USD", "signal": "SHORT",
            "timeframe": "4h", "quality_score": 89.0,
        }
        xau_hourly = {
            "market": "XAU/USD", "signal": "LONG",
            "timeframe": "1h", "quality_score": 80.0,
        }
        self.bot.analyze_market.side_effect = [
            btc_four_hour, btc_hourly, xau_four_hour, xau_hourly,
        ]

        self.bot.run()

        self.bot.register_and_send.assert_has_calls([
            call(xau_four_hour),
            call(btc_hourly),
        ])
        self.assertEqual(self.bot.register_and_send.call_count, 2)

    @patch("ultimate_ai.fetch_market_data")
    def test_run_saves_and_closes_after_market_data_failure(self, fetch_data):
        fetch_data.side_effect = RuntimeError("Simulated market data failure")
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
    def test_run_skips_unavailable_market_and_continues(self, fetch_data):
        results = self.market_results()
        results["BTC/USD"] = {"status": "ERROR", "error": "Simulated unavailable market"}
        fetch_data.return_value = results
        self.bot.run()
        self.assertEqual(self.bot.normalize_candles.call_count, 3)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 3)
        self.bot.analyze_market.assert_has_calls([
            call("XAU/USD", unittest.mock.ANY, timeframe="4h"),
            call("XAU/USD", unittest.mock.ANY, timeframe="1h"),
        ])
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
