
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
            "ema200",
            "atr",
            "macd",
            "macd_signal",
            "macd_hist",
            "bb_upper",
            "bb_middle",
            "bb_lower",
            "stoch_k",
            "stoch_d",
            "vwap"
        ]

        for key in required_indicators:
            if key not in indicators:
                return False

            if not self.valid_number(indicators[key]):
                return False

        price = float(indicators["price"])
        rsi = float(indicators["rsi"])
        atr = float(indicators["atr"])

        if price <= 0 or atr <= 0:
            return False

        if not 0 <= rsi <= 100:
            return False

        if not 0 <= float(indicators["stoch_k"]) <= 100:
            return False

        if not 0 <= float(indicators["stoch_d"]) <= 100:
            return False

        if not (
            float(indicators["bb_lower"])
            <= float(indicators["bb_middle"])
            <= float(indicators["bb_upper"])
        ):
            return False

        if any(
            float(indicators[key]) <= 0
            for key in (
                "ema20", "ema50", "ema100",
                "ema200", "vwap"
            )
        ):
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

        if not isinstance(strategy["strategies"], list):
            return False

        if strategy["long_votes"] > len(strategy["strategies"]):
            return False

        if strategy["short_votes"] > len(strategy["strategies"]):
            return False

        return True
