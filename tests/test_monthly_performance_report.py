import unittest
from datetime import datetime, timezone

from monthly_performance_report import build_monthly_report, monthly_records, previous_month_window


class MonthlyPerformanceReportTests(unittest.TestCase):
    def test_previous_month_window_uses_utc_calendar_month(self):
        now = datetime(2027, 1, 1, 0, 20, tzinfo=timezone.utc)
        start, end = previous_month_window(now)
        self.assertEqual(start.isoformat(), "2026-12-01T00:00:00+00:00")
        self.assertEqual(end.isoformat(), "2027-01-01T00:00:00+00:00")

    def test_only_closed_trades_inside_previous_month_are_included(self):
        now = datetime(2027, 1, 1, 0, 20, tzinfo=timezone.utc)
        records = [
            {"id": 1, "status": "CLOSED", "result": "WIN", "closed_at": "2026-12-10T12:00:00Z"},
            {"id": 2, "status": "CLOSED", "result": "LOSS", "closed_at": "2026-11-30T23:59:00Z"},
            {"id": 3, "status": "OPEN", "result": None, "created_at": "2026-12-15T12:00:00Z"},
            {"id": 4, "status": "CLOSED", "result": "MIXED", "closed_at": "2027-01-01T00:00:00Z"},
        ]
        report = build_monthly_report(records, now=now)
        self.assertIn("معاملات بسته‌شده: 1", report)
        self.assertIn("برد: 1 | 🔻 باخت: 0", report)
        self.assertNotIn("معامله باز", report)

    def test_empty_month_is_reported_as_zero_without_fake_pnl(self):
        report = build_monthly_report([], now=datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.assertIn("معاملات بسته‌شده: 0", report)
        self.assertIn("قابل محاسبه نیست", report)
        self.assertIn("محاسبه نشده", report)


if __name__ == "__main__":
    unittest.main()
