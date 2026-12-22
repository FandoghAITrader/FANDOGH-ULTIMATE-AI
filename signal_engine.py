
import math


class SignalEngine:

    MIN_SCORE = 5
    MIN_VOTES = 2
    MIN_SCORE_MARGIN = 1

    @staticmethod
    def valid_number(value):

        if isinstance(value, bool):
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def wait(status):

        return {
            "signal": "WAIT",
            "status": status,
            "educational_only": True
        }

    def analyze(self, indicators, strategy):

        if not isinstance(indicators, dict):
            return self.wait("INVALID_INPUT")

        if not isinstance(strategy, dict):
            return self.wait("INVALID_STRATEGY")

        required = (
            "price", "ema20", "ema50",
            "ema100", "ema200", "rsi", "atr"
        )

        for key in required:

            if key not in indicators:
                return self.wait("MISSING_INDICATOR")

            if not self.valid_number(indicators[key]):
                return self.wait("INVALID_INDICATOR")

        price = float(indicators["price"])
        rsi = float(indicators["rsi"])
        atr = float(indicators["atr"])

        if price <= 0 or atr <= 0:
            return self.wait("INVALID_PRICE_OR_ATR")

        if not 0 <= rsi <= 100:
            return self.wait("INVALID_RSI")

        for key in ("ema20", "ema50", "ema100", "ema200"):

            if float(indicators[key]) <= 0:
                return self.wait("INVALID_EMA")

        direction = strategy.get("signal")

        if direction not in ("LONG", "SHORT", "WAIT"):
            return self.wait("NO_DIRECTION")

        values = {}

        for key in (
            "long_score", "short_score",
            "long_votes", "short_votes"
        ):

            value = strategy.get(key)

            if not self.valid_number(value):
                return self.wait("INVALID_SCORE")

            number = float(value)

            if number < 0 or not number.is_integer():
                return self.wait("INVALID_INTEGER_VALUE")

            values[key] = int(number)

        long_score = values["long_score"]
        short_score = values["short_score"]
        long_votes = values["long_votes"]
        short_votes = values["short_votes"]

        strategies = strategy.get("strategies")

        if not isinstance(strategies, list) or not strategies:
            return self.wait("INVALID_STRATEGY_LIST")

        if long_votes + short_votes > len(strategies):
            return self.wait("INVALID_VOTE_COUNT")

        if direction == "WAIT":
            return self.wait("STRATEGY_WAIT")

        if direction == "LONG":

            if long_score < self.MIN_SCORE:
                return self.wait("INSUFFICIENT_SCORE")

            if long_votes < self.MIN_VOTES:
                return self.wait("INSUFFICIENT_VOTES")

            if long_score - short_score < self.MIN_SCORE_MARGIN:
                return self.wait("INSUFFICIENT_SCORE_MARGIN")

        if direction == "SHORT":

            if short_score < self.MIN_SCORE:
                return self.wait("INSUFFICIENT_SCORE")

            if short_votes < self.MIN_VOTES:
                return self.wait("INSUFFICIENT_VOTES")

            if short_score - long_score < self.MIN_SCORE_MARGIN:
                return self.wait("INSUFFICIENT_SCORE_MARGIN")

        return {
            "signal": direction,
            "long_score": long_score,
            "short_score": short_score,
            "long_votes": long_votes,
            "short_votes": short_votes,
            "strategies": strategies,
            "status": "EDUCATIONAL_ANALYSIS_ONLY",
            "educational_only": True
        }
