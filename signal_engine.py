
import math


class SignalEngine:

    @staticmethod
    def valid_number(value):
        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

    def analyze(self, indicators, strategy):

        if not isinstance(indicators, dict):
            return {
                "signal": "WAIT",
                "status": "INVALID_INPUT"
            }

        if not isinstance(strategy, dict):
            return {
                "signal": "WAIT",
                "status": "INVALID_STRATEGY"
            }

        direction = strategy.get("signal")

        long_score = strategy.get("long_score", 0)
        short_score = strategy.get("short_score", 0)
        long_votes = strategy.get("long_votes", 0)
        short_votes = strategy.get("short_votes", 0)

        values = [
            long_score,
            short_score,
            long_votes,
            short_votes
        ]

        if not all(self.valid_number(v) for v in values):
            return {
                "signal": "WAIT",
                "status": "INVALID_SCORE"
            }

        required = [
            "price",
            "ema20",
            "ema50",
            "ema100",
            "ema200",
            "rsi",
            "atr"
        ]

        for key in required:
            if key not in indicators:
                return {
                    "signal": "WAIT",
                    "status": "MISSING_INDICATOR"
                }

            if not self.valid_number(indicators[key]):
                return {
                    "signal": "WAIT",
                    "status": "INVALID_INDICATOR"
                }

        if direction not in ("LONG", "SHORT"):
            return {
                "signal": "WAIT",
                "status": "NO_DIRECTION"
            }

        if direction == "LONG":
            valid = (
                float(long_score) >= 5
                and int(long_votes) >= 2
            )
        else:
            valid = (
                float(short_score) >= 5
                and int(short_votes) >= 2
            )

        if not valid:
            return {
                "signal": "WAIT",
                "status": "INSUFFICIENT_CONFIRMATION"
            }

        return {
            "signal": direction,
            "long_score": float(long_score),
            "short_score": float(short_score),
            "long_votes": int(long_votes),
            "short_votes": int(short_votes),
            "status": "EDUCATIONAL_ANALYSIS_ONLY"
        }
