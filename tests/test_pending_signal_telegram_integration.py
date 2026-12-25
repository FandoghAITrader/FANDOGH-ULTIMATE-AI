import unittest
from unittest.mock import Mock

from telegram_bot import TelegramBot
from ultimate_ai import UltimateAI


class PendingSignalTelegramIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.performance = Mock()
        self.bot.performance.records = []
        self.bot.performance.pending_event_notifications.return_value = []
        self.bot.performance.save = Mock()

        # استفاده از اعتبارسنج و قالب‌ساز واقعی تلگرام
        self.telegram = TelegramBot.__new__(TelegramBot)
        self.telegram.send_message = Mock(return_value=True)
        self.bot.telegram = self.telegram

    def make_record(self, **overrides):
        record = {
            "id": 501,
            "market": "BTC/USD",
            "mode": "PAPER_ONLY",
            "direction": "LONG",
            "entry": 100.0,
            "stop_loss": 95.0,
            "take_profits": [105.0, 110.0, 115.0],
            "confidence": 85.0,
            "notification_status": "PENDING",
            "notification_reasons": ["Integration test"],
            "market_context": {},
        }
        record.update(overrides)
        return record

    def test_pending_paper_signal_uses_real_telegram_formatter(self):
        record = self.make_record()
        self.bot.performance.records = [record]

        self.bot.deliver_pending_notifications()

        self.telegram.send_message.assert_called_once()
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn("فقط تحلیل و شبیه‌سازی آموزشی", message)
        self.assertIn("هیچ سفارش واقعی در بازار ثبت نمی‌شود", message)
        self.assertEqual(record["notification_status"], "SENT")
        self.assertTrue(record.get("telegram_sent_at"))
        self.bot.performance.save.assert_called_once()

    def test_pending_signal_without_paper_mode_fails_closed(self):
        record = self.make_record()
        record.pop("mode")
        self.bot.performance.records = [record]

        self.bot.deliver_pending_notifications()

        self.telegram.send_message.assert_not_called()
        self.assertEqual(record["notification_status"], "PENDING")
        self.bot.performance.save.assert_not_called()

    def test_pending_signal_with_non_paper_mode_fails_closed(self):
        record = self.make_record(mode="LIVE")
        self.bot.performance.records = [record]

        self.bot.deliver_pending_notifications()

        self.telegram.send_message.assert_not_called()
        self.assertEqual(record["notification_status"], "PENDING")
        self.bot.performance.save.assert_not_called()


if __name__ == "__main__":
    unittest.main()
