
import math


class SignalValidator:

    @staticmethod
    def valid_number(value):
        if isinstance(value, bool):
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    def validate(self, market, indicators, strategy):

        if not isinstance(market, str) or not market.strip():
            return False

        if not isinstance(indicators, dict):
            return False

        if not isinstance(strategy, dict):
            return False

        required_indicators = [
            "price",
            "rsi",
            "ema20",
            "ema50",
            "ema100",
            "ema200"
        ]

        for key in required_indicators:
            if key not in indicators:
                return False

            if not self.valid_number(indicators[key]):
                return False

        if float(indicators["price"]) <= 0:
            return False

        if not 0 <= float(indicators["rsi"]) <= 100:
            return False

        required_strategy = [
            "signal",
            "long_score",
            "short_score",
            "long_votes",
            "short_votes",
            "strategies"
        ]

        for key in required_strategy:
            if key not in strategy:
                return False

        if strategy["signal"] not in ("LONG", "SHORT", "WAIT"):
            return False

        for key in ("long_score", "short_score",
                    "long_votes", "short_votes"):

            if not self.valid_number(strategy[key]):
                return False

            if float(strategy[key]) < 0:
                return False

        if not isinstance(strategy["strategies"], list):
            return False

        return True
