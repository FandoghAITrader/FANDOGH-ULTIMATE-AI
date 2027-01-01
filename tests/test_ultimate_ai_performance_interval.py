import unittest
from unittest.mock import Mock, patch

import pandas as pd

from ultimate_ai import UltimateAI


class PaperEvaluationIntervalTests(unittest.TestCase):

    def test_exit_cost_atr_normalizes_lifecycle_candle_records(self):
        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = Mock()
        bot.deliver_pending_notifications = Mock()
        candles = [
            {
                "time": index * 60_000,
                "open": 100.0,
                "high": 101.0,
                "low": 99.0,
                "close": 100.5,
                "volume": 10.0,
            }
            for index in range(250)
        ]
        instrument_context = {"best_bid": 100.0, "best_ask": 100.1}

        with patch(
            "ultimate_ai.TechnicalIndicators.calculate",
            return_value={"atr": 2.5},
        ) as calculate:
            bot.evaluate_market_performance(
                "BTC/USD",
                candles,
                timeframe="1h",
                instrument_context=instrument_context,
                interval_ms=60_000,
            )

        calculate.assert_called_once()
        normalized = calculate.call_args.args[0]
        self.assertIsInstance(normalized, pd.DataFrame)
        self.assertEqual(len(normalized), 250)
        self.assertEqual(
            bot.performance.evaluate_open_signals.call_args.kwargs[
                "instrument_context"
            ]["atr"],
            2.5,
        )
        bot.deliver_pending_notifications.assert_called_once()

    def test_paper_evaluation_uses_five_minute_interval(self):
        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = Mock()
        bot.deliver_pending_notifications = Mock()

        candles = [
            {"time": 1_800_000_000_000, "high": 101.0, "low": 99.0}
        ]

        bot.evaluate_market_performance("BTC/USD", candles)

        bot.performance.evaluate_open_signals.assert_called_once_with(
            market="BTC/USD",
            candles=candles,
            interval_ms=300_000,
        )
        bot.deliver_pending_notifications.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
