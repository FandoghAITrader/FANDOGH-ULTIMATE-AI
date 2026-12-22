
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
    long_score: float = 0.0
    short_score: float = 0.0
    reasons: list = field(default_factory=list)


class StrategyEngine:

    REQUIRED = [
        "price", "ema20", "ema50", "ema200",
        "rsi", "macd_hist", "stoch_k",
        "stoch_d", "bb_upper", "bb_lower",
        "vwap", "atr"
    ]

    CANDLE_COLUMNS = [
        "open", "high", "low", "close", "volume"
    ]

    MIN_SCORE = 5
    MIN_SCORE_MARGIN = 2
    MIN_VOTES = 2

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

        # Copy to avoid modifying caller's dictionary.
        data = dict(data)

        for key in self.REQUIRED:
            if key not in data:
                raise ValueError(f"Missing indicator: {key}")

            data[key] = self.number(data[key])

        if data["price"] <= 0 or data["atr"] <= 0:
            raise ValueError("Invalid price or ATR")

        for key in ["ema20", "ema50", "ema200", "vwap"]:
            if data[key] <= 0:
                raise ValueError(f"Invalid {key}")

        if not 0 <= data["rsi"] <= 100:
            raise ValueError("Invalid RSI")

        for key in ["stoch_k", "stoch_d"]:
            if not 0 <= data[key] <= 100:
                raise ValueError(f"Invalid {key}")

        if data["bb_lower"] > data["bb_upper"]:
            raise ValueError("Invalid Bollinger bands")

        if not isinstance(candles, pd.DataFrame):
            raise ValueError("Invalid candles")

        if len(candles) < 21:
            raise ValueError("Insufficient candles")

        # Work on a copy; do not mutate the original DataFrame.
        candles = candles.copy()

        for column in self.CANDLE_COLUMNS:
            if column not in candles.columns:
                raise ValueError(f"Missing candle field: {column}")

            candles[column] = pd.to_numeric(
                candles[column], errors="coerce"
            )

        recent = candles[self.CANDLE_COLUMNS].tail(21)

        if recent.isna().any().any():
            raise ValueError("Invalid candle values")

        values = recent.to_numpy().flatten()

        if not all(math.isfinite(float(x)) for x in values):
            raise ValueError("Non-finite candle values")

        if (recent["high"] < recent["low"]).any():
            raise ValueError("Invalid candle high/low")

        if (
            recent["high"]
            < recent[["open", "close"]].max(axis=1)
        ).any():
            raise ValueError("Candle high inconsistent with OHLC")

        if (
            recent["low"]
            > recent[["open", "close"]].min(axis=1)
        ).any():
            raise ValueError("Candle low inconsistent with OHLC")

        if (recent["volume"] < 0).any():
            raise ValueError("Negative volume")

        return True

    def _result(self, name, long_score, short_score, reasons):

        long_score = float(long_score)
        short_score = float(short_score)

        if long_score > short_score:
            direction = "LONG"
            score = long_score

        elif short_score > long_score:
            direction = "SHORT"
            score = -short_score

        else:
            direction = "WAIT"
            score = 0.0

        reasons.append(
            f"Score breakdown: LONG {long_score} | SHORT {short_score}"
        )

        return StrategyResult(
            name=name,
            direction=direction,
            score=score,
            long_score=long_score,
            short_score=short_score,
            reasons=reasons
        )

    def trend_following(self, data):

        long_score = 0
        short_score = 0
        reasons = []

        if data["ema20"] > data["ema50"]:
            long_score += 1
            reasons.append("BULLISH: EMA20 above EMA50 (+1)")

        elif data["ema20"] < data["ema50"]:
            short_score += 1
            reasons.append("BEARISH: EMA20 below EMA50 (+1)")

        if data["ema50"] > data["ema200"]:
            long_score += 2
            reasons.append("BULLISH: EMA50 above EMA200 (+2)")

        elif data["ema50"] < data["ema200"]:
            short_score += 2
            reasons.append("BEARISH: EMA50 below EMA200 (+2)")

        if data["price"] > data["vwap"]:
            long_score += 1
            reasons.append("BULLISH: Price above VWAP (+1)")

        elif data["price"] < data["vwap"]:
            short_score += 1
            reasons.append("BEARISH: Price below VWAP (+1)")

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
            reasons.append("BULLISH: Positive RSI momentum (+1)")

        elif 25 < data["rsi"] < 45:
            short_score += 1
            reasons.append("BEARISH: Negative RSI momentum (+1)")

        if data["macd_hist"] > 0:
            long_score += 1
            reasons.append("BULLISH: Positive MACD histogram (+1)")

        elif data["macd_hist"] < 0:
            short_score += 1
            reasons.append("BEARISH: Negative MACD histogram (+1)")

        if data["stoch_k"] > data["stoch_d"]:
            long_score += 1
            reasons.append("BULLISH: Stochastic momentum (+1)")

        elif data["stoch_k"] < data["stoch_d"]:
            short_score += 1
            reasons.append("BEARISH: Stochastic momentum (+1)")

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
            reasons.append(
                "BULLISH: Oversold statistical condition (+2)"
            )

        elif (
            data["price"] > data["bb_upper"]
            and data["rsi"] > 70
        ):
            short_score += 2
            reasons.append(
                "BEARISH: Overbought statistical condition (+2)"
            )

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
            reasons.append(
                "BULLISH: Price above previous range (+2)"
            )

        elif price < previous_low:
            short_score += 2
            reasons.append(
                "BEARISH: Price below previous range (+2)"
            )

        else:
            reasons.append(
                "NEUTRAL: Price remains inside previous range"
            )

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
                reasons.append(
                    "BULLISH: Positive candle direction (+1)"
                )

            elif float(recent["close"]) < float(recent["open"]):
                short_score += 1
                reasons.append(
                    "BEARISH: Negative candle direction (+1)"
                )

            else:
                reasons.append("NEUTRAL: Candle has no direction")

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

        data = dict(data)
        candles = candles.copy()

        for key in self.REQUIRED:
            data[key] = self.number(data[key])

        for column in self.CANDLE_COLUMNS:
            candles[column] = pd.to_numeric(
                candles[column], errors="coerce"
            )

        results = [
            self.trend_following(data),
            self.momentum(data),
            self.mean_reversion(data),
            self.breakout(data, candles),
            self.volume_confirmation(candles)
        ]

        # Preserve evidence from BOTH directions.
        long_score = sum(r.long_score for r in results)
        short_score = sum(r.short_score for r in results)

        # Votes count only the winning direction of each strategy.
        long_votes = sum(
            1 for r in results if r.direction == "LONG"
        )

        short_votes = sum(
            1 for r in results if r.direction == "SHORT"
        )

        score_difference = long_score - short_score

        if (
            long_score >= self.MIN_SCORE
            and score_difference >= self.MIN_SCORE_MARGIN
            and long_votes >= self.MIN_VOTES
        ):
            final_signal = "LONG"

        elif (
            short_score >= self.MIN_SCORE
            and -score_difference >= self.MIN_SCORE_MARGIN
            and short_votes >= self.MIN_VOTES
        ):
            final_signal = "SHORT"

        else:
            final_signal = "WAIT"

        return {
            "signal": final_signal,
            "long_score": int(long_score),
            "short_score": int(short_score),
            "score_difference": int(score_difference),
            "long_votes": int(long_votes),
            "short_votes": int(short_votes),
            "strategies": [
                {
                    "name": r.name,
                    "direction": r.direction,
                    "score": r.score,
                    "long_score": r.long_score,
                    "short_score": r.short_score,
                    "reasons": r.reasons
                }
                for r in results
            ]
        }
