
import pandas as pd


class MultiTimeframeAnalyzer:

    TIMEFRAMES = ("5m", "15m", "1h", "4h")

    def analyze(self, timeframe_data):

        timeframe_data = timeframe_data or {}

        results = {}
        bullish = 0
        bearish = 0
        neutral = 0

        for timeframe in self.TIMEFRAMES:

            candles = timeframe_data.get(timeframe)

            if not isinstance(candles, (list, tuple)) or len(candles) < 60:
                results[timeframe] = {
                    "trend": "INSUFFICIENT_DATA",
                    "price": None,
                    "ema20": None,
                    "ema50": None
                }
                neutral += 1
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

                if len(close) < 50:
                    raise ValueError("Insufficient valid candles")

                ema20 = close.ewm(
                    span=20,
                    adjust=False
                ).mean().iloc[-1]

                ema50 = close.ewm(
                    span=50,
                    adjust=False
                ).mean().iloc[-1]

                price = float(close.iloc[-1])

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
                    "price": round(price, 5),
                    "ema20": round(float(ema20), 5),
                    "ema50": round(float(ema50), 5)
                }

            except Exception as error:
                results[timeframe] = {
                    "trend": "ERROR",
                    "message": str(error)
                }
                neutral += 1

        if bullish >= 3:
            overall = "BULLISH"
            alignment = "BULLISH"

        elif bearish >= 3:
            overall = "BEARISH"
            alignment = "BEARISH"

        else:
            overall = "MIXED"
            alignment = "PARTIALLY_ALIGNED" if bullish or bearish else "NOT_ALIGNED"

        return {
            "overall_trend": overall,
            "bullish_timeframes": bullish,
            "bearish_timeframes": bearish,
            "neutral_timeframes": neutral,
            "alignment": alignment,
            "timeframes": results
        }
