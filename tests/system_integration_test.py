import unittest
from unittest.mock import Mock

from risk_engine import RiskEngine
from telegram_bot import TelegramBot


class SystemIntegrationTests(unittest.TestCase):

    def setUp(self):
        self.risk_engine = RiskEngine()
        self.telegram = TelegramBot.__new__(TelegramBot)
        self.telegram.send_message = Mock(return_value=True)

    def build_signal(self, direction):
        risk = self.risk_engine.calculate(
            direction=direction,
            entry=100.0,
            atr=2.0,
            account_balance=1000.0,
        )

        return {
            "market": "BTC/USD",
            "signal": direction,
            "risk": risk,
            "timeframe": "1h",
            "quality_score": 85.0,
            "reasons": ["Integration test"],
            "market_context": {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": "BTC-SWAP-USDT",
            },
        }

    def assert_compact_message(self, message, direction):
        lines = message.splitlines()
        self.assertEqual(len(lines), 17)
        self.assertEqual(lines[0], f"BTC-SWAP-USDT | 1H | {direction}")
        self.assertTrue(lines[1].startswith("امتیاز کیفیت: "))
        self.assertTrue(lines[2].startswith("ورود: "))
        self.assertTrue(lines[3].startswith("حد ضرر: "))
        self.assertTrue(lines[4].startswith("TP1: "))
        self.assertTrue(lines[5].startswith("TP2: "))
        self.assertTrue(lines[6].startswith("TP3: "))
        self.assertTrue(lines[7].startswith("قیمت مارک: "))
        self.assertTrue(lines[8].startswith("فاصله آخرین قیمت تا مارک: "))
        self.assertTrue(lines[9].startswith("بهترین Bid / Ask: "))
        self.assertTrue(lines[10].startswith("اسپرد دفتر سفارش: "))
        self.assertTrue(lines[11].startswith("عدم‌تعادل عمق (۵ / ۲۰ سطح): "))
        self.assertTrue(lines[12].startswith("هزینه اسپرد ورود (تخمینی): "))
        self.assertTrue(lines[13].startswith("کارمزد ورود با نرخ تنظیم‌شده: "))
        self.assertTrue(lines[14].startswith("اثر عمق بازار: "))
        self.assertTrue(lines[15].startswith("فاندینگ فعلی (تخمینی): "))
        self.assertTrue(lines[16].startswith("تسویه بعدی: "))
        for forbidden in (
            "بیت‌کوین",
            "خرید",
            "فروش",
            "اطمینان",
            "تحلیل",
            "شبیه‌سازی آزمایشی",
            "سفارش واقعی",
        ):
            self.assertNotIn(forbidden, message)

    def test_long_risk_to_telegram_message(self):
        signal = self.build_signal("LONG")
        result = self.telegram.send_signal(signal)

        self.assertTrue(result)
        message = self.telegram.send_message.call_args.args[0]
        self.assert_compact_message(message, "LONG")

    def test_short_risk_to_telegram_message(self):
        signal = self.build_signal("SHORT")
        result = self.telegram.send_signal(signal)

        self.assertTrue(result)
        message = self.telegram.send_message.call_args.args[0]
        self.assert_compact_message(message, "SHORT")

    def test_risk_levels_are_ordered_for_long(self):
        risk = self.risk_engine.calculate("LONG", 100.0, 2.0)

        self.assertLess(risk["stop_loss"], risk["entry"])
        self.assertEqual(len(risk["take_profits"]), 3)

        self.assertTrue(
            risk["entry"] < risk["take_profits"][0]
            < risk["take_profits"][1]
            < risk["take_profits"][2]
        )

    def test_risk_levels_are_ordered_for_short(self):
        risk = self.risk_engine.calculate("SHORT", 100.0, 2.0)

        self.assertGreater(risk["stop_loss"], risk["entry"])
        self.assertEqual(len(risk["take_profits"]), 3)

        self.assertTrue(
            risk["entry"] > risk["take_profits"][0]
            > risk["take_profits"][1]
            > risk["take_profits"][2]
        )

    def test_direction_mismatch_is_rejected(self):
        signal = self.build_signal("LONG")
        signal["signal"] = "SHORT"

        result = self.telegram.send_signal(signal)

        self.assertFalse(result)
        self.telegram.send_message.assert_not_called()

    def test_invalid_risk_payload_is_rejected(self):
        signal = self.build_signal("LONG")
        signal["risk"]["take_profits"] = [103.0]

        result = self.telegram.send_signal(signal)

        self.assertFalse(result)
        self.telegram.send_message.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
