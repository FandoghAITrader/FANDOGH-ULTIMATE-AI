
import logging
from datetime import datetime, timezone

from market_data import fetch_market_data
from indicators import TechnicalIndicators
from telegram_bot import TelegramBot

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class UltimateAI:

    def __init__(self):
        self.telegram = TelegramBot()
        self.markets = ["BTC/USD", "XAU/USD"]

    def classify_market(self, values):

        required = [
            "price", "ema20", "ema50", "ema100",
            "ema200", "rsi", "macd", "macd_signal",
            "bb_upper", "bb_lower"
        ]

        if not isinstance(values, dict):
            return {
                "trend": "نامشخص",
                "strength": 0,
                "reason": "داده معتبر نیست"
            }

        if any(key not in values for key in required):
            return {
                "trend": "نامشخص",
                "strength": 0,
                "reason": "اندیکاتورهای ضروری موجود نیستند"
            }

        price = values["price"]
        ema20 = values["ema20"]
        ema50 = values["ema50"]
        ema100 = values["ema100"]
        ema200 = values["ema200"]
        rsi = values["rsi"]
        macd = values["macd"]
        macd_signal = values["macd_signal"]

        if price <= 0:
            return {
                "trend": "نامشخص",
                "strength": 0,
                "reason": "قیمت معتبر نیست"
            }

        bullish = sum([
            price > ema20,
            ema20 > ema50,
            ema50 > ema100,
            ema100 > ema200,
            rsi > 55,
            macd > macd_signal
        ])

        bearish = sum([
            price < ema20,
            ema20 < ema50,
            ema50 < ema100,
            ema100 < ema200,
            rsi < 45,
            macd < macd_signal
        ])

        if bullish >= 5:
            trend = "صعودی"
            reason = "هم‌جهتی میانگین‌ها و مومنتوم مثبت"

        elif bearish >= 5:
            trend = "ریزشـی"
            reason = "هم‌جهتی میانگین‌ها و مومنتوم منفی"

        elif abs(bullish - bearish) <= 1:
            trend = "رنج یا خنثی"
            reason = "جهت مشخصی در اندیکاتورها دیده نمی‌شود"

        else:
            trend = "در حال تغییر"
            reason = "نشانه‌های بازار هنوز هم‌جهت نیستند"

        strength = int(
            max(bullish, bearish) / 6 * 100
        )

        return {
            "trend": trend,
            "strength": strength,
            "reason": reason,
            "price": round(price, 4),
            "rsi": round(rsi, 2),
            "ema20": round(ema20, 4),
            "ema50": round(ema50, 4),
            "ema200": round(ema200, 4)
        }

    def analyze_market(self, market, candles):

        try:
            values = TechnicalIndicators.calculate(candles)

            result = self.classify_market(values)

            return f"""
💎 FANDOGH ULTIMATE AI

📊 بازار: {market}

💰 قیمت: {result.get('price', 'نامشخص')}

📈 وضعیت بازار: {result['trend']}

💪 امتیاز هم‌جهتی: {result['strength']}/100

📉 RSI: {result.get('rsi', 'نامشخص')}

📊 EMA20: {result.get('ema20', 'نامشخص')}
📊 EMA50: {result.get('ema50', 'نامشخص')}
📊 EMA200: {result.get('ema200', 'نامشخص')}

🧠 دلیل تحلیل:
{result['reason']}

🕒 زمان:
{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}

⚙️ تحلیل آزمایشی و آموزشی
"""

        except Exception:
            logger.exception("%s analysis failed", market)
            return (
                f"⚠️ {market}\n"
                "تحلیل ناموفق بود؛ اطلاعات بررسی شود."
            )

    def run(self):

        self.telegram.send_status(
            "شروع تحلیل وضعیت بازار FANDOGH ULTIMATE AI"
        )

        try:
            markets = fetch_market_data()

        except Exception:
            logger.exception("Market data error")
            self.telegram.send_status(
                "خطا در دریافت اطلاعات بازار"
            )
            return

        for market in self.markets:

            item = markets.get(market)

            if not item or item.get("status") != "OK":
                self.telegram.send_message(
                    f"⚠️ {market}\nاطلاعات بازار در دسترس نیست."
                )
                continue

            report = self.analyze_market(
                market,
                item["candles"]
            )

            self.telegram.send_message(report)


if __name__ == "__main__":
    bot = UltimateAI()
    bot.run()
