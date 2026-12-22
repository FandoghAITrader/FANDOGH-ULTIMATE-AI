
import math


class SignalValidator:
    """
    FANDOGH ULTIMATE AI
    Strict validation for strategy and indicator outputs.
    PAPER ANALYSIS ONLY.
    """

    MIN_SCORE = 5
    MIN_VOTES = 2
    MIN_SCORE_MARGIN = 2

    EXPECTED_STRATEGIES = {
        "TREND_FOLLOWING",
        "MOMENTUM",
        "MEAN_REVERSION",
        "BREAKOUT",
        "VOLUME_CONFIRMATION",
    }

    REQUIRED_INDICATORS = (
        "price", "rsi",
        "ema20", "ema50", "ema100", "ema200",
        "atr", "macd", "macd_signal", "macd_hist",
        "bb_upper", "bb_middle", "bb_lower",
        "stoch_k", "stoch_d", "vwap"
    )

    OPTIONAL_INDICATORS = (
        "adx", "plus_di", "minus_di",
        "cci", "roc", "obv"
    )

    REQUIRED_STRATEGY = (
        "signal", "long_score", "short_score",
        "long_votes", "short_votes", "strategies"
    )

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool):
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @staticmethod
    def valid_integer(value):
        if not SignalValidator.valid_number(value):
            return False

        number = float(value)
        return number >= 0 and number.is_integer()

    @staticmethod
    def number(data, key, default=None):
        value = data.get(key, default)

        if not SignalValidator.valid_number(value):
            return default

        return float(value)

    @staticmethod
    def expected_direction(long_score, short_score):
        if long_score > short_score:
            return "LONG"

        if short_score > long_score:
            return "SHORT"

        return "WAIT"

    def validate_indicators(self, indicators):

        if not isinstance(indicators, dict):
            return False

        for key in self.REQUIRED_INDICATORS:
            if key not in indicators:
                return False

            if not self.valid_number(indicators[key]):
                return False

        for key in self.OPTIONAL_INDICATORS:
            if key in indicators and indicators[key] is not None:
                if not self.valid_number(indicators[key]):
                    return False

        price = float(indicators["price"])
        rsi = float(indicators["rsi"])
        atr = float(indicators["atr"])

        if price <= 0 or atr <= 0:
            return False

        if not 0 <= rsi <= 100:
            return False

        for key in (
            "ema20", "ema50", "ema100",
            "ema200", "vwap"
        ):
            if float(indicators[key]) <= 0:
                return False

        for key in ("stoch_k", "stoch_d"):
            value = float(indicators[key])

            if not 0 <= value <= 100:
                return False

        lower = float(indicators["bb_lower"])
        middle = float(indicators["bb_middle"])
        upper = float(indicators["bb_upper"])

        if lower <= 0:
            return False

        if not lower <= middle <= upper:
            return False

        adx = self.number(indicators, "adx")

        if adx is not None and not 0 <= adx <= 100:
            return False

        for key in ("plus_di", "minus_di"):
            value = self.number(indicators, key)

            if value is not None and not 0 <= value <= 100:
                return False

        macd = float(indicators["macd"])
        macd_signal = float(indicators["macd_signal"])
        macd_hist = float(indicators["macd_hist"])

        expected_hist = macd - macd_signal

        tolerance = max(
            0.000001,
            abs(macd) * 0.001,
            abs(macd_signal) * 0.001
        )

        if abs(expected_hist - macd_hist) > tolerance:
            return False

        return True

    def validate_strategy(self, strategy):

        if not isinstance(strategy, dict):
            return False

        for key in self.REQUIRED_STRATEGY:
            if key not in strategy:
                return False

        direction = strategy["signal"]

        if direction not in ("LONG", "SHORT", "WAIT"):
            return False

        for key in ("long_score", "short_score"):
            if not self.valid_integer(strategy[key]):
                return False

        for key in ("long_votes", "short_votes"):
            if not self.valid_integer(strategy[key]):
                return False

        long_score = int(strategy["long_score"])
        short_score = int(strategy["short_score"])
        long_votes = int(strategy["long_votes"])
        short_votes = int(strategy["short_votes"])

        strategies = strategy["strategies"]

        if not isinstance(strategies, list):
            return False

        if len(strategies) != len(self.EXPECTED_STRATEGIES):
            return False

        names = set()
        calculated_long_score = 0
        calculated_short_score = 0
        calculated_long_votes = 0
        calculated_short_votes = 0

        for item in strategies:

            if not isinstance(item, dict):
                return False

            required = (
                "name", "direction",
                "long_score", "short_score"
            )

            for key in required:
                if key not in item:
                    return False

            name = item["name"]
            item_direction = item["direction"]

            if not isinstance(name, str):
                return False

            if name not in self.EXPECTED_STRATEGIES:
                return False

            if name in names:
                return False

            names.add(name)

            if item_direction not in ("LONG", "SHORT", "WAIT"):
                return False

            if not self.valid_integer(item["long_score"]):
                return False

            if not self.valid_integer(item["short_score"]):
                return False

            item_long = int(item["long_score"])
            item_short = int(item["short_score"])

            expected = self.expected_direction(
                item_long,
                item_short
            )

            if item_direction != expected:
                return False

            calculated_long_score += item_long
            calculated_short_score += item_short

            if item_direction == "LONG":
                calculated_long_votes += 1

            elif item_direction == "SHORT":
                calculated_short_votes += 1

        if names != self.EXPECTED_STRATEGIES:
            return False

        # Verify aggregate scores and votes.
        if calculated_long_score != long_score:
            return False

        if calculated_short_score != short_score:
            return False

        if calculated_long_votes != long_votes:
            return False

        if calculated_short_votes != short_votes:
            return False

        # Verify final strategy direction.
        expected_final = self.expected_direction(
            long_score,
            short_score
        )

        if direction != expected_final:
            return False

        if direction == "LONG":

            if long_score < self.MIN_SCORE:
                return False

            if long_votes < self.MIN_VOTES:
                return False

            if long_score - short_score < self.MIN_SCORE_MARGIN:
                return False

        elif direction == "SHORT":

            if short_score < self.MIN_SCORE:
                return False

            if short_votes < self.MIN_VOTES:
                return False

            if short_score - long_score < self.MIN_SCORE_MARGIN:
                return False

        return True

    def validate(self, market, indicators, strategy):

        if not isinstance(market, str) or not market.strip():
            return False

        if not self.validate_indicators(indicators):
            return False

        if not self.validate_strategy(strategy):
            return False

        return True
