
import math


class SignalValidator:
    """
    FANDOGH ULTIMATE AI
    Advanced signal validation.
    PAPER ANALYSIS ONLY.
    """

    MIN_SCORE = 5
    MIN_VOTES = 2
    MIN_SCORE_MARGIN = 1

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
    def number(data, key, default=None):
        value = data.get(key, default)

        if not SignalValidator.valid_number(value):
            return default

        return float(value)

    @staticmethod
    def valid_integer(value):
        if not SignalValidator.valid_number(value):
            return False

        number = float(value)

        return number >= 0 and number.is_integer()

    def validate(self, market, indicators, strategy):

        # Basic input validation
        if not isinstance(market, str) or not market.strip():
            return False

        if not isinstance(indicators, dict):
            return False

        if not isinstance(strategy, dict):
            return False

        # Required indicators
        for key in self.REQUIRED_INDICATORS:

            if key not in indicators:
                return False

            if not self.valid_number(indicators[key]):
                return False

        # Optional indicators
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

        # EMA validation
        for key in (
            "ema20", "ema50", "ema100",
            "ema200", "vwap"
        ):

            if float(indicators[key]) <= 0:
                return False

        # Stochastic validation
        for key in ("stoch_k", "stoch_d"):

            value = float(indicators[key])

            if not 0 <= value <= 100:
                return False

        # Bollinger Bands validation
        lower = float(indicators["bb_lower"])
        middle = float(indicators["bb_middle"])
        upper = float(indicators["bb_upper"])

        if lower <= 0:
            return False

        if not lower <= middle <= upper:
            return False

        # ADX validation
        adx = self.number(indicators, "adx")

        if adx is not None and not 0 <= adx <= 100:
            return False

        # Directional indicators
        for key in ("plus_di", "minus_di"):

            value = self.number(indicators, key)

            if value is not None and not 0 <= value <= 100:
                return False

        # MACD consistency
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

        # Strategy required fields
        for key in self.REQUIRED_STRATEGY:

            if key not in strategy:
                return False

        direction = strategy["signal"]

        if direction not in ("LONG", "SHORT", "WAIT"):
            return False

        # Score validation
        for key in ("long_score", "short_score"):

            if not self.valid_integer(strategy[key]):
                return False

        # Vote validation
        for key in ("long_votes", "short_votes"):

            if not self.valid_integer(strategy[key]):
                return False

        long_score = int(strategy["long_score"])
        short_score = int(strategy["short_score"])

        long_votes = int(strategy["long_votes"])
        short_votes = int(strategy["short_votes"])

        # Strategy list validation
        strategies = strategy["strategies"]

        if not isinstance(strategies, list):
            return False

        if len(strategies) == 0:
            return False

        if long_votes + short_votes > len(strategies):
            return False

        # LONG validation
        if direction == "LONG":

            if long_score < self.MIN_SCORE:
                return False

            if long_votes < self.MIN_VOTES:
                return False

            if long_score - short_score < self.MIN_SCORE_MARGIN:
                return False

        # SHORT validation
        elif direction == "SHORT":

            if short_score < self.MIN_SCORE:
                return False

            if short_votes < self.MIN_VOTES:
                return False

            if short_score - long_score < self.MIN_SCORE_MARGIN:
                return False

        # WAIT is always acceptable as a safe decision
        return True
