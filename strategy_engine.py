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
            "BREAKOUT"
        ]

    def validate(self, data, candles):

        if not isinstance(data, dict):
            raise ValueError("Invalid indicator data")

        for key in self.REQUIRED:
            if key not in data:
                raise ValueError(f"Missing indicator: {key}")

            value = float(data[key])

            if not math.isfinite(value):
                raise ValueError(f"Invalid indicator: {key}")

        if data["price"] <= 0:
            raise ValueError("Invalid price")

        if not 0 <= data["rsi"] <= 100:
            raise ValueError("Invalid RSI")

        if candles is None or not isinstance(
            candles, pd.DataFrame
        ):
            raise ValueError("Invalid candles")

        if len(candles) < 21:
            raise ValueError("Insufficient candles")

        for column in ["high", "low", "close"]:
            if column not in candles.columns:
                raise ValueError(f"Missing candle field: {column}")

        return True

    def _result(
        self,
        name,
        long_score,
        short_score,
        reasons
    ):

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
            long_score += 1
            reasons.append("EMA50 above EMA200")

        elif data["ema50"] < data["ema200"]:
            short_score += 1
            reasons.append("EMA50 below EMA200")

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

        if data["rsi"] > 55:
            long_score += 1
            reasons.append("Positive RSI momentum")

        elif data["rsi"] < 45:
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
            reasons.append("Stochastic bullish")

        elif data["stoch_k"] < data["stoch_d"]:
            short_score += 1
            reasons.append("Stochastic bearish")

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
            reasons.append("Oversold conditions")

        elif (
            data["price"] > data["bb_upper"]
            and data["rsi"] > 70
        ):
            short_score += 2
            reasons.append("Overbought conditions")

        return self._result(
            "MEAN_REVERSION",
            long_score,
            short_score,
            reasons
        )

    def breakout(self, data, candles):

        long_score = 0
        short_score = 0
        reasons = []

        previous = candles.iloc[-21:-1]

        previous_high = float(
            previous["high"].max()
        )

        previous_low = float(
            previous["low"].min()
        )

        price = float(data["price"])

        if price > previous_high:
            long_score += 2
            reasons.append("Upside range breakout")

        elif price < previous_low:
            short_score += 2
            reasons.append("Downside range breakout")

        else:
            reasons.append("No confirmed range breakout")

        return self._result(
            "BREAKOUT",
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
            self.breakout(data, candles)
        ]

        long_score = sum(
            r.score
            for r in results
            if r.direction == "LONG"
        )

        short_score = sum(
            abs(r.score)
            for r in results
            if r.direction == "SHORT"
        )

        long_votes = sum(
            r.direction == "LONG"
            for r in results
        )

        short_votes = sum(
            r.direction == "SHORT"
            for r in results
        )

        # Conservative educational classification.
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
