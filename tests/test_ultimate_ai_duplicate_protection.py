import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from ultimate_ai import UltimateAI


class UltimateAIDuplicateProtectionTests(unittest.TestCase):

    def setUp(self):
        self.bot = UltimateAI.__new__(UltimateAI)
        self.bot.performance = Mock()
        self.bot.performance.records_snapshot.return_value = []
        self.bot.SIGNAL_COOLDOWN_MINUTES = 60

    def test_active_open_signal_blocks_same_market(self):
        self.bot.performance.records_snapshot.return_value = [
            {"market": "BTC/USD", "status": "OPEN"},
        ]
        self.assertTrue(self.bot.existing_active_signal("BTC/USD"))

    def test_review_required_signal_blocks_same_market(self):
        self.bot.performance.records_snapshot.return_value = [
            {"market": "BTC/USD", "status": "REVIEW_REQUIRED"},
        ]
        self.assertTrue(self.bot.existing_active_signal("BTC/USD"))

    def test_closed_signal_does_not_count_as_active(self):
        self.bot.performance.records_snapshot.return_value = [
            {"market": "BTC/USD", "status": "CLOSED"},
        ]
        self.assertFalse(self.bot.existing_active_signal("BTC/USD"))

    def test_active_signal_for_other_market_does_not_block(self):
        self.bot.performance.records_snapshot.return_value = [
            {"market": "XAU/USD", "status": "OPEN"},
        ]
        self.assertFalse(self.bot.existing_active_signal("BTC/USD"))

    def test_same_candle_is_blocked_across_timestamp_formats(self):
        self.bot.performance.records_snapshot.return_value = [
            {
                "market": "BTC/USD",
                "status": "CLOSED",
                "signal_candle_time": "2026-01-01T00:00:00+00:00",
            },
        ]
        self.assertTrue(
            self.bot.is_in_cooldown("BTC/USD", 1_767_225_600_000)
        )

    def test_recent_signal_blocks_different_candle(self):
        created = datetime.now(timezone.utc).isoformat()
        self.bot.performance.records_snapshot.return_value = [
            {
                "market": "BTC/USD",
                "status": "CLOSED",
                "created_at": created,
                "signal_candle_time": 1_700_000_000_000,
            },
        ]
        self.assertTrue(
            self.bot.is_in_cooldown("BTC/USD", 1_800_000_000_000)
        )

    def test_expired_signal_does_not_block_different_candle(self):
        created = (
            datetime.now(timezone.utc) - timedelta(minutes=61)
        ).isoformat()
        self.bot.performance.records_snapshot.return_value = [
            {
                "market": "BTC/USD",
                "status": "CLOSED",
                "created_at": created,
                "signal_candle_time": 1_700_000_000_000,
            },
        ]
        self.assertFalse(
            self.bot.is_in_cooldown("BTC/USD", 1_800_000_000_000)
        )

    def test_other_market_cooldown_does_not_block(self):
        created = datetime.now(timezone.utc).isoformat()
        self.bot.performance.records_snapshot.return_value = [
            {
                "market": "XAU/USD",
                "status": "CLOSED",
                "created_at": created,
                "signal_candle_time": 1_700_000_000_000,
            },
        ]
        self.assertFalse(
            self.bot.is_in_cooldown("BTC/USD", 1_800_000_000_000)
        )

    def test_one_hour_signal_does_not_block_four_hour_signal_cooldown(self):
        created = datetime.now(timezone.utc).isoformat()
        self.bot.performance.records_snapshot.return_value = [{
            "market": "BTC/USD",
            "timeframe": "1h",
            "status": "CLOSED",
            "created_at": created,
            "signal_candle_time": 1_700_000_000_000,
        }]
        self.assertFalse(
            self.bot.is_in_cooldown(
                "BTC/USD", 1_800_000_000_000, timeframe="4h"
            )
        )

    def test_cooldown_reason_identifies_same_candle(self):
        self.bot.performance.records_snapshot.return_value = [{
            "id": 17,
            "market": "BTC/USD",
            "timeframe": "1h",
            "status": "CLOSED",
            "signal_candle_time": "2026-01-01T00:00:00+00:00",
        }]
        reason = self.bot.cooldown_block_reason(
            "BTC/USD", 1_767_225_600_000, timeframe="1h"
        )
        self.assertIn("SAME_CANDLE", reason)
        self.assertIn("record_id=17", reason)

    def test_cooldown_reason_identifies_recent_signal_age(self):
        created = datetime.now(timezone.utc).isoformat()
        self.bot.performance.records_snapshot.return_value = [{
            "id": 23,
            "market": "BTC/USD",
            "timeframe": "1h",
            "status": "CLOSED",
            "created_at": created,
            "signal_candle_time": 1_700_000_000_000,
        }]
        reason = self.bot.cooldown_block_reason(
            "BTC/USD", 1_800_000_000_000, timeframe="1h"
        )
        self.assertIn("RECENT_SIGNAL_COOLDOWN", reason)
        self.assertIn("record_id=23", reason)
        self.assertIn("age_seconds=", reason)

    def test_same_timeframe_signal_is_still_blocked(self):
        created = datetime.now(timezone.utc).isoformat()
        self.bot.performance.records_snapshot.return_value = [{
            "market": "BTC/USD",
            "timeframe": "4h",
            "status": "CLOSED",
            "created_at": created,
            "signal_candle_time": 1_700_000_000_000,
        }]
        self.assertTrue(
            self.bot.is_in_cooldown(
                "BTC/USD", 1_800_000_000_000, timeframe="4h"
            )
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
