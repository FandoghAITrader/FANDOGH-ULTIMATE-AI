
import math


class SignalValidator:

    @staticmethod
    def validate(report):

        errors = []

        required = [
            "market",
            "signal",
            "entry",
            "stop_loss",
            "take_profits"
        ]

        for key in required:
            if key not in report:
                errors.append(f"Missing field: {key}")

        if errors:
            return {
                "valid": False,
                "errors": errors
            }

        direction = report["signal"]

        if direction not in ("LONG", "SHORT"):
            return {
                "valid": False,
                "errors": ["Invalid signal direction"]
            }

        try:
            entry = float(report["entry"])
            stop = float(report["stop_loss"])
            targets = [
                float(x) for x in report["take_profits"]
            ]

            values = [entry, stop] + targets

            if not all(math.isfinite(x) for x in values):
                raise ValueError("Non-finite price")

        except (ValueError, TypeError):
            return {
                "valid": False,
                "errors": ["Invalid price values"]
            }

        if entry <= 0 or stop <= 0:
            errors.append("Entry and stop must be positive")

        if len(targets) != 4:
            errors.append("Exactly four targets required")

        if len(targets) == 4:

            if direction == "LONG":

                if stop >= entry:
                    errors.append("LONG stop must be below entry")

                if not all(x > entry for x in targets):
                    errors.append("LONG targets must exceed entry")

                if targets != sorted(targets):
                    errors.append("LONG targets must increase")

            else:

                if stop <= entry:
                    errors.append("SHORT stop must be above entry")

                if not all(x < entry for x in targets):
                    errors.append("SHORT targets must be below entry")

                if targets != sorted(targets, reverse=True):
                    errors.append("SHORT targets must decrease")

        risk = abs(entry - stop)

        if risk <= 0:
            errors.append("Invalid risk distance")

        ratios = []

        if risk > 0 and len(targets) == 4:

            for target in targets:
                reward = (
                    target - entry
                    if direction == "LONG"
                    else entry - target
                )

                ratios.append(round(reward / risk, 2))

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "risk_reward_ratios": ratios,
            "market": report["market"],
            "signal": direction
        }
