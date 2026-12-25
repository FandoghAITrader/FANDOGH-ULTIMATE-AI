import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import run_cycle


class RunCycleDispatchTests(unittest.TestCase):

    def setUp(self):
        self.bot = SimpleNamespace(
            MARKETS=("BTC/USD", "XAU/USD"),
            performance=Mock(),
            telegram=Mock(),
        )

        self.bot.telegram.send_status.return_value = True

        self.bot.normalize_candles = Mock(
            side_effect=lambda candles: candles
        )

        self.bot.evaluate_market_performance = Mock()

        self.bot.analyze_market = Mock()

        self.bot.register_and_send = Mock()

        self.bot.deliver_pending_notifications = Mock()

        self.market_results = {
            "BTC/USD": {
                "status": "OK",
                "candles": [{"close": 100}],
            },
            "XAU/USD": {
                "status": "OK",
                "candles": [{"close": 200}],
            },
        }

        self.bot_factory = patch(
            "run_cycle.UltimateAI",
            return_value=self.bot,
        )

        self.market_data = patch(
            "run_cycle.fetch_market_data",
            return_value=self.market_results,
        )

        self.report_state = patch(
            "run_cycle.load_report_state",
            return_value={},
        )

        self.report_schedule = patch(
            "run_cycle.report_due",
            return_value=("TEST_BUCKET", False),
        )

        self.bot_factory.start()
        self.market_data.start()
        self.report_state.start()
        self.report_schedule.start()

        self.addCleanup(patch.stopall)

    def test_selects_only_highest_quality_candidate(self):
        btc_candidate = {
            "market": "BTC/USD",
            "signal": "LONG",
            "quality_score": 75,
        }

        gold_candidate = {
            "market": "XAU/USD",
            "signal": "SHORT",
            "quality_score": 90,
        }

        self.bot.analyze_market.side_effect = [
            btc_candidate,
            gold_candidate,
        ]

        run_cycle.run_cycle()

        self.assertEqual(
            self.bot.analyze_market.call_count,
            2,
        )

        self.assertEqual(
            self.bot.evaluate_market_performance.call_count,
            2,
        )

        self.bot.register_and_send.assert_called_once_with(
            gold_candidate
        )

        self.bot.telegram.send_status.assert_not_called()

        self.bot.deliver_pending_notifications.assert_called_once()

        self.bot.performance.save.assert_called_once()

        self.bot.telegram.close.assert_called_once()

    def test_no_candidate_sends_status_without_registering_signal(self):
        self.bot.analyze_market.return_value = None

        run_cycle.run_cycle()

        self.bot.analyze_market.assert_any_call(
            "BTC/USD",
            {
                **self.market_results["BTC/USD"],
                "candles": self.market_results["BTC/USD"]["candles"],
            },
        )

        self.bot.analyze_market.assert_any_call(
            "XAU/USD",
            {
                **self.market_results["XAU/USD"],
                "candles": self.market_results["XAU/USD"]["candles"],
            },
        )

        self.bot.register_and_send.assert_not_called()

        self.bot.telegram.send_status.assert_called_once()

        message = self.bot.telegram.send_status.call_args[0][0]

        self.assertIn(
            "هیچ سیگنال واجد شرایطی تأیید نشد",
            message,
        )

        self.bot.performance.save.assert_called_once()

        self.bot.telegram.close.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
