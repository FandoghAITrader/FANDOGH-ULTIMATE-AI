
from dataclasses import dataclass, field
import math
import logging
import pandas as pd

logger = logging.getLogger("FANDOGH_STRATEGY")


@dataclass
class StrategyResult:
    name: str
    direction: str
    score: float
    reasons: list = field(default_factory=list)


class StrategyEngine:

    REQUIRED = [
        "price", "ema20", "ema50", "ema200",
        "rsi", "macd_hist", "stoch_k",
        "stoch_d", "bb_upper", "bb_lower",
        "vwap", "atr"
    ]

    def __init__(self):
        self.strategies = [
            "TREND_FOLLOWING",
            "MOMENTUM",
            "MEAN_REVERSION",
            "BREAKOUT",
            "VOLUME_CONFIRMATION"
        ]

    @staticmethod
    def number(value):
        if isinstance(value, bool):
            raise ValueError("Boolean is not numeric")

        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Invalid numeric value")

        if not math.isfinite(result):
            raise ValueError("Non-finite numeric value")

        return result

    def validate(self, data, candles):

        if not isinstance(data, dict):
            raise ValueError("Invalid indicator data")

        for key in self.REQUIRED:
            if key not in data:
                raise ValueError(f"Missing indicator: {key}")

            data[key] = self.number(data[key])

        if data["price"] <= 0 or data["atr"] <= 0:
            raise ValueError("Invalid price or ATR")

        if not 0 <= data["rsi"] <= 100:
            raise ValueError("Invalid RSI")

        if not 0 <= data["stoch_k"] <= 100:
            raise ValueError("Invalid stochastic K")

        if not 0 <= data["stoch_d"] <= 100:
            raise ValueError("Invalid stochastic D")

        if data["bb_lower"] > data["bb_upper"]:
            raise ValueError("Invalid Bollinger bands")

        if candles is None or not isinstance(candles, pd.DataFrame):
            raise ValueError("Invalid candles")

        if len(candles) < 21:
            raise ValueError("Insufficient candles")

        for column in ["high", "low", "close", "volume"]:
            if column not in candles.columns:
                raise ValueError(f"Missing candle field: {column}")

        for column in ["high", "low", "close", "volume"]:
            candles[column] = pd.to_numeric(
                candles[column], errors="coerce"
            )

        if not candles[["high", "low", "close", "volume"]].tail(21).notna().all().all():
            raise ValueError("Invalid candle values")

        if not all(
            math.isfinite(float(x))
            for x in candles[["high", "low", "close", "volume"]].tail(21).to_numpy().flatten()
        ):
            raise ValueError("Non-finite candle values")

        recent = candles.tail(21)

        if (recent["high"] < recent["low"]).any():
            raise ValueError("Invalid candle high/low")

        if (recent["volume"] < 0).any():
            raise ValueError("Negative volume")

        return True

    def _result(self, name, long_score, short_score, reasons):

        if long_score > short_score:
            direction = "LONG"
            score = float(long_score)

        elif short_score > long_score:
            direction = "SHORT"
            score = -float(short_score)

        else:
            direction = "WAIT"
            score = 0.0

        return StrategyResult(
            name=name,
            direction=direction,
            score=score,
            reasons=reasons
        )

    def trend_following(self, data):

        long_score = 0
        short_score = 0
        reasons = []

        if data["ema20"] > data["ema50"]:
            long_score += 1
            reasons.append("EMA20 above EMA50")

        elif data["ema20"] < data["ema50"]:
            short_score += 1
            reasons.append("EMA20 below EMA50")

        if data["ema50"] > data["ema200"]:
            long_score += 2
            reasons.append("Medium-term trend positive")

        elif data["ema50"] < data["ema200"]:
            short_score += 2
            reasons.append("Medium-term trend negative")

        if data["price"] > data["vwap"]:
            long_score += 1
            reasons.append("Price above VWAP")

        elif data["price"] < data["vwap"]:
            short_score += 1
            reasons.append("Price below VWAP")

        return self._result(
            "TREND_FOLLOWING",
            long_score,
            short_score,
            reasons
        )

    def momentum(self, data):

        long_score = 0
        short_score = 0
        reasons = []

        if 55 < data["rsi"] < 75:
            long_score += 1
            reasons.append("Positive RSI momentum")

        elif 25 < data["rsi"] < 45:
            short_score += 1
            reasons.append("Negative RSI momentum")

        if data["macd_hist"] > 0:
            long_score += 1
            reasons.append("Positive MACD histogram")

        elif data["macd_hist"] < 0:
            short_score += 1
            reasons.append("Negative MACD histogram")

        if data["stoch_k"] > data["stoch_d"]:
            long_score += 1
            reasons.append("Stochastic momentum positive")

        elif data["stoch_k"] < data["stoch_d"]:
            short_score += 1
            reasons.append("Stochastic momentum negative")

        return self._result(
            "MOMENTUM",
            long_score,
            short_score,
            reasons
        )

    def mean_reversion(self, data):

        long_score = 0
        short_score = 0
        reasons = []

        if (
            data["price"] < data["bb_lower"]
            and data["rsi"] < 30
        ):
            long_score += 2
            reasons.append("Oversold statistical condition")

        elif (
            data["price"] > data["bb_upper"]
            and data["rsi"] > 70
        ):
            short_score += 2
            reasons.append("Overbought statistical condition")

        return self._result(
            "MEAN_REVERSION",
            long_score,
            short_score,
            reasons
        )

    def breakout(self, data, candles):

        previous = candles.iloc[-21:-1]

        previous_high = float(previous["high"].max())
        previous_low = float(previous["low"].min())

        price = data["price"]

        long_score = 0
        short_score = 0
        reasons = []

        if price > previous_high:
            long_score += 2
            reasons.append("Price above previous range")

        elif price < previous_low:
            short_score += 2
            reasons.append("Price below previous range")

        else:
            reasons.append("Price remains inside previous range")

        return self._result(
            "BREAKOUT",
            long_score,
            short_score,
            reasons
        )

    def volume_confirmation(self, candles):

        recent = candles.iloc[-1]
        previous = candles.iloc[-21:-1]

        avg_volume = float(previous["volume"].mean())
        current_volume = float(recent["volume"])

        long_score = 0
        short_score = 0
        reasons = []

        # Volume is only a supporting observation.
        if avg_volume <= 0:
            reasons.append("Volume unavailable")
            return self._result(
                "VOLUME_CONFIRMATION",
                long_score,
                short_score,
                reasons
            )

        if current_volume >= avg_volume * 1.5:
            reasons.append("Volume above recent average")

            if float(recent["close"]) > float(recent["open"]):
                long_score += 1
                reasons.append("Positive candle direction")

            elif float(recent["close"]) < float(recent["open"]):
                short_score += 1
                reasons.append("Negative candle direction")

        else:
            reasons.append("No significant volume expansion")

        return self._result(
            "VOLUME_CONFIRMATION",
            long_score,
            short_score,
            reasons
        )

    def analyze(self, data, candles):

        self.validate(data, candles)

        results = [
            self.trend_following(data),
            self.momentum(data),
            self.mean_reversion(data),
            self.breakout(data, candles),
            self.volume_confirmation(candles)
        ]

        long_score = sum(
            r.score for r in results
            if r.direction == "LONG"
        )

        short_score = sum(
            abs(r.score) for r in results
            if r.direction == "SHORT"
        )

        long_votes = sum(
            r.direction == "LONG" for r in results
        )

        short_votes = sum(
            r.direction == "SHORT" for r in results
        )

        if (
            long_score >= 5
            and long_score - short_score >= 2
            and long_votes >= 2
        ):
            final_signal = "LONG"

        elif (
            short_score >= 5
            and short_score - long_score >= 2
            and short_votes >= 2
        ):
            final_signal = "SHORT"

        else:
            final_signal = "WAIT"

        return {
            "signal": final_signal,
            "long_score": long_score,
            "short_score": short_score,
            "long_votes": long_votes,
            "short_votes": short_votes,
            "strategies": [
                {
                    "name": r.name,
                    "direction": r.direction,
                    "score": r.score,
                    "reasons": r.reasons
                }
                for r in results
            ]
        }
