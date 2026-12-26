import unittest
from unittest.mock import Mock

from ultimate_ai import UltimateAI


class PaperEvaluationIntervalTests(unittest.TestCase):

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
