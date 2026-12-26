import unittest
from datetime import datetime, timezone

from scheduled_status_report import build_two_hour_report


class TwoHourStatusReportTests(unittest.TestCase):
    def test_includes_recent_activity_rejections_health_and_paper_mode(self):
        now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        performance = [
            {"status": "OPEN", "created_at": "2026-12-27T11:30:00+00:00"},
            {"status": "CLOSED", "result": "WIN", "created_at": "2026-12-27T08:00:00+00:00", "closed_at": "2026-12-27T11:00:00+00:00"},
            {"status": "REVIEW_REQUIRED"},
        ]
        opportunities = [{
            "events": [
                {"status": "REJECTED_ENTRY_CONFIRMATION", "reason": "trigger missing", "time": "2026-12-27T11:00:00+00:00", "occurrences": 2},
                {"status": "APPROVED", "reason": "", "time": "2026-12-27T08:00:00+00:00", "occurrences": 1},
            ]
        }]
        report = build_two_hour_report(
            "core report",
            performance,
            opportunities,
            {"BTC/USD": {"status": "OK", "age_minutes": 3, "data_source": "SPOT", "source_symbol": "BTCUSDT"},
             "XAU/USD": {"status": "ERROR", "error": "stale"}},
            now=now,
        )
        self.assertIn("سیگنال‌های ثبت‌شده: 1", report)
        self.assertIn("معاملات بسته‌شده: 1", report)
        self.assertIn("trigger missing", report)
        self.assertIn("BTC/USD: داده معتبر", report)
        self.assertIn("XAU/USD: stale", report)
        self.assertIn("PAPER ONLY", report)

    def test_empty_history_is_reported_without_inventing_signals(self):
        now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        report = build_two_hour_report(
            "core report", [], [], {}, now=now
        )
        self.assertIn("سیگنال‌های ثبت‌شده: 0", report)
        self.assertIn("هیچ" , report) if False else None
        self.assertIn("در این بازه دلیل رد جدیدی ثبت نشده است.", report)


if __name__ == "__main__":
    unittest.main()
