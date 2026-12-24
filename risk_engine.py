import math


class RiskEngine:

    def __init__(
        self,
        risk_reward_ratios=(1.5, 2.0, 3.0),
        atr_multiplier=1.5,
        max_risk_percent=1.0,
        price_precision=4
    ):

        self.ratios = tuple(
            float(r) for r in risk_reward_ratios
        )

        self.atr_multiplier = float(atr_multiplier)
        self.max_risk_percent = float(max_risk_percent)
        self.price_precision = price_precision

        if len(self.ratios) != 3:
            raise ValueError("Exactly three targets required")

        if not all(
            math.isfinite(r) and r > 0
            for r in self.ratios
        ):
            raise ValueError("Invalid risk-reward ratios")

        if any(
            left >= right
            for left, right in zip(
                self.ratios, self.ratios[1:]
            )
        ):
            raise ValueError("Ratios must be strictly ascending")

        if not math.isfinite(self.atr_multiplier):
            raise ValueError("Invalid ATR multiplier")

        if self.atr_multiplier <= 0:
            raise ValueError("ATR multiplier must be positive")

        if not math.isfinite(self.max_risk_percent):
            raise ValueError("Invalid risk percentage")

        if not 0 < self.max_risk_percent <= 1:
            raise ValueError("Risk must be between 0 and 1 percent")

        if (
            isinstance(price_precision, bool)
            or not isinstance(price_precision, int)
            or not 0 <= price_precision <= 10
        ):
            raise ValueError("Invalid price precision")

    @staticmethod
    def valid_number(value):

        if isinstance(value, bool):
            return False

        try:
            return math.isfinite(float(value))
        except (TypeError, ValueError, OverflowError):
            return False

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

            if not self.valid_number(value):
                raise ValueError(f"Invalid {name}")

            number = float(value)

            if number <= 0:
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

        levels = [stop_loss, *take_profits]

        if not all(
            math.isfinite(level) and level > 0
            for level in levels
        ):
            raise ValueError("Invalid calculated price levels")

        # Validate price direction
        if direction == "LONG":

            if not stop_loss < entry:
                raise ValueError("Invalid LONG stop loss")

            if not all(tp > entry for tp in take_profits):
                raise ValueError("Invalid LONG targets")

        else:

            if not stop_loss > entry:
                raise ValueError("Invalid SHORT stop loss")

            if not all(tp < entry for tp in take_profits):
                raise ValueError("Invalid SHORT targets")

        # Round price levels
        stop_loss = round(
            stop_loss,
            self.price_precision
        )

        take_profits = [
            round(tp, self.price_precision)
            for tp in take_profits
        ]

        # Validate rounded prices
        if direction == "LONG":

            if not 0 < stop_loss < entry:
                raise ValueError("Invalid rounded stop loss")

            if not all(
                tp > entry for tp in take_profits
            ):
                raise ValueError("Invalid rounded targets")

        else:

            if not stop_loss > entry:
                raise ValueError("Invalid rounded stop loss")

            if not all(
                0 < tp < entry for tp in take_profits
            ):
                raise ValueError("Invalid rounded targets")

        # Paper risk calculation
        risk_amount = (
            account_balance *
            self.max_risk_percent / 100
        )

        return {
            "direction": direction,
            "entry": round(entry, self.price_precision),
            "stop_loss": stop_loss,

            "take_profits": take_profits,

            "risk_distance": round(
                risk_distance,
                self.price_precision
            ),

            "risk_reward_ratios": list(self.ratios),

            "account_balance": round(
                account_balance, 2
            ),

            "risk_amount": round(
                risk_amount, 2
            ),

            "risk_percent": self.max_risk_percent,

            "price_precision": self.price_precision,

            "mode": "PAPER_ONLY",
            "educational_only": True
        }
