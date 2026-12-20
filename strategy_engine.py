
from dataclasses import dataclass, field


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

    def trend_following(self, data):

        score = 0
        reasons = []

        if data["ema20"] > data["ema50"]:
            score += 1
            reasons.append("EMA20 above EMA50")

        if data["ema50"] > data["ema200"]:
            score += 1
            reasons.append("EMA50 above EMA200")

        if data["price"] > data["vwap"]:
            score += 1
            reasons.append("Price above VWAP")

        return self._result("TREND_FOLLOWING", score, reasons)

    def momentum(self, data):

        score = 0
        reasons = []

        if data["rsi"] > 55:
            score += 1
            reasons.append("Positive RSI momentum")

        if data["macd_hist"] > 0:
            score += 1
            reasons.append("Positive MACD histogram")

        if data["stoch_k"] > data["stoch_d"]:
            score += 1
            reasons.append("Positive stochastic crossover")

        return self._result("MOMENTUM", score, reasons)

    def mean_reversion(self, data):

        score = 0
        reasons = []

        if data["price"] < data["bb_lower"]:
            score += 1
            reasons.append("Price below lower Bollinger band")

        if data["rsi"] < 30:
            score += 1
            reasons.append("Oversold RSI")

        return self._result("MEAN_REVERSION", score, reasons)

    def breakout(self, data, candles):

        score = 0
        reasons = []

        if len(candles) < 21:
            return self._result("BREAKOUT", 0, ["Insufficient candles"])

        previous = candles.iloc[-21:-1]

        if data["price"] > previous["high"].max():
            score += 1
            reasons.append("Upside range breakout")

        if data["price"] < previous["low"].min():
            score -= 1
            reasons.append("Downside range breakout")

        return self._result("BREAKOUT", score, reasons)

    def _result(self, name, score, reasons):

        direction = (
            "LONG" if score > 0
            else "SHORT" if score < 0
            else "WAIT"
        )

        return StrategyResult(
            name=name,
            direction=direction,
            score=score,
            reasons=reasons
        )

    def analyze(self, data, candles):

        results = [
            self.trend_following(data),
            self.momentum(data),
            self.mean_reversion(data),
            self.breakout(data, candles)
        ]

        long_score = sum(
            r.score for r in results if r.score > 0
        )

        short_score = sum(
            abs(r.score) for r in results if r.score < 0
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
