import unittest
from unittest.mock import Mock

from telegram_bot import TelegramBot


class TelegramSignalValidationTests(unittest.TestCase):

    def setUp(self):
        self.telegram = TelegramBot.__new__(TelegramBot)
        self.telegram.send_message = Mock(return_value=True)

    @staticmethod
    def make_signal(direction="LONG"):
        risk = {
            "mode": "PAPER_ONLY",
            "educational_only": True,
            "direction": direction,
            "entry": 100.0,
            "stop_loss": 98.0 if direction == "LONG" else 102.0,
            "take_profits": (
                [102.0, 104.0, 106.0]
                if direction == "LONG"
                else [98.0, 96.0, 94.0]
            ),
        }
        return {
            "market": "BTC/USD",
            "signal": direction,
            "timeframe": "1h",
            "risk": risk,
            "quality_score": 80.0,
            "reasons": ["آزمون شبیه‌سازی"],
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
            },
        }

    def test_valid_paper_long_signal_is_sent(self):
        result = self.telegram.send_signal(self.make_signal("LONG"))
        self.assertTrue(result)
        self.telegram.send_message.assert_called_once()

    def test_valid_paper_short_signal_is_sent(self):
        result = self.telegram.send_signal(self.make_signal("SHORT"))
        self.assertTrue(result)
        self.telegram.send_message.assert_called_once()

    def test_signal_message_uses_perpetual_and_shows_mark_funding_context(self):
        signal = self.make_signal("LONG")
        signal["market_context"].update({
            "timeframe": "1h",
            "mark_price": 101.0,
            "mark_basis_bps": 9.91,
            "best_bid": 100.8,
            "best_ask": 101.0,
            "spread_bps": 19.82,
            "funding_rate": 0.0001,
            "funding_period": "8H",
            "next_funding_time": 1_800_000_000_000,
        })
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn("BTC-SWAP-USDT | 1H | LONG", message)
        self.assertIn("امتیاز کیفیت: ۸۰/۱۰۰", message)
        self.assertIn("قیمت مارک: ۱۰۱.۰۰۰۰", message)
        self.assertIn("فاصله آخرین قیمت تا مارک: +9.91 bps", message)
        self.assertIn("بهترین Bid / Ask: ۱۰۰.۸۰۰۰ / ۱۰۱.۰۰۰۰", message)
        self.assertIn("اسپرد دفتر سفارش: 19.82 bps", message)
        self.assertIn("فاندینگ فعلی (تخمینی): +0.0100% / 8H", message)
        self.assertIn("تسویه بعدی:", message)

    def test_signal_message_discloses_regime_transition_context(self):
        signal = self.make_signal("LONG")
        signal["market_context"].update({
            "market_regime_transition": "TREND_WEAKENING",
            "market_regime_transition_direction": "BEARISH",
            "market_regime_transition_strength": "MODERATE",
        })
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn(
            "تغییر رژیم بازار: TREND_WEAKENING | جهت: BEARISH | قدرت شواهد: MODERATE",
            message,
        )

    def test_signal_message_discloses_cross_market_stress_context(self):
        signal = self.make_signal("LONG")
        signal["market_context"].update({
            "cross_market_stress_status": "WATCH",
            "cross_market_stress_multiplier": 0.5,
            "cross_market_stress_metrics": {
                "btc_range_multiple": 4.2,
                "xau_range_multiple": 5.1,
            },
        })
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn("تنش هم‌زمان BTC/طلا: WATCH | ضریب ریسک: 0.50x", message)
        self.assertIn(
            "شدت دامنه واقعی/شکاف نسبت به مبنا (BTC / طلا): 4.20x / 5.10x",
            message,
        )

    def test_invalid_cross_market_multiplier_is_reported_as_unknown(self):
        signal = self.make_signal("LONG")
        signal["market_context"].update({
            "cross_market_stress_status": "UNKNOWN",
            "cross_market_stress_multiplier": float("nan"),
        })
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn(
            "تنش هم‌زمان BTC/طلا: UNKNOWN | ضریب ریسک: نامشخص",
            message,
        )

    def test_spot_or_unknown_btc_source_is_rejected(self):
        signal = self.make_signal("LONG")
        signal["market_context"] = {
            "data_source": "TOOBIT_SPOT",
            "contract_symbol": "BTCUSDT",
        }
        self.assertFalse(self.telegram.send_signal(signal))
        self.telegram.send_message.assert_not_called()

    def test_wrong_perpetual_contract_symbol_is_rejected(self):
        signal = self.make_signal("LONG")
        signal["market_context"]["contract_symbol"] = "BTCUSDT"
        self.assertFalse(self.telegram.send_signal(signal))
        self.telegram.send_message.assert_not_called()

    def test_xau_signal_uses_verified_perpetual_contract(self):
        signal = self.make_signal("LONG")
        signal["market"] = "XAU/USD"
        signal["market_context"] = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "XAU-SWAP-USDT",
        }
        self.assertTrue(self.telegram.send_signal(signal))
        self.assertIn("XAU-SWAP-USDT | 1H | LONG", self.telegram.send_message.call_args.args[0])

    def test_short_signal_message_uses_compact_format(self):
        signal = self.make_signal("SHORT")
        signal["timeframe"] = "4h"
        signal["market_context"] = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
        }
        self.assertTrue(self.telegram.send_signal(signal))
        self.assertEqual(
            self.telegram.send_message.call_args.args[0],
            "💎 فندق | BTC-SWAP-USDT | 4H | SHORT\n"
            "کیفیت: ۸۰/۱۰۰\n"
            "ورود: ۱۰۰.۰۰۰۰\n"
            "حد ضرر: ۱۰۲.۰۰۰۰\n"
            "TP1: ۹۸.۰۰۰۰ | TP2: ۹۶.۰۰۰۰ | TP3: ۹۴.۰۰۰۰\n"
            "حالت: PAPER",
        )

    def test_missing_optional_context_does_not_block_signal(self):
        signal = self.make_signal("SHORT")
        signal["market_context"] = {
            "data_source": "TOOBIT_PERPETUAL",
            "contract_symbol": "BTC-SWAP-USDT",
        }
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn("BTC-SWAP-USDT | 1H | SHORT", message)
        self.assertIn("امتیاز کیفیت: ۸۰/۱۰۰", message)
        self.assertIn("قیمت مارک: ناموجود", message)
        self.assertIn("فاندینگ فعلی (تخمینی): ناموجود", message)

    def test_live_mode_is_rejected(self):
        signal = self.make_signal()
        signal["risk"]["mode"] = "LIVE"

        self.assertFalse(self.telegram.send_signal(signal))
        self.telegram.send_message.assert_not_called()

    def test_missing_mode_is_rejected(self):
        signal = self.make_signal()
        signal["risk"].pop("mode")

        self.assertFalse(self.telegram.send_signal(signal))
        self.telegram.send_message.assert_not_called()

    def test_educational_only_must_be_true(self):
        for value in (False, None, 1, "true"):
            with self.subTest(value=value):
                self.telegram.send_message.reset_mock()
                signal = self.make_signal()
                signal["risk"]["educational_only"] = value

                self.assertFalse(self.telegram.send_signal(signal))
                self.telegram.send_message.assert_not_called()

    def test_long_targets_must_be_strictly_ascending(self):
        invalid_targets = (
            [102.0, 102.0, 106.0],
            [104.0, 102.0, 106.0],
            [102.0, 106.0, 104.0],
        )

        for targets in invalid_targets:
            with self.subTest(targets=targets):
                self.telegram.send_message.reset_mock()
                signal = self.make_signal("LONG")
                signal["risk"]["take_profits"] = targets

                self.assertFalse(self.telegram.send_signal(signal))
                self.telegram.send_message.assert_not_called()

    def test_short_targets_must_be_strictly_descending(self):
        invalid_targets = (
            [98.0, 98.0, 94.0],
            [96.0, 98.0, 94.0],
            [98.0, 94.0, 96.0],
        )

        for targets in invalid_targets:
            with self.subTest(targets=targets):
                self.telegram.send_message.reset_mock()
                signal = self.make_signal("SHORT")
                signal["risk"]["take_profits"] = targets

                self.assertFalse(self.telegram.send_signal(signal))
                self.telegram.send_message.assert_not_called()



    def test_complete_opportunity_assessment_is_disclosed_as_diagnostic(self):
        signal = self.make_signal("LONG")
        signal["market_context"]["opportunity_assessment"] = {
            "mode": "PAPER_ONLY",
            "status": "COMPLETE",
            "score": 82.5,
            "coverage": 1.0,
            "read_only": True,
            "signal_impact": False,
            "live_orders": False,
        }
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn(
            "ارزیابی فرصت PAPER (تشخیصی؛ نه احتمال برد): کامل | امتیاز: ۸۲.۵/۱۰۰ | پوشش شواهد: ۳/۳",
            message,
        )

    def test_partial_opportunity_assessment_never_displays_composite_score(self):
        signal = self.make_signal("LONG")
        signal["market_context"]["opportunity_assessment"] = {
            "mode": "PAPER_ONLY",
            "status": "PARTIAL",
            "score": 99.0,
            "coverage": 0.6667,
            "read_only": True,
            "signal_impact": False,
            "live_orders": False,
        }
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertIn("ارزیابی فرصت PAPER", message)
        self.assertIn("امتیاز: محاسبه نشد", message)
        self.assertNotIn("۹۹/۱۰۰", message)

    def test_four_hour_primary_alert_remains_compact(self):
        signal = self.make_signal("LONG")
        signal["timeframe"] = "4h"
        signal["market_context"]["opportunity_assessment"] = {
            "mode": "PAPER_ONLY",
            "status": "COMPLETE",
            "score": 82.5,
            "coverage": 1.0,
            "read_only": True,
            "signal_impact": False,
            "live_orders": False,
        }
        self.assertTrue(self.telegram.send_signal(signal))
        message = self.telegram.send_message.call_args.args[0]
        self.assertNotIn("ارزیابی فرصت PAPER", message)
        self.assertEqual(len(message.splitlines()), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
