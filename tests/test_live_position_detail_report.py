import unittest
from datetime import datetime, timezone

RECENT_CANDLE_MS = int((datetime.now(timezone.utc).timestamp() + 3600) * 1000)

from run_cycle import monitoring_report


class LivePositionDetailReportTests(unittest.TestCase):
    class Performance:
        records = [
            {
                "id": 41,
                "market": "BTC/USD",
                "direction": "LONG",
                "timeframe": "4h",
                "status": "OPEN",
                "entry": 90000,
                "stop_loss": 88000,
                "take_profits": [92000, 94000, 96000],
                "highest_target_hit": 1,
                "evaluation_status": "TP1_TOUCHED",
                "confidence": 86.5,
                "position_size": {"risk_budget": 10.0},
                "last_evaluated_candle_time": RECENT_CANDLE_MS,
            },
            {
                "id": 42,
                "market": "XAU/USD",
                "direction": "SHORT",
                "timeframe": "1h",
                "status": "REVIEW_REQUIRED",
                "entry": 4300,
                "stop_loss": 4350,
                "take_profits": [4250, 4200, 4150],
                "ambiguous_candle_time": RECENT_CANDLE_MS,
                "last_evaluated_candle_time": RECENT_CANDLE_MS,
            },
            {
                "id": 43,
                "market": "BTC/USD",
                "status": "CLOSED",
                "result": "WIN",
            },
        ]

    class Bot:
        def __init__(self):
            self.performance = LivePositionDetailReportTests.Performance()

        @staticmethod
        def normalize_candles(raw):
            import pandas as pd
            return pd.DataFrame(raw)

    def test_open_position_includes_timeframe_all_levels_score_and_reserved_risk(self):
        report = monitoring_report(
            self.Bot(),
            {"BTC/USD": {"status": "ERROR"}, "XAU/USD": {"status": "ERROR"}},
        )
        self.assertIn("تایم‌فریم: 4H", report)
        self.assertIn("TP1: 92,000.0000", report)
        self.assertIn("TP2: 94,000.0000", report)
        self.assertIn("TP3: 96,000.0000", report)
        self.assertIn("86.5 از ۱۰۰", report)
        self.assertIn("10.00 دلار PAPER", report)
        self.assertIn("کندل بسته‌شده ۱۵دقیقه‌ای (مرجع بازار)", report)
        self.assertNotIn("معامله #43", report)
        self.assertNotIn("نتیجه: WIN", report)

    def test_review_required_position_includes_its_levels_and_timeframe(self):
        report = monitoring_report(
            self.Bot(),
            {"BTC/USD": {"status": "ERROR"}, "XAU/USD": {"status": "ERROR"}},
        )
        self.assertIn("تایم‌فریم: 1H", report)
        self.assertIn("ورود: 4,300.0000", report)
        self.assertIn("حد ضرر: 4,350.0000", report)
        self.assertIn("TP1: 4,250.0000", report)
        self.assertIn("TP2: 4,200.0000", report)
        self.assertIn("TP3: 4,150.0000", report)

    def test_instrument_mismatch_review_explains_quarantine_not_ambiguous_candle(self):
        bot = self.Bot()
        bot.performance.records[1].update({
            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
            "review_reason": "Entry contract metadata is missing.",
            "position_size": {"risk_budget": 10.0},
        })
        report = monitoring_report(
            bot,
            {"BTC/USD": {"status": "ERROR"}, "XAU/USD": {"status": "ERROR"}},
        )
        self.assertIn("مشخصات قرارداد فیوچرز", report)
        self.assertIn("ریسک PAPER آن تا بررسی دستی آزاد نمی‌شود", report)
        self.assertIn("10.00 دلار PAPER", report)
        self.assertIn("Entry contract metadata is missing.", report)
        self.assertNotIn("حد سود و حد ضرر در یک کندل لمس شده‌اند", report)

    def test_stale_quarantined_records_are_summarized_not_repeated_in_live_report(self):
        from datetime import datetime, timezone
        from run_cycle import is_stale_quarantined_record

        old = {
            "id": 7,
            "status": "REVIEW_REQUIRED",
            "last_evaluated_candle_time": "2026-12-27T16:00:00+00:00",
            "position_size": {"risk_budget": 10.0},
        }
        now = datetime(2027, 1, 2, tzinfo=timezone.utc)
        self.assertTrue(is_stale_quarantined_record(old, now=now))

        bot = self.Bot()
        bot.performance.records = [old, {
            "id": 8,
            "status": "REVIEW_REQUIRED",
            "last_evaluated_candle_time": "2026-12-27T19:00:00+00:00",
            "position_size": {"risk_budget": 10.0},
        }]
        report = monitoring_report(
            bot,
            {"BTC/USD": {"status": "ERROR"}, "XAU/USD": {"status": "ERROR"}},
        )
        self.assertNotIn("سیگنال شماره #7", report)
        self.assertNotIn("سیگنال شماره #8", report)
        self.assertIn("سوابق قرنطینه قدیمی: 2 مورد", report)
        self.assertIn("20.00 دلار", report)

    def test_recent_quarantined_record_remains_visible(self):
        from datetime import datetime, timezone
        from run_cycle import is_stale_quarantined_record

        recent = {
            "id": 9,
            "status": "REVIEW_REQUIRED",
            "last_evaluated_candle_time": "2027-01-01T23:30:00+00:00",
        }
        now = datetime(2027, 1, 2, tzinfo=timezone.utc)
        self.assertFalse(is_stale_quarantined_record(recent, now=now))

    def test_instrument_mismatch_report_includes_read_only_field_level_audit(self):
        bot = self.Bot()
        bot.performance.records[1].update({
            "evaluation_status": "INSTRUMENT_SOURCE_MISMATCH",
            "position_size": {"risk_budget": 10.0},
        })
        report = monitoring_report(
            bot,
            {"BTC/USD": {"status": "ERROR"}, "XAU/USD": {"status": "ERROR"}},
        )
        self.assertIn("جزئیات بررسی قرارداد", report)
        self.assertIn("منبع داده هنگام ثبت معامله ذخیره نشده", report)
        self.assertIn("نماد قرارداد زمان ورود قابل تأیید نیست", report)
        self.assertIn("نوع قرارداد زمان ورود USDT Perpetual نبوده", report)
        self.assertIn("ضریب قرارداد زمان ورود ثبت نشده یا نامعتبر است", report)
        self.assertIn("اطلاعات قرارداد فعلی دریافت نشده", report)


if __name__ == "__main__":
    unittest.main()
