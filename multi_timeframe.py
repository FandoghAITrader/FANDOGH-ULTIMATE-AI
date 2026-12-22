
import math
import logging
import pandas as pd


logger = logging.getLogger("FANDOGH_MTF")


class MultiTimeframeAnalyzer:

    TIMEFRAMES = ("5m", "15m", "1h", "4h")
    MIN_CANDLES = 60
    MIN_VALID_CLOSES = 50

    @staticmethod
    def valid_number(value):
        try:
            number = float(value)
            return math.isfinite(number)
        except (TypeError, ValueError, OverflowError):
            return False

    def analyze(self, timeframe_data):

        if not isinstance(timeframe_data, dict):
            timeframe_data = {}

        results = {}
        bullish = 0
        bearish = 0
        neutral = 0
        valid_count = 0

        for timeframe in self.TIMEFRAMES:

            candles = timeframe_data.get(timeframe)

            if not isinstance(candles, (list, tuple)):
                results[timeframe] = {
                    "trend": "INSUFFICIENT_DATA",
                    "price": None,
                    "ema20": None,
                    "ema50": None
                }
                continue

            if len(candles) < self.MIN_CANDLES:
                results[timeframe] = {
                    "trend": "INSUFFICIENT_DATA",
                    "price": None,
                    "ema20": None,
                    "ema50": None
                }
                continue

            try:
                df = pd.DataFrame(candles).copy()

                if "close" not in df.columns:
                    raise ValueError("Missing close column")

                df["close"] = pd.to_numeric(
                    df["close"],
                    errors="coerce"
                )

                close = df["close"].dropna()

                close = close[
                    close.map(self.valid_number)
                ]

                if len(close) < self.MIN_VALID_CLOSES:
                    raise ValueError("Insufficient valid close prices")

                if (close <= 0).any():
                    raise ValueError("Invalid close price")

                ema20_series = close.ewm(
                    span=20,
                    adjust=False
                ).mean()

                ema50_series = close.ewm(
                    span=50,
                    adjust=False
                ).mean()

                price = float(close.iloc[-1])
                ema20 = float(ema20_series.iloc[-1])
                ema50 = float(ema50_series.iloc[-1])

                if not all(
                    self.valid_number(x)
                    for x in (price, ema20, ema50)
                ):
                    raise ValueError("Non-finite timeframe result")

                valid_count += 1

                if price > ema20 > ema50:
                    trend = "BULLISH"
                    bullish += 1

                elif price < ema20 < ema50:
                    trend = "BEARISH"
                    bearish += 1

                else:
                    trend = "NEUTRAL"
                    neutral += 1

                results[timeframe] = {
                    "trend": trend,
                    "price": round(price, 8),
                    "ema20": round(ema20, 8),
                    "ema50": round(ema50, 8)
                }

            except Exception as error:
                logger.warning(
                    "%s timeframe analysis failed: %s",
                    timeframe,
                    error
                )

                results[timeframe] = {
                    "trend": "ERROR",
                    "price": None,
                    "ema20": None,
                    "ema50": None
                }

        if valid_count == len(self.TIMEFRAMES):
            status = "OK"
        elif valid_count > 0:
            status = "PARTIAL"
        else:
            status = "INSUFFICIENT_DATA"

        if valid_count >= 3 and bullish >= 3:
            overall = "BULLISH"
            alignment = "BULLISH"

        elif valid_count >= 3 and bearish >= 3:
            overall = "BEARISH"
            alignment = "BEARISH"

        elif valid_count == 0:
            overall = "UNAVAILABLE"
            alignment = "NOT_ALIGNED"

        else:
            overall = "MIXED"
            alignment = "PARTIALLY_ALIGNED"

        return {
            "status": status,
            "overall_trend": overall,
            "bullish_timeframes": bullish,
            "bearish_timeframes": bearish,
            "neutral_timeframes": neutral,
            "valid_timeframes": valid_count,
            "alignment": alignment,
            "timeframes": results,
            "educational_only": True
        }
