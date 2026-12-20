
import math


class RiskEngine:

    def __init__(
        self,
        risk_reward_ratios=(1.0, 1.5, 2.0, 3.0),
        atr_multiplier=1.5,
        max_risk_percent=1.0
    ):
        self.ratios = tuple(risk_reward_ratios)
        self.atr_multiplier = float(atr_multiplier)
        self.max_risk_percent = float(max_risk_percent)

        if len(self.ratios) != 4:
            raise ValueError("Exactly four risk-reward ratios required")

        if any(
            not math.isfinite(float(r)) or float(r) <= 0
            for r in self.ratios
        ):
            raise ValueError("Invalid risk-reward ratios")

        if not math.isfinite(self.atr_multiplier) or self.atr_multiplier <= 0:
            raise ValueError("Invalid ATR multiplier")

        if not math.isfinite(self.max_risk_percent):
            raise ValueError("Invalid risk percentage")

        if not 0 < self.max_risk_percent <= 1:
            raise ValueError("Risk percentage must be between 0 and 1")

    def calculate(
        self,
        direction,
        entry,
        atr,
        account_balance=1000
    ):

        if direction not in ("LONG", "SHORT"):
            raise ValueError("Direction must be LONG or SHORT")

        values = {
            "entry": entry,
            "atr": atr,
            "account_balance": account_balance
        }

        for name, value in values.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"Invalid {name}")

        entry = float(entry)
        atr = float(atr)
        account_balance = float(account_balance)

        risk_distance = atr * self.atr_multiplier

        if direction == "LONG":
            stop_loss = entry - risk_distance

            take_profits = [
                entry + risk_distance * ratio
                for ratio in self.ratios
            ]

        else:
            stop_loss = entry + risk_distance

            take_profits = [
                entry - risk_distance * ratio
                for ratio in self.ratios
            ]

        if stop_loss <= 0:
            raise ValueError("Invalid stop loss")

        if any(tp <= 0 for tp in take_profits):
            raise ValueError("Invalid take-profit price")

        if not all(
            math.isfinite(value)
            for value in [stop_loss, *take_profits]
        ):
            raise ValueError("Non-finite risk calculation")

        return {
            "direction": direction,
            "entry": round(entry, 4),
            "stop_loss": round(stop_loss, 4),
            "take_profits": [
                round(tp, 4) for tp in take_profits
            ],
            "risk_distance": round(risk_distance, 4),
            "risk_reward_ratios": list(self.ratios),
            "account_balance": account_balance,
            "risk_amount": round(
                account_balance * self.max_risk_percent / 100, 2
            ),
            "risk_percent": self.max_risk_percent,
            "mode": "PAPER_ONLY"
        }
