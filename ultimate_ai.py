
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
        self.indicators = TechnicalIndicators()

        self.markets = [
            "BTC/USD",
            "XAU/USD"
        ]

    def classify_market(self, data):

        if data is None or len(data) < 200:
            return {
                "trend": "نامشخص",
                "strength": 0,
                "reason": "اطلاعات کافی نیست"
            }

        close = data["close"]

        ema20 = close.ewm(span=20).mean().iloc[-1]
        ema50 = close.ewm(span=50).mean().iloc[-1]
        ema200 = close.ewm(span=200).mean().iloc[-1]

        price = float(close.iloc[-1])

        if price <= 0:
            return {
                "trend": "نامشخص",
                "strength": 0,
                "reason": "قیمت معتبر نیست"
            }

        bullish = (
            price > ema20 > ema50 > ema200
        )

        bearish = (
            price < ema20 < ema50 < ema200
        )

        if bullish:
            trend = "صعودی"
            reason = "قیمت و میانگین‌ها آرایش صعودی دارند"

        elif bearish:
            trend = "ریزشـی"
            reason = "قیمت و میانگین‌ها آرایش نزولی دارند"

        else:
            trend = "رنج یا تغییر روند"
            reason = "هم‌جهتی کافی بین قیمت و میانگین‌ها وجود ندارد"

        strength = min(
            100,
            int(
                abs(price - ema200)
                / price * 1000
            )
        )

        return {
            "trend": trend,
            "strength": strength,
            "reason": reason,
            "price": round(price, 4)
        }

    def analyze_market(self, market):

        try:
            data = fetch_market_data(market)

            if data is None:
                return f"📊 {market}\nاطلاعات بازار در دسترس نیست"

            result = self.classify_market(data)

            return f"""
💎 FANDOGH ULTIMATE AI

📊 بازار: {market}

💰 قیمت: {result.get('price', 'نامشخص')}

📈 وضعیت بازار: {result['trend']}

💪 شاخص فاصله روند: {result['strength']}/100

🧠 دلیل تحلیل:
{result['reason']}

🕒 زمان:
{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}

⚙️ تحلیل آزمایشی و آموزشی
"""

        except Exception as error:
            logger.exception("Analysis failed")
            return f"خطا در تحلیل {market}: {error}"

    def run(self):

        self.telegram.send_status(
            "شروع تحلیل وضعیت بازار توسط FANDOGH ULTIMATE AI"
        )

        for market in self.markets:

            report = self.analyze_market(market)

            self.telegram.send_message(report)


if __name__ == "__main__":
    bot = UltimateAI()
    bot.run()
