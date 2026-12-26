import unittest
from unittest.mock import Mock

from telegram_bot import TelegramBot


class TelegramSignalValidationTests(unittest.TestCase):

    def setUp(self):
        self.telegram = TelegramBot.__new__(TelegramBot)
        self.telegram.send_message = Mock(return_value=True)

    @staticmethod
    def make_signal(direction="LONG"):
        risk = {
            "mode": "PAPER_ONLY",
            "educational_only": True,
            "direction": direction,
            "entry": 100.0,
            "stop_loss": 98.0 if direction == "LONG" else 102.0,
            "take_profits": (
                [102.0, 104.0, 106.0]
                if direction == "LONG"
                else [98.0, 96.0, 94.0]
            ),
        }
        return {
            "market": "BTC/USD",
            "signal": direction,
            "risk": risk,
            "quality_score": 80.0,
            "reasons": ["آزمون شبیه‌سازی"],
            "market_context": {"data_source": "TEST_FEED"},
        }

    def test_valid_paper_long_signal_is_sent(self):
        result = self.telegram.send_signal(self.make_signal("LONG"))
        self.assertTrue(result)
        self.telegram.send_message.assert_called_once()

    def test_valid_paper_short_signal_is_sent(self):
        result = self.telegram.send_signal(self.make_signal("SHORT"))
        self.assertTrue(result)
        self.telegram.send_message.assert_called_once()

    def test_message_includes_timeframe_and_strategy_evidence(self):
        signal = self.make_signal("LONG")
        signal["market_context"].update({
            "timeframe": "1h",
            "entry_timeframe": "15m",
            "four_hour_trend": "BULLISH",
            "one_hour_trend": "BEARISH",
            "entry_timeframe_trend": "BULLISH",
            "price_position": "ABOVE_EMA20",
            "long_votes": 2,
            "short_votes": 1,
            "data_age_minutes": 3.5,
        })

        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]

        self.assertIn("شواهد چندتایم‌فریمی", message)
        self.assertIn("تایم‌فریم سیگنال: ۱ ساعته", message)
        self.assertIn("۴ ساعته: صعودی", message)
        self.assertIn("۱ ساعته: نزولی", message)
        self.assertIn("۱۵ دقیقه‌ای: صعودی", message)
        self.assertIn("لانگ 2 | شورت 1", message)
        self.assertIn("سن داده اصلی", message)

    def test_missing_optional_context_does_not_block_signal(self):
        signal = self.make_signal("SHORT")
        signal["market_context"] = {"data_source": "TEST_FEED"}

        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn("فروش (شورت)", message)
        self.assertNotIn("شواهد چندتایم‌فریمی", message)

    def test_live_mode_is_rejected(self):
        signal = self.make_signal()
        signal["risk"]["mode"] = "LIVE"

        self.assertFalse(self.telegram.send_signal(signal))
        self.telegram.send_message.assert_not_called()

    def test_missing_mode_is_rejected(self):
        signal = self.make_signal()
        signal["risk"].pop("mode")

        self.assertFalse(self.telegram.send_signal(signal))
        self.telegram.send_message.assert_not_called()

    def test_educational_only_must_be_true(self):
        for value in (False, None, 1, "true"):
            with self.subTest(value=value):
                self.telegram.send_message.reset_mock()
                signal = self.make_signal()
                signal["risk"]["educational_only"] = value

                self.assertFalse(self.telegram.send_signal(signal))
                self.telegram.send_message.assert_not_called()

    def test_long_targets_must_be_strictly_ascending(self):
        invalid_targets = (
            [102.0, 102.0, 106.0],
            [104.0, 102.0, 106.0],
            [102.0, 106.0, 104.0],
        )

        for targets in invalid_targets:
            with self.subTest(targets=targets):
                self.telegram.send_message.reset_mock()
                signal = self.make_signal("LONG")
                signal["risk"]["take_profits"] = targets

                self.assertFalse(self.telegram.send_signal(signal))
                self.telegram.send_message.assert_not_called()

    def test_short_targets_must_be_strictly_descending(self):
        invalid_targets = (
            [98.0, 98.0, 94.0],
            [96.0, 98.0, 94.0],
            [98.0, 94.0, 96.0],
        )

        for targets in invalid_targets:
            with self.subTest(targets=targets):
                self.telegram.send_message.reset_mock()
                signal = self.make_signal("SHORT")
                signal["risk"]["take_profits"] = targets

                self.assertFalse(self.telegram.send_signal(signal))
                self.telegram.send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
