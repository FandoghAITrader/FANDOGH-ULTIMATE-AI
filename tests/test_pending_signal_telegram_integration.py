import os
import tempfile
import unittest
from unittest.mock import Mock

from performance_engine import PerformanceEngine
from telegram_bot import TelegramBot
from ultimate_ai import UltimateAI


class PendingSignalTelegramIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.filename = os.path.join(
            self.temp_dir.name,
            "performance.json",
        )

        self.performance = PerformanceEngine(
            filename=self.filename
        )

        self.telegram = TelegramBot.__new__(TelegramBot)
        self.telegram.send_message = Mock(return_value=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_bot(self, performance):
        bot = UltimateAI.__new__(UltimateAI)
        bot.performance = performance
        bot.telegram = self.telegram
        return bot

    def register_pending_signal(self):
        signal_id = self.performance.register_signal({
            "market": "BTC/USD",
            "signal": "LONG",
            "strategy": "RESTART_RECOVERY_TEST",
            "quality_score": 85,
            "notification_status": "PENDING",
            "risk": {
                "direction": "LONG",
                "entry": 100.0,
                "stop_loss": 95.0,
                "take_profits": [
                    105.0,
                    110.0,
                    115.0,
                ],
            },
            "reasons": ["Restart recovery integration test"],
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
            },
        })

        record = self.performance.records[0]

        self.assertEqual(record["id"], signal_id)
        self.assertEqual(record["mode"], "PAPER_ONLY")
        self.assertEqual(
            record["notification_status"],
            "PENDING",
        )

        return signal_id

    def test_pending_signal_is_delivered_after_restart(self):
        signal_id = self.register_pending_signal()

        # Simulate application restart.
        restored = PerformanceEngine(
            filename=self.filename
        )

        self.assertIsNone(restored.load_error)
        self.assertEqual(len(restored.records), 1)

        restored_record = restored.records[0]

        self.assertEqual(restored_record["id"], signal_id)
        self.assertEqual(
            restored_record["notification_status"],
            "PENDING",
        )
        self.assertEqual(
            restored_record["mode"],
            "PAPER_ONLY",
        )

        # Deliver using the real Telegram formatter.
        bot = self.make_bot(restored)
        bot.deliver_pending_notifications()

        self.telegram.send_message.assert_called_once()

        message = self.telegram.send_message.call_args.args[0]

        self.assertIn("BTC-SWAP-USDT | 15M | LONG", message)
        self.assertEqual(len(message.splitlines()), 17)

        # Verify SENT status was persisted.
        after_delivery = PerformanceEngine(
            filename=self.filename
        )

        saved = after_delivery.records[0]

        self.assertEqual(
            saved["notification_status"],
            "SENT",
        )
        self.assertTrue(saved.get("telegram_sent_at"))

        # A second restart must not send the same signal again.
        final_engine = PerformanceEngine(
            filename=self.filename
        )

        final_bot = self.make_bot(final_engine)
        final_bot.deliver_pending_notifications()

        self.telegram.send_message.assert_called_once()

        self.assertEqual(
            final_engine.records[0]["notification_status"],
            "SENT",
        )

    def test_missing_paper_mode_fails_closed(self):
        self.register_pending_signal()

        restored = PerformanceEngine(
            filename=self.filename
        )

        restored.records[0].pop("mode")
        restored.save()

        bot = self.make_bot(restored)
        bot.deliver_pending_notifications()

        self.telegram.send_message.assert_not_called()

        self.assertEqual(
            restored.records[0]["notification_status"],
            "PENDING",
        )

    def test_non_paper_mode_fails_closed(self):
        self.register_pending_signal()

        restored = PerformanceEngine(
            filename=self.filename
        )

        restored.records[0]["mode"] = "LIVE"
        restored.save()

        bot = self.make_bot(restored)
        bot.deliver_pending_notifications()

        self.telegram.send_message.assert_not_called()

        self.assertEqual(
            restored.records[0]["notification_status"],
            "PENDING",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
