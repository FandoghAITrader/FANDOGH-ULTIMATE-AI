
import unittest
from unittest.mock import Mock, patch

from ultimate_ai import UltimateAI


class UltimateAIShutdownSafetyTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)

        self.bot.telegram = Mock()
        self.bot.performance = Mock()

        self.bot.deliver_pending_notifications = Mock()

    @patch("ultimate_ai.fetch_market_data")
    def test_telegram_closes_even_when_performance_save_fails(
        self,
        fetch_data,
    ):
        fetch_data.return_value = {}

        self.bot.performance.save.side_effect = OSError(
            "Simulated storage failure"
        )

        self.bot.run()

        fetch_data.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    @patch("ultimate_ai.fetch_market_data")
    def test_close_failure_does_not_crash_run(
        self,
        fetch_data,
    ):
        fetch_data.return_value = {}

        self.bot.telegram.close.side_effect = RuntimeError(
            "Simulated Telegram close failure"
        )

        self.bot.run()

        fetch_data.assert_called_once()
        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()

    @patch("ultimate_ai.fetch_market_data")
    def test_save_and_close_failures_are_independently_handled(
        self,
        fetch_data,
    ):
        fetch_data.return_value = {}

        self.bot.performance.save.side_effect = OSError(
            "Simulated storage failure"
        )

        self.bot.telegram.close.side_effect = RuntimeError(
            "Simulated Telegram close failure"
        )

        self.bot.run()

        self.bot.performance.save.assert_called_once()
        self.bot.telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
