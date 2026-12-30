
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import run_cycle


class RunCycleOpportunityReportTests(unittest.TestCase):

    @staticmethod
    def candles():
        return pd.DataFrame({
            "time": pd.date_range(
                "2026-01-01",
                periods=250,
                freq="15min",
                tz="UTC",
            ),
            "open": [100.0] * 250,
            "high": [102.0] * 250,
            "low": [99.0] * 250,
            "close": [101.0] * 250,
            "volume": [10.0] * 250,
        })

    @staticmethod
    def opportunity_result(market, bias):
        return {
            "market": market,
            "bias": bias,
            "status": "تحلیل آزمایشی",
            "long_score": 72.0,
            "short_score": 28.0,
            "trend_strength": "قوی",
            "price": 101.0,
            "rsi": 60.0,
            "adx": 30.0,
            "atr": 2.0,
            "reasons": ["داده آزمایشی تست"],
            "disclaimer": "PAPER ONLY",
        }

    def test_opportunity_summary_formats_long_and_short_scores(self):
        result = self.opportunity_result(
            "BTC/USD",
            "BULLISH",
        )

        with patch.object(
            run_cycle,
            "OpportunityEngine",
        ) as engine_class:
            engine_class.return_value.evaluate.return_value = result

            summary = run_cycle.opportunity_summary(
                "BTC/USD",
                self.candles(),
            )

        self.assertIn("تمایل صعودی", summary)
        self.assertIn("72.00/100", summary)
        self.assertIn("28.00/100", summary)
        self.assertIn("داده آزمایشی تست", summary)

        engine_class.return_value.evaluate.assert_called_once()

    def test_opportunity_summary_handles_analysis_failure(self):
        with patch.object(
            run_cycle,
            "OpportunityEngine",
        ) as engine_class:
            engine_class.return_value.evaluate.side_effect = ValueError(
                "Invalid test data"
            )

            summary = run_cycle.opportunity_summary(
                "BTC/USD",
                self.candles(),
            )

        self.assertIn("تحلیل فرصت انجام نشد", summary)
        self.assertIn("ValueError", summary)

    def test_market_summary_includes_opportunity_analysis(self):
        candles = self.candles()

        bot = Mock()
        bot.normalize_candles.return_value = candles

        indicators = {
            "price": 101.0,
            "ema20": 100.5,
            "ema50": 99.5,
            "rsi": 60.0,
            "adx": 30.0,
        }

        item = {
            "status": "OK",
            "candles": candles,
            "age_minutes": 1.0,
            "data_source": "TOOBIT_PERPETUAL",
            "source_symbol": "BTC-SWAP-USDT",
            "trading_rules": {
                "symbol": "BTC-SWAP-USDT",
                "instrument_type": "USDT_PERPETUAL",
                "contract_multiplier": 1.0,
            },
        }

        with patch.object(
            run_cycle.TechnicalIndicators,
            "calculate",
            return_value=indicators,
        ), patch.object(
            run_cycle,
            "opportunity_summary",
            return_value="\n🧠 ارزیابی فرصت بازار\nامتیاز صعودی: 72.00/100",
        ) as opportunity:
            summary = run_cycle.market_summary(
                "BTC/USD",
                item,
                bot,
            )

        self.assertIn("📊 BTC/USD", summary)
        self.assertIn("🧠 ارزیابی فرصت بازار", summary)
        self.assertIn("72.00/100", summary)

        opportunity.assert_called_once_with(
            "BTC/USD",
            candles,
        )

    def test_market_summary_rejects_unverified_instrument_before_analysis(self):
        bot = Mock()
        item = {
            "status": "OK",
            "data_source": "TOOBIT_SPOT",
            "source_symbol": "BTCUSDT",
            "candles": self.candles(),
        }
        summary = run_cycle.market_summary("BTC/USD", item, bot)
        self.assertIn("قرارداد دائمی مجاز Toobit تأیید نشد", summary)
        bot.normalize_candles.assert_not_called()

    def test_market_summary_reports_unavailable_market(self):
        bot = Mock()

        summary = run_cycle.market_summary(
            "XAU/USD",
            {
                "status": "ERROR",
                "error": "Test data unavailable",
            },
            bot,
        )

        self.assertIn("XAU/USD", summary)
        self.assertIn("Test data unavailable", summary)

    def test_opportunity_analysis_does_not_create_trade_signal(self):
        result = self.opportunity_result(
            "XAU/USD",
            "BEARISH",
        )

        with patch.object(
            run_cycle,
            "OpportunityEngine",
        ) as engine_class:
            engine_class.return_value.evaluate.return_value = result

            summary = run_cycle.opportunity_summary(
                "XAU/USD",
                self.candles(),
            )

        self.assertIn("تمایل نزولی", summary)
        self.assertNotIn("ورود:", summary)
        self.assertNotIn("حد ضرر:", summary)
        self.assertNotIn("TP1", summary)
        self.assertNotIn("ارسال سفارش", summary)


if __name__ == "__main__":
    unittest.main(verbosity=2)
