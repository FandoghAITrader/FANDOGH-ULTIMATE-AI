
import math
import logging

from indicators import TechnicalIndicators


logger = logging.getLogger("FANDOGH_OPPORTUNITY_ENGINE")


class OpportunityEngine:
    """
    Educational market-condition evaluator.
    This module does not place orders or issue trading instructions.
    """

    MIN_CANDLES = 250

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None

        try:
            result = float(value)
            return result if math.isfinite(result) else None
        except (TypeError, ValueError, OverflowError):
            return None

    @staticmethod
    def _score(value):
        return max(0.0, min(100.0, float(value)))

    def evaluate(self, market, candles):
        if candles is None or len(candles) < self.MIN_CANDLES:
            raise ValueError("Insufficient candles for analysis")

        indicators = TechnicalIndicators.calculate(candles)

        required = (
            "price", "ema20", "ema50", "ema100", "ema200",
            "rsi", "macd_hist", "atr", "adx",
            "plus_di", "minus_di", "vwap", "roc"
        )

        values = {
            key: self._number(indicators.get(key))
            for key in required
        }

        missing = [
            key for key, value in values.items()
            if value is None
        ]

        if missing:
            raise ValueError(
                "Invalid indicators: " + ", ".join(missing)
            )

        price = values["price"]
        ema20 = values["ema20"]
        ema50 = values["ema50"]
        ema100 = values["ema100"]
        ema200 = values["ema200"]
        rsi = values["rsi"]
        macd_hist = values["macd_hist"]
        atr = values["atr"]
        adx = values["adx"]
        plus_di = values["plus_di"]
        minus_di = values["minus_di"]
        vwap = values["vwap"]
        roc = values["roc"]

        if price <= 0 or atr <= 0:
            raise ValueError("Invalid price or ATR")

        long_score = 0.0
        short_score = 0.0
        long_reasons = []
        short_reasons = []

        # EMA structure
        if ema20 > ema50:
            long_score += 12
            long_reasons.append("EMA20 بالاتر از EMA50 است")
        elif ema20 < ema50:
            short_score += 12
            short_reasons.append("EMA20 پایین‌تر از EMA50 است")

        if ema50 > ema100 > ema200:
            long_score += 14
            long_reasons.append("ساختار میان‌مدت EMA صعودی است")
        elif ema50 < ema100 < ema200:
            short_score += 14
            short_reasons.append("ساختار میان‌مدت EMA نزولی است")

        # Price position
        if price > ema20 and price > ema50:
            long_score += 8
            long_reasons.append("قیمت بالاتر از EMA20 و EMA50 است")
        elif price < ema20 and price < ema50:
            short_score += 8
            short_reasons.append("قیمت پایین‌تر از EMA20 و EMA50 است")

        # RSI momentum
        if 52 <= rsi <= 68:
            long_score += 12
            long_reasons.append("مومنتوم RSI به نفع جهت صعودی است")
        elif 32 <= rsi <= 48:
            short_score += 12
            short_reasons.append("مومنتوم RSI به نفع جهت نزولی است")
        elif rsi > 75:
            long_reasons.append("RSI بالا است؛ احتمال کشیدگی حرکت وجود دارد")
        elif rsi < 25:
            short_reasons.append("RSI پایین است؛ احتمال کشیدگی حرکت وجود دارد")

        # MACD momentum
        if macd_hist > 0:
            long_score += 10
            long_reasons.append("هیستوگرام MACD مثبت است")
        elif macd_hist < 0:
            short_score += 10
            short_reasons.append("هیستوگرام MACD منفی است")

        # Directional movement
        if plus_di > minus_di:
            long_score += 10
            long_reasons.append("شاخص حرکت مثبت از منفی بیشتر است")
        elif minus_di > plus_di:
            short_score += 10
            short_reasons.append("شاخص حرکت منفی از مثبت بیشتر است")

        # VWAP
        if price > vwap:
            long_score += 8
            long_reasons.append("قیمت بالاتر از VWAP است")
        elif price < vwap:
            short_score += 8
            short_reasons.append("قیمت پایین‌تر از VWAP است")

        # Rate of change
        if roc > 0:
            long_score += 8
            long_reasons.append("تغییرات قیمت در دوره اخیر مثبت است")
        elif roc < 0:
            short_score += 8
            short_reasons.append("تغییرات قیمت در دوره اخیر منفی است")

        # Trend strength
        if adx >= 25:
            strength = "قوی"
        elif adx >= 18:
            strength = "متوسط"
        else:
            strength = "ضعیف یا بدون روند مشخص"

        if adx < 15:
            long_score *= 0.85
            short_score *= 0.85

        long_score = self._score(long_score)
        short_score = self._score(short_score)

        difference = abs(long_score - short_score)

        if difference < 10:
            bias = "NEUTRAL"
            status = "بازار جهت مشخصی ندارد"
        elif long_score > short_score:
            bias = "BULLISH"
            status = "تمایل تحلیلی بازار صعودی است"
        else:
            bias = "BEARISH"
            status = "تمایل تحلیلی بازار نزولی است"

        if bias == "BULLISH":
            reasons = long_reasons
        elif bias == "BEARISH":
            reasons = short_reasons
        else:
            reasons = (
                long_reasons[:3] + short_reasons[:3]
            )

        return {
            "market": str(market),
            "bias": bias,
            "status": status,
            "long_score": round(long_score, 1),
            "short_score": round(short_score, 1),
            "trend_strength": strength,
            "price": round(price, 8),
            "rsi": round(rsi, 2),
            "adx": round(adx, 2),
            "atr": round(atr, 8),
            "reasons": reasons,
            "disclaimer": (
                "تحلیل آموزشی است؛ امتیازها احتمال موفقیت "
                "یا توصیه معاملاتی نیستند."
            ),
        }
