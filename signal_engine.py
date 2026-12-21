
import math


class SignalEngine:

    def __init__(self):
        self.risk_reward = [1.0, 2.0, 3.0]
        self.atr_multiplier = 1.5

    @staticmethod
    def _get_value(obj, key, default=None):
        if isinstance(obj, dict):
            return obj.get(key, default)
        return getattr(obj, key, default)

    @staticmethod
    def _valid_number(value):
        try:
            number = float(value)
            return math.isfinite(number)
        except (TypeError, ValueError):
            return False

    def generate_signal(self, market, price, indicators, strategy):

        if not self._valid_number(price) or float(price) <= 0:
            return None

        if not isinstance(indicators, dict):
            return None

        # Read strategy-engine result
        strategy_signal = self._get_value(
            strategy, "signal"
        )

        if strategy_signal is None:
            strategy_signal = self._get_value(
                strategy, "direction"
            )

        if strategy_signal not in ("LONG", "SHORT"):
            return None

        score = self._get_value(strategy, "score")
        votes = self._get_value(strategy, "votes")

        if not self._valid_number(score) or float(score) < 5:
            return None

        if isinstance(votes, (list, tuple, set)):
            vote_count = len(votes)
        elif self._valid_number(votes):
            vote_count = int(votes)
        else:
            return None

        if vote_count < 2:
            return None

        # Validate indicators
        required = [
            "ema20", "ema50", "ema100",
            "ema200", "rsi", "atr"
        ]

        for key in required:
            if key not in indicators:
                return None
            if not self._valid_number(indicators[key]):
                return None

        ema20 = float(indicators["ema20"])
        ema50 = float(indicators["ema50"])
        ema100 = float(indicators["ema100"])
        ema200 = float(indicators["ema200"])
        rsi = float(indicators["rsi"])
        atr = float(indicators["atr"])
        entry = float(price)

        if min(ema20, ema50, ema100, ema200, atr) <= 0:
            return None

        if not 0 <= rsi <= 100:
            return None

        direction = strategy_signal
        reasons = []

        # Trend confirmation
        if direction == "LONG":
            if not (ema20 > ema50 > ema100 > ema200):
                return None
            if rsi < 52:
                return None

            reasons.extend([
                "روند صعودی تأیید شد",
                "مومنتوم صعودی تأیید شد"
            ])

        elif direction == "SHORT":
            if not (ema20 < ema50 < ema100 < ema200):
                return None
            if rsi > 48:
                return None

            reasons.extend([
                "روند نزولی تأیید شد",
                "مومنتوم نزولی تأیید شد"
            ])

        # Simulated risk levels only
        stop_distance = atr * self.atr_multiplier

        if direction == "LONG":
            stop_loss = entry - stop_distance
            take_profits = [
                entry + stop_distance * ratio
                for ratio in self.risk_reward
            ]
        else:
            stop_loss = entry + stop_distance
            take_profits = [
                entry - stop_distance * ratio
                for ratio in self.risk_reward
            ]

        if stop_loss <= 0 or any(tp <= 0 for tp in take_profits):
            return None

        strategy_name = self._get_value(
            strategy, "strategy", "Combined strategy"
        )

        return {
            "market": str(market),
            "signal": direction,
            "entry": round(entry, 4),
            "stop_loss": round(stop_loss, 4),
            "tp1": round(take_profits[0], 4),
            "tp2": round(take_profits[1], 4),
            "tp3": round(take_profits[2], 4),
            "strategy": str(strategy_name),
            "score": float(score),
            "votes": vote_count,
            "reasons": reasons,
            "status": "PAPER ONLY"
        }
