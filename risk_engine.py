import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


class RiskEngine:

    def __init__(
        self,
        risk_reward_ratios=(1.5, 2.0, 3.0),
        atr_multiplier=1.5,
        max_risk_percent=1.0,
        price_precision=4,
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

    @staticmethod
    def round_to_tick(value, tick_size):

        try:
            value_decimal = Decimal(str(value))
            tick_decimal = Decimal(str(tick_size))

            if (
                not value_decimal.is_finite()
                or not tick_decimal.is_finite()
                or tick_decimal <= 0
            ):
                raise ValueError("Invalid tick size or price")

            units = (
                value_decimal / tick_decimal
            ).quantize(
                Decimal("1"),
                rounding=ROUND_HALF_UP,
            )

            return float(units * tick_decimal)

        except (InvalidOperation, TypeError, ValueError):
            raise ValueError("Price rounding failed")

    def calculate(
        self,
        direction,
        entry,
        atr,
        account_balance=1000,
        tick_size=None,
        risk_amount=None,
    ):

        if direction not in ("LONG", "SHORT"):
            raise ValueError("Invalid direction")

        values = {
            "entry": entry,
            "atr": atr,
            "account_balance": account_balance,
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

        if tick_size is None:
            tick_size = 10 ** (-self.price_precision)

        if (
            not self.valid_number(tick_size)
            or float(tick_size) <= 0
        ):
            raise ValueError("Invalid tick size")

        tick_size = float(tick_size)

        entry = self.round_to_tick(entry, tick_size)

        if entry <= 0:
            raise ValueError("Invalid rounded entry")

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

        stop_loss = self.round_to_tick(
            stop_loss, tick_size
        )

        take_profits = [
            self.round_to_tick(tp, tick_size)
            for tp in take_profits
        ]

        levels = [entry, stop_loss, *take_profits]

        if not all(
            math.isfinite(level) and level > 0
            for level in levels
        ):
            raise ValueError("Invalid calculated price levels")

        if direction == "LONG":

            if not 0 < stop_loss < entry:
                raise ValueError("Invalid LONG stop loss")

            if not (
                entry < take_profits[0]
                < take_profits[1]
                < take_profits[2]
            ):
                raise ValueError("Invalid LONG targets")

        else:

            if not stop_loss > entry:
                raise ValueError("Invalid SHORT stop loss")

            if not (
                entry > take_profits[0]
                > take_profits[1]
                > take_profits[2] > 0
            ):
                raise ValueError("Invalid SHORT targets")

        # Compare monetary limits in decimal space. A floating-point epsilon
        # here would permit a caller to exceed the configured cap by a tiny amount.
        try:
            account_balance_decimal = Decimal(str(account_balance))
            maximum_risk_amount_decimal = (
                account_balance_decimal * Decimal(str(self.max_risk_percent))
                / Decimal("100")
            )
            if risk_amount is None:
                risk_amount_decimal = maximum_risk_amount_decimal
            else:
                if not self.valid_number(risk_amount):
                    raise ValueError("Invalid risk amount override")
                risk_amount_decimal = Decimal(str(risk_amount))
                if (
                    not risk_amount_decimal.is_finite()
                    or risk_amount_decimal <= 0
                    or risk_amount_decimal > maximum_risk_amount_decimal
                ):
                    raise ValueError("Risk amount override exceeds per-trade limit")
        except (InvalidOperation, TypeError, ValueError) as error:
            if isinstance(error, ValueError) and str(error).startswith("Risk amount override"):
                raise
            raise ValueError("Risk amount calculation failed") from error

        risk_amount = float(risk_amount_decimal)
        risk_percent = float(
            risk_amount_decimal / account_balance_decimal * Decimal("100")
        )

        return {
            "direction": direction,
            "entry": entry,
            "stop_loss": stop_loss,
            "take_profits": take_profits,
            "risk_distance": round(
                risk_distance, self.price_precision
            ),
            "risk_reward_ratios": list(self.ratios),
            "account_balance": account_balance,
            # Preserve the exact validated budget: rounding upward can exceed
            # the configured percentage cap when downstream sizing consumes it.
            "risk_amount": risk_amount,
            "risk_percent": round(risk_percent, 6),
            "price_precision": self.price_precision,
            "tick_size": tick_size,
            "mode": "PAPER_ONLY",
            "educational_only": True,
        }
