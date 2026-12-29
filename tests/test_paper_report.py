import unittest

from paper_report import PaperPerformanceReporter


class PaperPerformanceReporterTests(unittest.TestCase):

    def sample_record(self, market="BTC/USD"):
        return {
            "market": market,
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
        }

    def test_empty_report_is_paper_only_and_in_persian(self):
        report = PaperPerformanceReporter.build_report([])

        self.assertIn("PAPER ONLY", report)
        self.assertIn("گزارش عملکرد آزمایشی فندق", report)
        self.assertIn("معاملات بسته‌شده", report)
        self.assertIn("عملکرد خالص: محاسبه نشده", report)

    def test_report_contains_overall_and_market_sections(self):
        btc = self.sample_record()
        gold = self.sample_record("XAU/USD")
        gold.update({
            "direction": "SHORT",
            "result": "LOSS",
            "evaluation_status": "STOP_LOSS_TOUCHED",
            "entry": 100,
            "stop_loss": 105,
            "take_profits": [95, 90, 85],
            "highest_target_hit": 0,
            "exit_price": 105,
        })

        report = PaperPerformanceReporter.build_report([btc, gold])

        self.assertIn("عملکرد کلی", report)
        self.assertIn("بیت‌کوین", report)
        self.assertIn("قرارداد دائمی طلا (XAU-SWAP-USDT)", report)
        self.assertIn("۲٫۰۰R", report)
        self.assertIn("-۱٫۰۰R", report)
        self.assertIn("مجموع عملکرد ناخالص", report)
        self.assertIn("حداکثر افت سرمایه", report)
        self.assertIn("نرخ برد", report)

    def test_report_shows_net_metrics_only_with_explicit_costs_and_size(self):
        record = self.sample_record()
        record["position_size"] = {
            "quantity": 3000.0,
            "quantity_unit": "CONTRACTS",
            "underlying_quantity": 3.0,
            "contract_multiplier": 0.001,
            "contract_quantity_step": 0.1,
            "underlying_step_size": 0.0001,
            "min_underlying_quantity": 0.0001,
            "symbol": "BTC-SWAP-USDT",
            "estimated_stop_loss": 15.0,
            "instrument_type": "USDT_PERPETUAL",
        }
        record["funding_included"] = True
        record["funding_pnl"] = 0.0
        record["cost_model"] = {
            "fee_rate": 0.001,
            "slippage_bps": 10,
            "source": "TEST_EXPLICIT_CONFIG",
        }

        report = PaperPerformanceReporter.build_report([record])

        self.assertIn("عملکرد خالص برآوردی", report)
        self.assertIn("سود/زیان خالص برآوردی", report)
        self.assertIn("کارمزد برآوردی", report)
        self.assertIn("هزینه لغزش برآوردی", report)
        self.assertIn("USDT", report)

    def test_report_discloses_exit_model_and_estimate_limits(self):
        report = PaperPerformanceReporter.build_report([])

        self.assertIn("سه بخش مساوی", report)
        self.assertIn("مدل صریح کارمزد", report)
        self.assertIn("تضمین عملکرد آینده نیست", report)

    def test_invalid_input_returns_safe_empty_report(self):
        report = PaperPerformanceReporter.build_report(None)

        self.assertIn("PAPER ONLY", report)
        self.assertIn("عملکرد خالص: محاسبه نشده", report)


if __name__ == "__main__":
    unittest.main(verbosity=2)
