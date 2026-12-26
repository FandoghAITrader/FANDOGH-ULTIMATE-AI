
import math
import logging
import pandas as pd


logger = logging.getLogger("FANDOGH_MTF")


class MultiTimeframeAnalyzer:

    TIMEFRAMES = ("1d", "4h", "1h", "15m", "5m")
    DIRECTION_TIMEFRAMES = ("4h", "1h")
    MIN_CANDLES = 60
    MIN_VALID_CLOSES = 50

    @staticmethod
    def valid_number(value):
        try:
            number = float(value)
            return math.isfinite(number)
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def empty_result(trend):
        return {
            "trend": trend,
            "ema_alignment": "UNKNOWN",
            "price_position": "UNKNOWN",
            "is_pullback": False,
            "price": None,
            "ema20": None,
            "ema50": None,
        }

    def analyze(self, timeframe_data):

        if not isinstance(timeframe_data, dict):
            timeframe_data = {}

        results = {}
        bullish = 0
        bearish = 0
        neutral = 0
        valid_count = 0
        directional_valid_count = 0

        for timeframe in self.TIMEFRAMES:

            candles = timeframe_data.get(timeframe)

            if not isinstance(candles, (list, tuple)):
                results[timeframe] = self.empty_result(
                    "INSUFFICIENT_DATA"
                )
                continue

            if len(candles) < self.MIN_CANDLES:
                results[timeframe] = self.empty_result(
                    "INSUFFICIENT_DATA"
                )
                continue

            try:
                df = pd.DataFrame(candles).copy()

                if "close" not in df.columns:
                    raise ValueError("Missing close column")

                df["close"] = pd.to_numeric(
                    df["close"],
                    errors="coerce",
                )

                close = df["close"].dropna()
                close = close[
                    close.map(self.valid_number)
                ]

                if len(close) < self.MIN_VALID_CLOSES:
                    raise ValueError(
                        "Insufficient valid close prices"
                    )

                if (close <= 0).any():
                    raise ValueError("Invalid close price")

                ema20_series = close.ewm(
                    span=20,
                    adjust=False,
                ).mean()

                ema50_series = close.ewm(
                    span=50,
                    adjust=False,
                ).mean()

                price = float(close.iloc[-1])
                ema20 = float(ema20_series.iloc[-1])
                ema50 = float(ema50_series.iloc[-1])

                if not all(
                    self.valid_number(value)
                    for value in (price, ema20, ema50)
                ):
                    raise ValueError(
                        "Non-finite timeframe result"
                    )

                valid_count += 1

                if timeframe in self.DIRECTION_TIMEFRAMES:
                    directional_valid_count += 1

                if ema20 > ema50:
                    trend = "BULLISH"
                    alignment = "BULLISH"

                    if timeframe in self.DIRECTION_TIMEFRAMES:
                        bullish += 1

                    if price >= ema20:
                        price_position = "ABOVE_EMA20"
                        is_pullback = False
                    else:
                        price_position = "BELOW_EMA20"
                        is_pullback = True

                elif ema20 < ema50:
                    trend = "BEARISH"
                    alignment = "BEARISH"

                    if timeframe in self.DIRECTION_TIMEFRAMES:
                        bearish += 1

                    if price <= ema20:
                        price_position = "BELOW_EMA20"
                        is_pullback = False
                    else:
                        price_position = "ABOVE_EMA20"
                        is_pullback = True

                else:
                    trend = "NEUTRAL"
                    alignment = "NEUTRAL"

                    if timeframe in self.DIRECTION_TIMEFRAMES:
                        neutral += 1

                    price_position = "AT_EMA20"
                    is_pullback = False

                results[timeframe] = {
                    "trend": trend,
                    "ema_alignment": alignment,
                    "price_position": price_position,
                    "is_pullback": is_pullback,
                    "price": round(price, 8),
                    "ema20": round(ema20, 8),
                    "ema50": round(ema50, 8),
                }

            except Exception as error:
                logger.warning(
                    "%s timeframe analysis failed: %s",
                    timeframe,
                    error,
                )

                results[timeframe] = self.empty_result("ERROR")

        if valid_count == len(self.TIMEFRAMES):
            status = "OK"
        elif valid_count > 0:
            status = "PARTIAL"
        else:
            status = "INSUFFICIENT_DATA"

        if directional_valid_count < 2:
            overall = "UNAVAILABLE"
            alignment = "NOT_ALIGNED"

        elif bullish == 2:
            overall = "BULLISH"
            alignment = "BULLISH"

        elif bearish == 2:
            overall = "BEARISH"
            alignment = "BEARISH"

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
            "directional_valid_timeframes": directional_valid_count,
            "alignment": alignment,
            "timeframes": results,
            "educational_only": True,
        }
