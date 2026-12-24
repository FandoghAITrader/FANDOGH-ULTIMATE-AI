import unittest

from paper_report import PaperPerformanceReporter


class PaperPerformanceReporterTests(unittest.TestCase):

    def test_empty_report_is_paper_only_and_in_persian(self):
        report = PaperPerformanceReporter.build_report([])

        self.assertIn("PAPER ONLY", report)
        self.assertIn("گزارش عملکرد آزمایشی فندق", report)
        self.assertIn("معاملات بسته‌شده", report)

    def test_report_contains_overall_and_market_sections(self):
        records = [
            {
                "market": "BTC/USD",
                "direction": "LONG",
                "mode": "PAPER_ONLY",
                "status": "CLOSED",
                "result": "WIN",
                "evaluation_status": "TP3_TOUCHED",
                "entry": 100,
                "stop_loss": 95,
                "take_profits": [105, 110, 115],
                "highest_target_hit": 3,
                "exit_price": 115,
            },
            {
                "market": "XAU/USD",
                "direction": "SHORT",
                "mode": "PAPER_ONLY",
                "status": "CLOSED",
                "result": "LOSS",
                "evaluation_status": "STOP_LOSS_TOUCHED",
                "entry": 100,
                "stop_loss": 105,
                "take_profits": [95, 90, 85],
                "highest_target_hit": 0,
                "exit_price": 105,
            },
        ]

        report = PaperPerformanceReporter.build_report(records)

        self.assertIn("عملکرد کلی", report)
        self.assertIn("بیت‌کوین", report)
        self.assertIn("طلای جهانی", report)
        self.assertIn("۲٫۰۰R", report)
        self.assertIn("-۱٫۰۰R", report)

    def test_report_discloses_exit_model_and_excluded_costs(self):
        report = PaperPerformanceReporter.build_report([])

        self.assertIn("سه بخش مساوی", report)
        self.assertIn("کارمزد و لغزش قیمت", report)
        self.assertIn("تضمین عملکرد آینده نیست", report)

    def test_invalid_input_returns_safe_empty_report(self):
        report = PaperPerformanceReporter.build_report(None)

        self.assertIn("PAPER ONLY", report)
        self.assertIn("نامشخص", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
