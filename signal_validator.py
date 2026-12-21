
import math


class SignalValidator:
    """
    FANDOGH ULTIMATE AI
    Advanced educational signal validation.
    PAPER ANALYSIS ONLY.
    """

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

    def validate(self, market, indicators, strategy):

        if not isinstance(market, str) or not market.strip():
            return False

        if not isinstance(indicators, dict):
            return False

        if not isinstance(strategy, dict):
            return False

        # Required indicator validation
        for key in self.REQUIRED_INDICATORS:
            if key not in indicators:
                return False

            if not self.valid_number(indicators[key]):
                return False

        # Optional indicator validation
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

        # Stochastic validation
        for key in ("stoch_k", "stoch_d"):
            value = float(indicators[key])
            if not 0 <= value <= 100:
                return False

        # Bollinger Bands validation
        lower = float(indicators["bb_lower"])
        middle = float(indicators["bb_middle"])
        upper = float(indicators["bb_upper"])

        if not lower <= middle <= upper:
            return False

        # Positive price-based indicators
        for key in (
            "ema20", "ema50", "ema100",
            "ema200", "vwap"
        ):
            if float(indicators[key]) <= 0:
                return False

        # ADX and directional indicator validation
        adx = self.number(indicators, "adx")

        if adx is not None and not 0 <= adx <= 100:
            return False

        for key in ("plus_di", "minus_di"):
            value = self.number(indicators, key)

            if value is not None and not 0 <= value <= 100:
                return False

        # MACD histogram consistency
        macd = float(indicators["macd"])
        macd_signal = float(indicators["macd_signal"])
        macd_hist = float(indicators["macd_hist"])

        tolerance = max(0.000001, abs(macd) * 0.0001)

        if abs((macd - macd_signal) - macd_hist) > tolerance:
            return False

        # Strategy validation
        for key in self.REQUIRED_STRATEGY:
            if key not in strategy:
                return False

        if strategy["signal"] not in ("LONG", "SHORT", "WAIT"):
            return False

        for key in ("long_score", "short_score"):
            if not self.valid_number(strategy[key]):
                return False

            if float(strategy[key]) < 0:
                return False

        for key in ("long_votes", "short_votes"):
            if not self.valid_number(strategy[key]):
                return False

            value = float(strategy[key])

            if value < 0 or not value.is_integer():
                return False

        strategies = strategy["strategies"]

        if not isinstance(strategies, list):
            return False

        long_votes = int(float(strategy["long_votes"]))
        short_votes = int(float(strategy["short_votes"]))

        if long_votes + short_votes > len(strategies):
            return False

        # Strategy signal consistency
        long_score = float(strategy["long_score"])
        short_score = float(strategy["short_score"])

        if strategy["signal"] == "LONG" and long_score <= short_score:
            return False

        if strategy["signal"] == "SHORT" and short_score <= long_score:
            return False

        if strategy["signal"] == "WAIT":
            if long_score > short_score and long_votes == 0:
                return False

            if short_score > long_score and short_votes == 0:
                return False

        return True
