import unittest
import time
from unittest.mock import Mock, patch

from ultimate_ai import UltimateAI


class UltimateAIMarketIsolationTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.telegram = Mock()
        self.bot.performance = Mock()
        self.bot.performance.records_snapshot.return_value = []
        self.bot.global_macro_monitor = Mock()
        self.bot.global_macro_monitor.assess.return_value = {
            "status": "NORMAL", "risk_multiplier": 1.0,
            "events": [], "successful_sources": ["TEST"],
            "failed_sources": [], "mode": "PAPER_ONLY",
        }
        self.bot.global_crisis_monitor = Mock()
        self.bot.global_crisis_monitor.assess.return_value = {
            "status": "NORMAL", "risk_multiplier": 1.0,
            "events": [], "successful_sources": ["TEST"],
            "failed_sources": [], "mode": "PAPER_ONLY",
        }
        self.bot.deliver_pending_notifications = Mock()
        self.bot.normalize_candles = Mock(side_effect=lambda candles: candles)
        self.bot.evaluate_market_performance = Mock()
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
    def test_failure_in_btc_does_not_stop_xau_analysis(self, fetch_data):
        fetch_data.return_value = self.market_results()
        approved_xau_payload = {
            "market": "XAU/USD", "signal": "LONG", "timeframe": "1h",
        }

        def analyze_market(market, item, timeframe=None):
            if market == "BTC/USD" and timeframe == "4h":
                raise RuntimeError("Simulated BTC 4h analysis failure")
            if market == "XAU/USD" and timeframe == "1h":
                return approved_xau_payload
            return None

        self.bot.analyze_market = Mock(side_effect=analyze_market)
        self.bot.run()

        fetch_data.assert_called_once()
        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.bot.analyze_market.assert_any_call(
            "BTC/USD", unittest.mock.ANY, timeframe="4h"
        )
        self.bot.analyze_market.assert_any_call(
            "XAU/USD", unittest.mock.ANY, timeframe="1h"
        )
        self.bot.register_and_send.assert_called_once_with(approved_xau_payload)
        self.assertEqual(self.bot.normalize_candles.call_count, 6)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 6)
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


    @patch("ultimate_ai.logger.warning")
    @patch("ultimate_ai.MarketRegimeEngine.analyze", side_effect=ValueError("insufficient closed candles"))
    @patch("ultimate_ai.TechnicalIndicators.calculate", return_value={})
    @patch("ultimate_ai.fetch_market_data")
    def test_regime_value_error_warns_and_signal_analysis_continues(
        self, fetch_data, _calculate, regime_analyze, warning
    ):
        fetch_data.return_value = self.market_results()
        self.bot.analyze_market = Mock(return_value=None)

        self.bot.run()

        # Each market attempts 4h, 1h, and 15m; expected warm-up errors
        # must be downgraded to warnings without aborting either market.
        self.assertEqual(regime_analyze.call_count, 6)
        self.assertEqual(warning.call_count, 6)
        self.assertTrue(
            any(
                "regime snapshot unavailable" in str(call.args[0])
                and "insufficient closed candles" in str(call.args)
                for call in warning.call_args_list
            ),
            warning.call_args_list,
        )
        self.assertEqual(self.bot.analyze_market.call_count, 4)
        self.assertEqual(self.bot.evaluate_market_performance.call_count, 6)
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

if __name__ == "__main__":
    unittest.main(verbosity=2)
