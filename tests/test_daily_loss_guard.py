import unittest
from datetime import datetime, timezone

from daily_loss_guard import DailyPaperLossGuard


NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)


def record(pnl_r, closed_at=None):
    # Entry 100, stop 95 => 5 price units risk; quantity 2 => $10 risk.
    if pnl_r >= 0:
        result, evaluation, highest, exit_price = "WIN", "TP3_TOUCHED", 3, 115
    else:
        result, evaluation, highest, exit_price = "LOSS", "STOP_LOSS_TOUCHED", 0, 95
    return {
        "mode": "PAPER_ONLY",
        "status": "CLOSED",
        "direction": "LONG",
        "result": result,
        "evaluation_status": evaluation,
        "entry": 100,
        "stop_loss": 95,
        "take_profits": [105, 110, 115],
        "highest_target_hit": highest,
        "exit_price": exit_price,
        "closed_at": closed_at or NOW.isoformat(),
        "position_size": {
            "underlying_quantity": 2,
            "estimated_stop_loss": 10,
        },
    }


class DailyPaperLossGuardTests(unittest.TestCase):
    def test_blocks_when_daily_realized_loss_reaches_limit(self):
        result = DailyPaperLossGuard.evaluate(
            [record(-1), record(-1)],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "DAILY_REALIZED_LOSS_LIMIT_REACHED")
        self.assertEqual(result["daily_pnl"], -20)
        self.assertEqual(result["limit_amount"], 20)

    def test_does_not_block_below_limit(self):
        result = DailyPaperLossGuard.evaluate(
            [record(-1)],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertFalse(result["blocked"])
        self.assertEqual(result["daily_pnl"], -10)

    def test_same_day_wins_offset_losses(self):
        result = DailyPaperLossGuard.evaluate(
            [record(-1), record(1)],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertFalse(result["blocked"])
        self.assertEqual(result["daily_pnl"], 10)

    def test_ignores_previous_day_trades(self):
        previous = datetime(2026, 12, 26, 23, 59, tzinfo=timezone.utc).isoformat()
        result = DailyPaperLossGuard.evaluate(
            [record(-3, previous)],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertFalse(result["blocked"])
        self.assertEqual(result["daily_pnl"], 0)

    def test_unmeasured_same_day_trade_fails_closed(self):
        bad = record(-1)
        bad.pop("position_size")
        result = DailyPaperLossGuard.evaluate(
            [bad],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "UNMEASURED_SAME_DAY_CLOSED_TRADE")
        self.assertEqual(result["unmeasured_trades"], 1)

    def test_missing_close_timestamp_fails_closed(self):
        bad = record(-1)
        bad.pop("closed_at")
        result = DailyPaperLossGuard.evaluate(
            [bad],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "UNMEASURED_SAME_DAY_CLOSED_TRADE")
        self.assertEqual(result["unmeasured_trades"], 1)

    def test_malformed_close_timestamp_fails_closed(self):
        bad = record(-1, "not-a-timestamp")
        result = DailyPaperLossGuard.evaluate(
            [bad],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertTrue(result["blocked"])
        self.assertEqual(result["reason"], "UNMEASURED_SAME_DAY_CLOSED_TRADE")
        self.assertEqual(result["unmeasured_trades"], 1)

    def test_ignores_non_paper_and_open_records(self):
        live = record(-5)
        live["mode"] = "LIVE"
        opened = record(-5)
        opened["status"] = "OPEN"
        result = DailyPaperLossGuard.evaluate(
            [live, opened],
            account_balance=1000,
            limit_percent=2,
            now=NOW,
        )
        self.assertFalse(result["blocked"])
        self.assertEqual(result["daily_pnl"], 0)

    def test_invalid_configuration_is_rejected(self):
        for balance, percent in ((0, 2), (1000, 0), (1000, 11)):
            with self.subTest(balance=balance, percent=percent):
                with self.assertRaises(ValueError):
                    DailyPaperLossGuard.evaluate(
                        [], balance, percent, now=NOW
                    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
