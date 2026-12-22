
import math


class SignalValidator:
    """
    FANDOGH ULTIMATE AI
    Detailed validation for educational paper analysis.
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

    def __init__(self):
        self.last_errors = []

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool):
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    @classmethod
    def valid_integer(cls, value):
        return (
            cls.valid_number(value)
            and float(value) >= 0
            and float(value).is_integer()
        )

    @staticmethod
    def expected_direction(long_score, short_score):
        if long_score > short_score:
            return "LONG"
        if short_score > long_score:
            return "SHORT"
        return "WAIT"

    def expected_final_signal(
        self,
        long_score,
        short_score,
        long_votes,
        short_votes
    ):
        difference = long_score - short_score

        if (
            long_score >= self.MIN_SCORE
            and long_votes >= self.MIN_VOTES
            and difference >= self.MIN_SCORE_MARGIN
        ):
            return "LONG"

        if (
            short_score >= self.MIN_SCORE
            and short_votes >= self.MIN_VOTES
            and -difference >= self.MIN_SCORE_MARGIN
        ):
            return "SHORT"

        return "WAIT"

    def validate_indicators_detailed(self, indicators):

        errors = []

        if not isinstance(indicators, dict):
            return ["Indicator output is not a dictionary"]

        for key in self.REQUIRED_INDICATORS:

            if key not in indicators:
                errors.append(f"Missing indicator: {key}")

            elif not self.valid_number(indicators[key]):
                errors.append(
                    f"Invalid or non-finite indicator: {key}"
                )

        for key in self.OPTIONAL_INDICATORS:

            if (
                key in indicators
                and indicators[key] is not None
                and not self.valid_number(indicators[key])
            ):
                errors.append(
                    f"Invalid optional indicator: {key}"
                )

        if errors:
            return errors

        price = float(indicators["price"])
        rsi = float(indicators["rsi"])
        atr = float(indicators["atr"])

        if price <= 0:
            errors.append("Price must be positive")

        if atr <= 0:
            errors.append("ATR must be positive")

        if not 0 <= rsi <= 100:
            errors.append(f"RSI out of range: {rsi}")

        for key in (
            "ema20", "ema50", "ema100",
            "ema200", "vwap"
        ):
            if float(indicators[key]) <= 0:
                errors.append(f"{key} must be positive")

        for key in ("stoch_k", "stoch_d"):
            value = float(indicators[key])

            if not 0 <= value <= 100:
                errors.append(
                    f"{key} out of range: {value}"
                )

        lower = float(indicators["bb_lower"])
        middle = float(indicators["bb_middle"])
        upper = float(indicators["bb_upper"])

        if not 0 < lower <= middle <= upper:
            errors.append(
                "Invalid Bollinger Bands ordering"
            )

        for key in ("adx", "plus_di", "minus_di"):

            value = indicators.get(key)

            if value is not None:
                if (
                    self.valid_number(value)
                    and not 0 <= float(value) <= 100
                ):
                    errors.append(
                        f"{key} out of range: {value}"
                    )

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
            errors.append(
                "MACD histogram mismatch: "
                f"received={macd_hist}, "
                f"expected={expected_hist}"
            )

        return errors

    def validate_strategy_detailed(self, strategy):

        errors = []

        if not isinstance(strategy, dict):
            return ["Strategy output is not a dictionary"]

        for key in self.REQUIRED_STRATEGY:
            if key not in strategy:
                errors.append(
                    f"Missing strategy field: {key}"
                )

        if errors:
            return errors

        direction = strategy["signal"]

        if direction not in ("LONG", "SHORT", "WAIT"):
            errors.append(
                f"Invalid strategy signal: {direction}"
            )

        numeric_fields = (
            "long_score", "short_score",
            "long_votes", "short_votes"
        )

        for key in numeric_fields:
            if not self.valid_integer(strategy[key]):
                errors.append(
                    f"{key} must be a non-negative integer"
                )

        strategies = strategy["strategies"]

        if not isinstance(strategies, list):
            errors.append("Strategies must be a list")
            return errors

        if len(strategies) != len(self.EXPECTED_STRATEGIES):
            errors.append(
                "Unexpected number of strategy results"
            )

        if errors:
            return errors

        long_score = int(strategy["long_score"])
        short_score = int(strategy["short_score"])
        long_votes = int(strategy["long_votes"])
        short_votes = int(strategy["short_votes"])

        names = set()

        total_long = 0
        total_short = 0
        total_long_votes = 0
        total_short_votes = 0

        for index, item in enumerate(strategies):

            prefix = f"Strategy {index + 1}"

            if not isinstance(item, dict):
                errors.append(
                    f"{prefix} is not a dictionary"
                )
                continue

            required = (
                "name", "direction",
                "long_score", "short_score"
            )

            missing = [
                key for key in required
                if key not in item
            ]

            if missing:
                errors.append(
                    f"{prefix} missing: {', '.join(missing)}"
                )
                continue

            name = item["name"]
            item_direction = item["direction"]

            if name not in self.EXPECTED_STRATEGIES:
                errors.append(
                    f"Unexpected strategy name: {name}"
                )
                continue

            if name in names:
                errors.append(
                    f"Duplicate strategy: {name}"
                )
                continue

            names.add(name)

            if item_direction not in (
                "LONG", "SHORT", "WAIT"
            ):
                errors.append(
                    f"{name}: invalid direction"
                )
                continue

            item_long = item["long_score"]
            item_short = item["short_score"]

            if not self.valid_integer(item_long):
                errors.append(
                    f"{name}: invalid long_score"
                )
                continue

            if not self.valid_integer(item_short):
                errors.append(
                    f"{name}: invalid short_score"
                )
                continue

            item_long = int(item_long)
            item_short = int(item_short)

            expected = self.expected_direction(
                item_long,
                item_short
            )

            if item_direction != expected:
                errors.append(
                    f"{name}: direction conflicts with scores"
                )

            total_long += item_long
            total_short += item_short

            if item_direction == "LONG":
                total_long_votes += 1

            elif item_direction == "SHORT":
                total_short_votes += 1

        missing_names = (
            self.EXPECTED_STRATEGIES - names
        )

        if missing_names:
            errors.append(
                "Missing strategies: "
                + ", ".join(sorted(missing_names))
            )

        if total_long != long_score:
            errors.append(
                f"Long score mismatch: "
                f"{total_long} != {long_score}"
            )

        if total_short != short_score:
            errors.append(
                f"Short score mismatch: "
                f"{total_short} != {short_score}"
            )

        if total_long_votes != long_votes:
            errors.append(
                f"Long vote mismatch: "
                f"{total_long_votes} != {long_votes}"
            )

        if total_short_votes != short_votes:
            errors.append(
                f"Short vote mismatch: "
                f"{total_short_votes} != {short_votes}"
            )

        # IMPORTANT:
        # WAIT is valid whenever signal thresholds
        # are not fully satisfied.
        expected_final = self.expected_final_signal(
            long_score,
            short_score,
            long_votes,
            short_votes
        )

        if direction != expected_final:
            errors.append(
                f"Final signal mismatch: "
                f"received={direction}, "
                f"expected={expected_final}"
            )

        return errors

    def validate_with_reasons(
        self,
        market,
        indicators,
        strategy
    ):

        errors = []

        if not isinstance(market, str) or not market.strip():
            errors.append("Invalid market symbol")

        errors.extend(
            self.validate_indicators_detailed(indicators)
        )

        errors.extend(
            self.validate_strategy_detailed(strategy)
        )

        self.last_errors = errors

        return not errors, list(errors)

    def validate_indicators(self, indicators):
        return not self.validate_indicators_detailed(
            indicators
        )

    def validate_strategy(self, strategy):
        return not self.validate_strategy_detailed(
            strategy
        )

    def validate(self, market, indicators, strategy):

        valid, _ = self.validate_with_reasons(
            market,
            indicators,
            strategy
        )

        return valid
