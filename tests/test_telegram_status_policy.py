import unittest
from unittest.mock import Mock

from telegram_bot import TelegramBot


class TelegramStatusPolicyTests(unittest.TestCase):
    def setUp(self):
        self.bot = TelegramBot.__new__(TelegramBot)
        self.bot.send_message = Mock(return_value=True)

    def test_live_status_is_delivered(self):
        self.assertTrue(
            self.bot.send_status("پایش زنده معاملات باز\nحالت: PAPER ONLY")
        )
        self.bot.send_message.assert_called_once()

    def test_historical_performance_dump_is_blocked(self):
        historical = (
            "📈 مجموع عملکرد ناخالص: -۲٫۱۷R\n"
            "🧾 جزئیات آخرین معاملات بسته‌شده"
        )
        self.assertFalse(self.bot.send_status(historical))
        self.bot.send_message.assert_not_called()

    def test_legacy_comprehensive_report_is_blocked(self):
        historical = "📋 گزارش جامع دوره‌ای دو ساعته فندق آلتیمیت AI"
        self.assertFalse(self.bot.send_status(historical))
        self.bot.send_message.assert_not_called()

    def test_monthly_report_content_is_not_blocked_by_status_policy(self):
        # The monthly workflow uses send_message directly, not send_status.
        self.assertTrue(
            self.bot.send_message("📊 خلاصه عملکرد ماهانه فندق | 2026-11")
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
