
import math
from collections import defaultdict


class PaperMetrics:
    """
    PAPER ONLY performance metrics.

    Assumed exit model:
    - Close one third at TP1.
    - Close one third at TP2.
    - Close the final third at TP3.
    - Remaining position is closed at SL or manual exit.

    Gross estimates only. Fees and slippage are excluded.
    """

    EXIT_MODEL = "THREE_EQUAL_PARTIALS"

    @staticmethod
    def number(value):
        if isinstance(value, bool) or value is None:
            return None

        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return None

        return result if math.isfinite(result) else None

    @classmethod
    def validated_levels(cls, direction, entry, stop, targets):
        entry = cls.number(entry)
        stop = cls.number(stop)

        if entry is None or stop is None:
            return None

        if entry <= 0 or stop <= 0 or entry == stop:
            return None

        if not isinstance(targets, (list, tuple)):
            return None

        if len(targets) != 3:
            return None

        targets = [cls.number(value) for value in targets]

        if any(value is None or value <= 0 for value in targets):
            return None

        if direction == "LONG":
            valid = (
                stop < entry
                and targets[0] > entry
                and targets[1] > targets[0]
                and targets[2] > targets[1]
            )
        elif direction == "SHORT":
            valid = (
                stop > entry
                and targets[0] < entry
                and targets[1] < targets[0]
                and targets[2] < targets[1]
            )
        else:
            return None

        if not valid:
            return None

        return entry, stop, targets

    @staticmethod
    def directional_r(direction, entry, exit_price, risk):
        if risk <= 0:
            return None

        if direction == "LONG":
            return (exit_price - entry) / risk

        if direction == "SHORT":
            return (entry - exit_price) / risk

        return None

    @classmethod
    def partial_target_r(
        cls, direction, entry, targets, risk, highest
    ):
        total = 0.0

        for index in range(highest):
            value = cls.directional_r(
                direction, entry, targets[index], risk
            )

            if value is None:
                return None

            total += value / 3.0

        return total

    @classmethod
    def trade_r_multiple(cls, record):
        if not isinstance(record, dict):
            return None

        if record.get("status") != "CLOSED":
            return None

        if record.get("mode") != "PAPER_ONLY":
            return None

        direction = record.get("direction")

        if direction not in ("LONG", "SHORT"):
            return None

        levels = cls.validated_levels(
            direction,
            record.get("entry"),
            record.get("stop_loss"),
            record.get("take_profits"),
        )

        if levels is None:
            return None

        entry, stop, targets = levels
        risk = abs(entry - stop)

        if risk <= 0:
            return None

        result = str(record.get("result", "")).upper()
        evaluation = str(
            record.get("evaluation_status", "")
        ).upper()

        highest = record.get("highest_target_hit", 0)

        if (
            isinstance(highest, bool)
            or not isinstance(highest, int)
            or highest < 0
            or highest > 3
        ):
            return None

        # Automatic stop loss.
        if evaluation == "STOP_LOSS_TOUCHED":
            if highest == 0 and result == "LOSS":
                return -1.0

            if 1 <= highest <= 2 and result == "MIXED":
                realized = cls.partial_target_r(
                    direction, entry, targets, risk, highest
                )

                if realized is None:
                    return None

                remaining = (3 - highest) / 3.0
                return realized - remaining

            return None

        # Automatic completion at TP3.
        if evaluation == "TP3_TOUCHED" and result == "WIN":
            if highest != 3:
                return None

            return cls.partial_target_r(
                direction, entry, targets, risk, 3
            )

        # Manual close: include previously realized target portions.
        if evaluation == "MANUALLY_CLOSED":
            if highest >= 3:
                return None

            exit_price = cls.number(record.get("exit_price"))

            if exit_price is None or exit_price <= 0:
                return None

            realized = cls.partial_target_r(
                direction, entry, targets, risk, highest
            )

            if realized is None:
                return None

            remaining = (3 - highest) / 3.0

            remaining_r = cls.directional_r(
                direction, entry, exit_price, risk
            )

            if remaining_r is None:
                return None

            return realized + remaining * remaining_r

        return None

    @classmethod
    def summarize(cls, records):
        if not isinstance(records, (list, tuple)):
            records = []

        closed = [
            record for record in records
            if isinstance(record, dict)
            and record.get("status") == "CLOSED"
        ]

        measured = []

        for record in closed:
            value = cls.trade_r_multiple(record)

            if value is not None and math.isfinite(value):
                measured.append((record, value))

        values = [value for _, value in measured]

        positive = [value for value in values if value > 0]
        negative = [value for value in values if value < 0]
        neutral = [value for value in values if value == 0]

        gross_profit = sum(positive)
        gross_loss = abs(sum(negative))

        average_r = (
            sum(values) / len(values)
            if values else None
        )

        profit_factor = (
            gross_profit / gross_loss
            if gross_loss > 0 else None
        )

        return {
            "exit_model": cls.EXIT_MODEL,
            "closed_signals": len(closed),
            "measured_signals": len(values),
            "excluded_signals": len(closed) - len(values),
            "positive_r": len(positive),
            "negative_r": len(negative),
            "breakeven_r": len(neutral),
            "total_gross_r": round(sum(values), 4),
            "average_gross_r": (
                round(average_r, 4)
                if average_r is not None else None
            ),
            "gross_profit_r": round(gross_profit, 4),
            "gross_loss_r": round(gross_loss, 4),
            "profit_factor": (
                round(profit_factor, 4)
                if profit_factor is not None else None
            ),
            "costs_included": False,
        }

    @classmethod
    def summarize_by_market(cls, records):
        groups = defaultdict(list)

        if not isinstance(records, (list, tuple)):
            return {}

        for record in records:
            if isinstance(record, dict):
                market = str(
                    record.get("market") or "UNKNOWN"
                )
                groups[market].append(record)

        return {
            market: cls.summarize(items)
            for market, items in groups.items()
        }
