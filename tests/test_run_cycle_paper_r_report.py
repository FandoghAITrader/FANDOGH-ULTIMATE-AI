import unittest
from types import SimpleNamespace

import run_cycle


class RunCyclePaperRReportTests(unittest.TestCase):

    def make_bot(self, records):
        return SimpleNamespace(
            MARKETS=("BTC/USD", "XAU/USD"),
            performance=SimpleNamespace(
                records=records,
                statistics=lambda: {
                    "open_signals": 0,
                    "closed_signals": len([
                        item for item in records
                        if item.get("status") == "CLOSED"
                    ]),
                    "wins": 1,
                    "losses": 1,
                    "review_required": 0,
                },
            ),
            normalize_candles=lambda value: value,
        )

    def test_periodic_report_includes_paper_r_report(self):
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

        bot = self.make_bot(records)

        report = run_cycle.build_report(
            bot,
            {
                "BTC/USD": {"status": "ERROR"},
                "XAU/USD": {"status": "ERROR"},
            },
        )

        self.assertIn("PAPER ONLY", report)
        self.assertIn("گزارش عملکرد آزمایشی فندق", report)
        self.assertIn("عملکرد کلی", report)
        self.assertIn("بیت‌کوین", report)
        self.assertIn("طلای جهانی", report)
        self.assertIn("۲٫۰۰R", report)
        self.assertIn("-۱٫۰۰R", report)

    def test_periodic_report_discloses_r_calculation_assumptions(self):
        bot = self.make_bot([])

        report = run_cycle.build_report(
            bot,
            {
                "BTC/USD": {"status": "ERROR"},
                "XAU/USD": {"status": "ERROR"},
            },
        )

        self.assertIn("سه بخش مساوی", report)
        self.assertIn("کارمزد و لغزش قیمت", report)
        self.assertIn("تضمین عملکرد آینده نیست", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
