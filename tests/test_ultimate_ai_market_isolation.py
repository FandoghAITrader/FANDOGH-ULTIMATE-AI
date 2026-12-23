import unittest
from unittest.mock import Mock, patch

from ultimate_ai import UltimateAI


class UltimateAIMarketIsolationTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)

        self.bot.telegram = Mock()
        self.bot.performance = Mock()

        self.bot.deliver_pending_notifications = Mock()
        self.bot.normalize_candles = Mock(
            return_value=[{"close": 100}]
        )
        self.bot.evaluate_market_performance = Mock()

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
    def test_failure_in_btc_does_not_stop_xau_analysis(
        self,
        fetch_data,
    ):
        fetch_data.return_value = self.market_results()

        approved_xau_payload = {
            "market": "XAU/USD",
            "signal": "LONG",
        }

        def analyze_market(market, item):
            if market == "BTC/USD":
                raise RuntimeError(
                    "Simulated BTC analysis failure"
                )

            if market == "XAU/USD":
                return approved_xau_payload

            return None

        self.bot.analyze_market = Mock(
            side_effect=analyze_market
        )

        self.bot.run()

        fetch_data.assert_called_once()

        self.assertEqual(
            self.bot.analyze_market.call_count,
            2,
        )

        self.bot.analyze_market.assert_any_call(
            "BTC/USD",
            unittest.mock.ANY,
        )

        self.bot.analyze_market.assert_any_call(
            "XAU/USD",
            unittest.mock.ANY,
        )

        self.bot.register_and_send.assert_called_once_with(
            approved_xau_payload
        )

        self.assertEqual(
            self.bot.normalize_candles.call_count,
            2,
        )

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
