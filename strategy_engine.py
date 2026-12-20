
from dataclasses import dataclass, field
import math


@dataclass
class StrategyResult:
    name: str
    direction: str
    score: float
    reasons: list = field(default_factory=list)


class StrategyEngine:

    def __init__(self):
        self.strategies = [
            "TREND_FOLLOWING",
            "MOMENTUM",
            "MEAN_REVERSION",
            "BREAKOUT"
        ]

    def _result(self, name, long_score, short_score, reasons):

        if long_score > short_score:
            direction = "LONG"
            score = long_score
        elif short_score > long_score:
            direction = "SHORT"
            score = -short_score
        else:
            direction = "WAIT"
            score = 0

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
            reasons.append("Bullish EMA20/EMA50")
        elif data["ema20"] < data["ema50"]:
            short_score += 1
            reasons.append("Bearish EMA20/EMA50")

        if data["ema50"] > data["ema200"]:
            long_score += 1
            reasons.append("Bullish EMA50/EMA200")
        elif data["ema50"] < data["ema200"]:
            short_score += 1
            reasons.append("Bearish EMA50/EMA200")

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
            reasons.append("Bullish RSI momentum")
        elif data["rsi"] < 45:
            short_score += 1
            reasons.append("Bearish RSI momentum")

        if data["macd_hist"] > 0:
            long_score += 1
            reasons.append("Positive MACD histogram")
        elif data["macd_hist"] < 0:
            short_score += 1
            reasons.append("Negative MACD histogram")

        if data["stoch_k"] > data["stoch_d"]:
            long_score += 1
            reasons.append("Bullish stochastic")
        elif data["stoch_k"] < data["stoch_d"]:
            short_score += 1
            reasons.append("Bearish stochastic")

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

        if data["price"] < data["bb_lower"] and data["rsi"] < 30:
            long_score += 2
            reasons.append("Oversold conditions")

        if data["price"] > data["bb_upper"] and data["rsi"] > 70:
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

        if candles is None or len(candles) < 21:
            return self._result(
                "BREAKOUT", 0, 0,
                ["Insufficient candles"]
            )

        previous = candles.iloc[-21:-1]

        previous_high = float(previous["high"].max())
        previous_low = float(previous["low"].min())

        if data["price"] > previous_high:
            long_score += 2
            reasons.append("Upside range breakout")

        elif data["price"] < previous_low:
            short_score += 2
            reasons.append("Downside range breakout")

        return self._result(
            "BREAKOUT",
            long_score,
            short_score,
            reasons
        )

    def analyze(self, data, candles):

        results = [
            self.trend_following(data),
            self.momentum(data),
            self.mean_reversion(data),
            self.breakout(data, candles)
        ]

        long_score = sum(
            r.score for r in results
            if r.direction == "LONG"
        )

        short_score = sum(
            abs(r.score) for r in results
            if r.direction == "SHORT"
        )

        if long_score >= 5 and long_score > short_score:
            final_signal = "LONG"

        elif short_score >= 5 and short_score > long_score:
            final_signal = "SHORT"

        else:
            final_signal = "WAIT"

        return {
            "signal": final_signal,
            "long_score": long_score,
            "short_score": short_score,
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
