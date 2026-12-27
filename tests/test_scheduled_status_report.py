import unittest
from datetime import datetime, timezone

from scheduled_status_report import build_live_status_report


class LiveStatusReportTests(unittest.TestCase):
    def test_report_contains_open_positions_but_no_closed_history(self):
        class Performance:
            records = [
                {"id": 1, "status": "OPEN", "market": "BTC/USD",
                 "direction": "LONG", "entry": 100, "stop_loss": 90,
                 "take_profits": [110, 120, 130], "highest_target_hit": 0,
                 "evaluation_status": "PENDING"},
                {"id": 2, "status": "CLOSED", "result": "WIN",
                 "market": "XAU/USD"},
            ]

        class Bot:
            performance = Performance()
            MARKETS = ["BTC/USD", "XAU/USD"]

            @staticmethod
            def normalize_candles(raw):
                import pandas as pd
                return pd.DataFrame(raw)

        now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        report = build_live_status_report(
            Bot(),
            {"BTC/USD": {"status": "ERROR"}, "XAU/USD": {"status": "ERROR"}},
            now=now,
        )
        self.assertIn("سیگنال شماره #1", report)
        self.assertIn("LONG", report)
        self.assertNotIn("جزئیات آخرین معاملات بسته‌شده", report)
        self.assertNotIn("معامله #2", report)
        self.assertIn("PAPER ONLY", report)

    def test_empty_open_book_reports_no_active_positions(self):
        class Performance:
            records = [{"id": 4, "status": "CLOSED", "result": "LOSS"}]

        class Bot:
            performance = Performance()
            MARKETS = []

        report = build_live_status_report(
            Bot(), {}, now=datetime(2026, 12, 27, tzinfo=timezone.utc)
        )
        self.assertIn("هیچ معامله باز", report)
        self.assertNotIn("LOSS", report)


if __name__ == "__main__":
    unittest.main()
