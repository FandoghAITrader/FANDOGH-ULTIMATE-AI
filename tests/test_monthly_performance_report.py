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

    def test_net_result_is_withheld_if_any_closed_trade_is_unmeasurable(self):
        now = datetime(2027, 1, 1, 0, 20, tzinfo=timezone.utc)
        complete = {
            "id": 1,
            "status": "CLOSED",
            "mode": "PAPER_ONLY",
            "result": "WIN",
            "evaluation_status": "TP3_TOUCHED",
            "direction": "LONG",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "highest_target_hit": 3,
            "closed_at": "2026-12-10T12:00:00Z",
            "position_size": {
                "underlying_quantity": 3.0,
                "estimated_stop_loss": 15.0,
            },
            "cost_model": {
                "fee_rate": 0.001,
                "slippage_bps": 5,
                "source": "TEST_EXPLICIT_CONFIG",
            },
        }
        incomplete = {
            "id": 2,
            "status": "CLOSED",
            "result": "WIN",
            "closed_at": "2026-12-11T12:00:00Z",
        }
        report = build_monthly_report([complete, incomplete], now=now)
        self.assertIn("معاملات بسته‌شده: 2", report)
        self.assertIn("محاسبه نشده؛ مدل هزینه/حجم کامل نیست", report)

    def test_net_result_is_reported_when_every_closed_trade_is_complete(self):
        now = datetime(2027, 1, 1, 0, 20, tzinfo=timezone.utc)
        record = {
            "id": 1,
            "status": "CLOSED",
            "mode": "PAPER_ONLY",
            "result": "WIN",
            "evaluation_status": "TP3_TOUCHED",
            "direction": "LONG",
            "entry": 100,
            "stop_loss": 95,
            "take_profits": [105, 110, 115],
            "highest_target_hit": 3,
            "closed_at": "2026-12-10T12:00:00Z",
            "position_size": {
                "underlying_quantity": 3.0,
                "estimated_stop_loss": 15.0,
            },
            "cost_model": {
                "fee_rate": 0.001,
                "slippage_bps": 5,
                "source": "TEST_EXPLICIT_CONFIG",
            },
        }
        report = build_monthly_report([record], now=now)
        self.assertNotIn("محاسبه نشده؛ مدل هزینه/حجم کامل نیست", report)
        self.assertIn("عملکرد خالص:", report)

    def test_empty_month_is_reported_as_zero_without_fake_pnl(self):
        report = build_monthly_report([], now=datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.assertIn("معاملات بسته‌شده: 0", report)
        self.assertIn("قابل محاسبه نیست", report)
        self.assertIn("محاسبه نشده", report)


    def test_monthly_report_includes_strategy_and_market_edge_slices(self):
        now = datetime(2027, 1, 1, 0, 20, tzinfo=timezone.utc)
        records = []
        for index in range(12):
            records.append({
                "id": index + 1, "mode": "PAPER_ONLY", "status": "CLOSED",
                "market": "BTC/USD", "timeframe": "1h",
                "strategy": "TREND_FOLLOWING", "direction": "LONG",
                "entry": 100, "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "highest_target_hit": 3, "result": "WIN",
                "evaluation_status": "TP3_TOUCHED", "confidence": 82,
                "closed_at": f"2026-12-{index + 1:02d}T12:00:00Z",
                "market_context": {"market_trend": "BULLISH"},
            })
        report = build_monthly_report(records, now=now)
        self.assertIn("تحلیل کیفیت سیگنال‌ها", report)
        self.assertIn("TREND_FOLLOWING", report)
        self.assertIn("BTC/USD", report)
        self.assertIn("صرفاً اکتشافی", report)
        self.assertIn("نمونه کمتر از ۳۰ معامله مبنای تغییر خودکار نیست", report)


if __name__ == "__main__":
    unittest.main()
