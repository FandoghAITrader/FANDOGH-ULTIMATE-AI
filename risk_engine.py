import math


class RiskEngine:

    def __init__(
        self,
        risk_reward_ratios=(1.0, 1.5, 2.0, 3.0),
        atr_multiplier=1.5,
        max_risk_percent=1.0
    ):

        self.ratios = tuple(
            float(r) for r in risk_reward_ratios
        )

        self.atr_multiplier = float(atr_multiplier)
        self.max_risk_percent = float(max_risk_percent)

        if len(self.ratios) != 4:
            raise ValueError("Exactly four ratios required")

        if not all(
            math.isfinite(r) and r > 0
            for r in self.ratios
        ):
            raise ValueError("Invalid risk-reward ratios")

        if tuple(sorted(self.ratios)) != self.ratios:
            raise ValueError("Ratios must be ascending")

        if not math.isfinite(self.atr_multiplier):
            raise ValueError("Invalid ATR multiplier")

        if self.atr_multiplier <= 0:
            raise ValueError("ATR multiplier must be positive")

        if not math.isfinite(self.max_risk_percent):
            raise ValueError("Invalid risk percentage")

        if not 0 < self.max_risk_percent <= 1:
            raise ValueError(
                "Risk percentage must be between 0 and 1"
            )

    def calculate(
        self,
        direction,
        entry,
        atr,
        account_balance=1000
    ):

        if direction not in ("LONG", "SHORT"):
            raise ValueError("Invalid direction")

        values = {
            "entry": entry,
            "atr": atr,
            "account_balance": account_balance
        }

        for name, value in values.items():

            if isinstance(value, bool):
                raise ValueError(f"Invalid {name}")

            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"Invalid {name}")

            if not math.isfinite(number) or number <= 0:
                raise ValueError(f"Invalid {name}")

            values[name] = number

        entry = values["entry"]
        atr = values["atr"]
        account_balance = values["account_balance"]

        risk_distance = atr * self.atr_multiplier

        if not math.isfinite(risk_distance):
            raise ValueError("Invalid risk distance")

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

        calculated_prices = [
            stop_loss,
            *take_profits
        ]

        if not all(
            math.isfinite(price) and price > 0
            for price in calculated_prices
        ):
            raise ValueError(
                "Invalid calculated price levels"
            )

        if direction == "LONG":

            if not stop_loss < entry:
                raise ValueError("Invalid LONG stop loss")

            if not all(
                tp > entry for tp in take_profits
            ):
                raise ValueError("Invalid LONG targets")

        else:

            if not stop_loss > entry:
                raise ValueError("Invalid SHORT stop loss")

            if not all(
                tp < entry for tp in take_profits
            ):
                raise ValueError("Invalid SHORT targets")

        risk_amount = (
            account_balance *
            self.max_risk_percent / 100
        )

        return {
            "direction": direction,
            "entry": round(entry, 4),
            "stop_loss": round(stop_loss, 4),

            "take_profits": [
                round(tp, 4)
                for tp in take_profits
            ],

            "risk_distance": round(risk_distance, 4),

            "risk_reward_ratios": list(self.ratios),

            "account_balance": round(
                account_balance, 2
            ),

            "risk_amount": round(
                risk_amount, 2
            ),

            "risk_percent": self.max_risk_percent,

            "mode": "PAPER_ONLY"
        }
