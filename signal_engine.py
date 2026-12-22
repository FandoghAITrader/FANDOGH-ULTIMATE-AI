
import math


class SignalEngine:
    """
    Strategy integrity and directional analysis.
    Final confirmation is handled by DecisionEngine.
    Educational paper analysis only.
    """

    EXPECTED_STRATEGIES = {
        "TREND_FOLLOWING",
        "MOMENTUM",
        "MEAN_REVERSION",
        "BREAKOUT",
        "VOLUME_CONFIRMATION"
    }

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool) or value is None:
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def wait(status, long_score=0, short_score=0):
        return {
            "signal": "WAIT",
            "long_score": long_score,
            "short_score": short_score,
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

        if not isinstance(strategies, list):
            return self.wait(
                "INVALID_STRATEGY_LIST",
                long_score,
                short_score
            )

        if len(strategies) != len(self.EXPECTED_STRATEGIES):
            return self.wait(
                "INVALID_STRATEGY_COUNT",
                long_score,
                short_score
            )

        names = set()
        calculated_long = 0
        calculated_short = 0
        calculated_long_votes = 0
        calculated_short_votes = 0

        for item in strategies:

            if not isinstance(item, dict):
                return self.wait("INVALID_STRATEGY_ITEM")

            name = item.get("name")
            item_direction = item.get("direction")

            if not isinstance(name, str):
                return self.wait("INVALID_STRATEGY_NAME")

            name = name.strip().upper()

            if not name or name in names:
                return self.wait("DUPLICATE_OR_INVALID_STRATEGY")

            names.add(name)

            if item_direction not in ("LONG", "SHORT", "WAIT"):
                return self.wait("INVALID_STRATEGY_DIRECTION")

            item_values = []

            for key in ("long_score", "short_score"):
                value = item.get(key)

                if not self.valid_number(value):
                    return self.wait("MISSING_DIRECTIONAL_SCORE")

                number = float(value)

                if number < 0 or not number.is_integer():
                    return self.wait("INVALID_DIRECTIONAL_SCORE")

                item_values.append(int(number))

            item_long, item_short = item_values

            expected_direction = (
                "LONG" if item_long > item_short
                else "SHORT" if item_short > item_long
                else "WAIT"
            )

            if item_direction != expected_direction:
                return self.wait("STRATEGY_DIRECTION_MISMATCH")

            calculated_long += item_long
            calculated_short += item_short

            if item_direction == "LONG":
                calculated_long_votes += 1
            elif item_direction == "SHORT":
                calculated_short_votes += 1

        if names != self.EXPECTED_STRATEGIES:
            return self.wait("UNEXPECTED_STRATEGY_NAMES")

        if (
            long_score != calculated_long
            or short_score != calculated_short
            or long_votes != calculated_long_votes
            or short_votes != calculated_short_votes
        ):
            return self.wait(
                "STRATEGY_TOTAL_MISMATCH",
                long_score,
                short_score
            )

        if direction == "WAIT":
            return self.wait(
                "STRATEGY_WAIT",
                long_score,
                short_score
            )

        if direction == "LONG" and long_score <= short_score:
            return self.wait(
                "LONG_DIRECTION_MISMATCH",
                long_score,
                short_score
            )

        if direction == "SHORT" and short_score <= long_score:
            return self.wait(
                "SHORT_DIRECTION_MISMATCH",
                long_score,
                short_score
            )

        return {
            "signal": direction,
            "long_score": long_score,
            "short_score": short_score,
            "score_difference": long_score - short_score,
            "long_votes": long_votes,
            "short_votes": short_votes,
            "strategies": strategies,
            "status": "EDUCATIONAL_ANALYSIS_ONLY",
            "educational_only": True
        }
