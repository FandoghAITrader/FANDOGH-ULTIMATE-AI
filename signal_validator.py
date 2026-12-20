
import math


class SignalValidator:

    @staticmethod
    def validate(report):

        errors = []

        if not isinstance(report, dict):
            return {
                "valid": False,
                "errors": ["Invalid report"]
            }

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
            return {"valid": False, "errors": errors}

        if report["market"] not in ("BTC/USD", "XAU/USD"):
            errors.append("Unsupported market")

        direction = report["signal"]

        if direction not in ("LONG", "SHORT"):
            errors.append("Invalid signal direction")

        if report.get("mode") != "PAPER_ONLY":
            errors.append("Only PAPER_ONLY reports are accepted")

        try:
            raw_values = [
                report["entry"],
                report["stop_loss"]
            ] + report["take_profits"]

            if len(report["take_profits"]) != 4:
                errors.append("Exactly four targets required")

            if any(isinstance(x, bool) for x in raw_values):
                raise ValueError("Boolean price")

            values = [float(x) for x in raw_values]

            if not all(math.isfinite(x) for x in values):
                raise ValueError("Non-finite price")

            entry, stop = values[:2]
            targets = values[2:]

        except (ValueError, TypeError):
            return {
                "valid": False,
                "errors": errors + ["Invalid price values"]
            }

        if entry <= 0 or stop <= 0:
            errors.append("Entry and stop must be positive")

        if any(x <= 0 for x in targets):
            errors.append("Targets must be positive")

        if direction == "LONG":

            if stop >= entry:
                errors.append("LONG stop must be below entry")

            if not all(x > entry for x in targets):
                errors.append("LONG targets must exceed entry")

            if targets != sorted(targets):
                errors.append("LONG targets must increase")

        elif direction == "SHORT":

            if stop <= entry:
                errors.append("SHORT stop must be above entry")

            if not all(x < entry for x in targets):
                errors.append("SHORT targets must be below entry")

            if targets != sorted(targets, reverse=True):
                errors.append("SHORT targets must decrease")

        risk = abs(entry - stop)
        ratios = []

        if risk > 0:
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
