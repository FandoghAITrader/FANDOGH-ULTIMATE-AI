
import math


class SignalEngine:

    def generate_signal(
        self,
        market,
        indicators,
        candles,
        account_balance=1000
    ):

        if market not in ("BTC/USD", "XAU/USD"):
            raise ValueError("Unsupported market")

        required = [
            "price", "ema20", "ema50", "ema200",
            "rsi", "macd_hist", "stoch_k",
            "stoch_d", "atr", "vwap"
        ]

        if not isinstance(indicators, dict):
            raise ValueError("Invalid indicators")

        for key in required:
            value = indicators.get(key)

            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(
                    f"Invalid indicator: {key}"
                )

        if indicators["price"] <= 0:
            raise ValueError("Invalid price")

        if candles is None or len(candles) < 21:
            raise ValueError("Insufficient candles")

        long_score = 0
        short_score = 0
        reasons = []

        if indicators["ema20"] > indicators["ema50"]:
            long_score += 1
            reasons.append("روند کوتاه‌مدت صعودی")

        elif indicators["ema20"] < indicators["ema50"]:
            short_score += 1
            reasons.append("روند کوتاه‌مدت نزولی")

        if indicators["price"] > indicators["ema200"]:
            long_score += 1
            reasons.append("قیمت بالاتر از EMA200")

        elif indicators["price"] < indicators["ema200"]:
            short_score += 1
            reasons.append("قیمت پایین‌تر از EMA200")

        if indicators["rsi"] > 55:
            long_score += 1
            reasons.append("قدرت مومنتوم صعودی")

        elif indicators["rsi"] < 45:
            short_score += 1
            reasons.append("قدرت مومنتوم نزولی")

        if indicators["macd_hist"] > 0:
            long_score += 1
            reasons.append("MACD مثبت")

        elif indicators["macd_hist"] < 0:
            short_score += 1
            reasons.append("MACD منفی")

        if indicators["price"] > indicators["vwap"]:
            long_score += 1

        elif indicators["price"] < indicators["vwap"]:
            short_score += 1

        if long_score >= 4 and long_score > short_score:
            direction = "LONG"

        elif short_score >= 4 and short_score > long_score:
            direction = "SHORT"

        else:
            direction = "WAIT"

        return {
            "market": market,
            "signal": direction,
            "price": indicators["price"],
            "long_score": long_score,
            "short_score": short_score,
            "reasons": reasons,
            "mode": "EDUCATIONAL_ANALYSIS"
        }

    @staticmethod
    def format_telegram(report):

        market_names = {
            "BTC/USD": "بیت‌کوین",
            "XAU/USD": "طلا"
        }

        signal_names = {
            "LONG": "تمایل صعودی",
            "SHORT": "تمایل نزولی",
            "WAIT": "بدون تأیید روند"
        }

        reasons = "\n".join(
            f"• {reason}"
            for reason in report["reasons"]
        )

        return (
            "💎 FANDOGH ULTIMATE AI\n"
            "━━━━━━━━━━━━━━\n"
            f"بازار: {market_names[report['market']]}\n"
            f"وضعیت: {signal_names[report['signal']]}\n"
            f"قیمت: {report['price']}\n\n"
            f"امتیاز صعودی: {report['long_score']}\n"
            f"امتیاز نزولی: {report['short_score']}\n\n"
            f"دلایل تحلیل:\n{reasons}\n\n"
            "حالت: تحلیل آموزشی\n"
            "بدون اجرای سفارش واقعی"
        )
