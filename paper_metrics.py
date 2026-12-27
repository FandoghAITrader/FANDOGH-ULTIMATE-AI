
import math
import os
from collections import defaultdict
from datetime import datetime, timezone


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

    @staticmethod
    def timestamp_seconds(value):
        """Normalize numeric seconds/milliseconds and ISO timestamps to UTC seconds."""
        if value is None or isinstance(value, bool):
            return None

        try:
            numeric = float(value)
            if math.isfinite(numeric):
                if abs(numeric) >= 100_000_000_000:
                    numeric /= 1000.0
                return numeric
        except (TypeError, ValueError, OverflowError):
            pass

        try:
            parsed = datetime.fromisoformat(
                str(value).replace("Z", "+00:00")
            )
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            return None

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
    def configured_cost_model(cls, market, environ=None):
        """Read market-specific explicit cost assumptions; never guess rates."""
        source = os.environ if environ is None else environ
        suffix = {"BTC/USD": "BTC", "XAU/USD": "XAU"}.get(market)
        if suffix is None:
            return None

        fee_key = f"PAPER_{suffix}_FEE_RATE"
        slippage_key = f"PAPER_{suffix}_SLIPPAGE_BPS"
        fee_raw = source.get(fee_key)
        slippage_raw = source.get(slippage_key)

        if fee_raw in (None, "") and slippage_raw in (None, ""):
            return None
        if fee_raw in (None, "") or slippage_raw in (None, ""):
            return None

        fee_rate = cls.number(fee_raw)
        slippage_bps = cls.number(slippage_raw)
        if (
            fee_rate is None or fee_rate < 0 or fee_rate >= 0.05
            or slippage_bps is None or slippage_bps < 0 or slippage_bps > 1000
        ):
            raise ValueError(f"Invalid {fee_key} or {slippage_key}")

        return {
            "fee_rate": fee_rate,
            "slippage_bps": slippage_bps,
            "source": f"EXPLICIT_ENV_CONFIGURATION:{suffix}",
        }

    @classmethod
    def trade_net_metrics(cls, record, require_funding=True):
        """Return net PAPER PnL only when all instrument-specific costs are measured."""
        if not isinstance(record, dict):
            return None

        if record.get("mode") != "PAPER_ONLY" or record.get("status") != "CLOSED":
            return None

        cost_model = record.get("cost_model")
        position = record.get("position_size")
        if not isinstance(cost_model, dict) or not isinstance(position, dict):
            return None

        fee_rate = cls.number(cost_model.get("fee_rate"))
        slippage_bps = cls.number(cost_model.get("slippage_bps"))
        quantity = cls.number(position.get("underlying_quantity"))
        risk_amount = cls.number(position.get("estimated_stop_loss"))

        if (
            fee_rate is None or fee_rate < 0 or fee_rate >= 0.05
            or slippage_bps is None or slippage_bps < 0 or slippage_bps > 1000
            or quantity is None or quantity <= 0
            or risk_amount is None or risk_amount <= 0
        ):
            return None

        # Both supported production markets are perpetual-only. Treat legacy
        # records with missing instrument metadata as perpetual too; never
        # publish fee/slippage-only net PnL for BTC or XAU.
        supported_perpetual_market = record.get("market") in ("BTC/USD", "XAU/USD")
        is_perpetual = position.get("instrument_type") == "USDT_PERPETUAL"
        if supported_perpetual_market and not is_perpetual:
            # Older BTC records may have been Spot before the Futures-only
            # migration. Missing/Spot metadata is not evidence of a perpetual.
            return None
        funding_included = record.get("funding_included") is True
        funding_pnl = 0.0
        if is_perpetual:
            if funding_included:
                measured_funding = cls.number(record.get("funding_pnl"))
                if measured_funding is None:
                    return None
                funding_pnl = measured_funding
            elif require_funding:
                # A futures net result without its full settlement funding
                # history is incomplete and must not be reported as net.
                return None

        direction = record.get("direction")
        levels = cls.validated_levels(
            direction,
            record.get("entry"),
            record.get("stop_loss"),
            record.get("take_profits"),
        )
        if levels is None:
            return None

        entry, stop, targets = levels
        highest = record.get("highest_target_hit", 0)
        if isinstance(highest, bool) or not isinstance(highest, int) or not 0 <= highest <= 3:
            return None

        evaluation = str(record.get("evaluation_status", "")).upper()
        if evaluation == "STOP_LOSS_TOUCHED":
            exit_prices = targets[:highest] + [stop]
        elif evaluation == "TP3_TOUCHED" and highest == 3:
            exit_prices = targets
        elif evaluation == "MANUALLY_CLOSED" and highest < 3:
            manual_exit = cls.number(record.get("exit_price"))
            if manual_exit is None or manual_exit <= 0:
                return None
            exit_prices = targets[:highest] + [manual_exit]
        else:
            return None

        slip = slippage_bps / 10000.0
        entry_fill = entry * (1.0 + slip if direction == "LONG" else 1.0 - slip)
        entry_notional = quantity * entry_fill
        gross_pnl = 0.0
        pnl_after_slippage = 0.0
        exit_notional = 0.0
        exit_quantity = quantity / 3.0

        for index, raw_exit in enumerate(exit_prices):
            units = (
                exit_quantity
                if index < len(exit_prices) - 1
                else quantity - exit_quantity * (len(exit_prices) - 1)
            )
            exit_fill = raw_exit * (
                1.0 - slip if direction == "LONG" else 1.0 + slip
            )
            if direction == "LONG":
                gross_pnl += units * (raw_exit - entry)
                pnl_after_slippage += units * (exit_fill - entry_fill)
            else:
                gross_pnl += units * (entry - raw_exit)
                pnl_after_slippage += units * (entry_fill - exit_fill)
            exit_notional += units * exit_fill

        fees = fee_rate * (entry_notional + exit_notional)
        slippage_cost = gross_pnl - pnl_after_slippage
        net_pnl_before_funding = pnl_after_slippage - fees
        net_pnl = net_pnl_before_funding + funding_pnl
        return {
            "gross_pnl": round(gross_pnl, 8),
            "fees": round(fees, 8),
            "slippage_bps": slippage_bps,
            "slippage_cost": round(slippage_cost, 8),
            "pnl_after_slippage_before_fees": round(pnl_after_slippage, 8),
            "net_pnl_before_funding": round(net_pnl_before_funding, 8),
            "funding_pnl": round(funding_pnl, 8),
            "funding_included": funding_included,
            "net_pnl": round(net_pnl, 8),
            "net_r": round(net_pnl / risk_amount, 8),
            "fee_rate": fee_rate,
            "cost_model_source": str(cost_model.get("source", "USER_CONFIG")),
        }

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

        net_measured = []
        for record, gross_r in measured:
            net = cls.trade_net_metrics(record)
            if net is not None:
                net_measured.append(net)

        winning_values = [value for value in values if value > 0]
        losing_values = [value for value in values if value < 0]
        decided = len(winning_values) + len(losing_values)

        # Normalize ISO, Unix-second, and Unix-millisecond timestamps before
        # sorting. Invalid/missing timestamps remain last in stable input order.
        def close_sort_key(indexed_item):
            index, item = indexed_item
            record, _ = item
            timestamp = record.get("closed_at") or record.get("created_at")
            normalized = cls.timestamp_seconds(timestamp)
            if normalized is None:
                return (1, index)
            return (0, normalized, index)

        chronological = [
            item
            for _, item in sorted(
                enumerate(measured),
                key=close_sort_key,
            )
        ]
        equity_r = 0.0
        peak_r = 0.0
        max_drawdown_r = 0.0
        for _, trade_r in chronological:
            equity_r += trade_r
            peak_r = max(peak_r, equity_r)
            max_drawdown_r = max(max_drawdown_r, peak_r - equity_r)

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
            "expectancy_gross_r": (
                round(average_r, 4)
                if average_r is not None else None
            ),
            "win_rate_percent": (
                round(len(winning_values) / decided * 100, 2)
                if decided else None
            ),
            "average_win_r": (
                round(sum(winning_values) / len(winning_values), 4)
                if winning_values else None
            ),
            "average_loss_r": (
                round(sum(losing_values) / len(losing_values), 4)
                if losing_values else None
            ),
            "largest_win_r": (
                round(max(winning_values), 4)
                if winning_values else None
            ),
            "largest_loss_r": (
                round(min(losing_values), 4)
                if losing_values else None
            ),
            "max_drawdown_r": round(max_drawdown_r, 4),
            "drawdown_method": "CLOSED_TRADE_EQUITY_IN_R",

            "gross_profit_r": round(gross_profit, 4),
            "gross_loss_r": round(gross_loss, 4),
            "profit_factor": (
                round(profit_factor, 4)
                if profit_factor is not None else None
            ),
            "costs_included": bool(net_measured),
            "net_measured_signals": len(net_measured),
            "net_excluded_signals": len(values) - len(net_measured),
            "total_net_pnl": round(
                sum(item["net_pnl"] for item in net_measured), 8
            ) if net_measured else None,
            "total_net_r": round(
                sum(item["net_r"] for item in net_measured), 4
            ) if net_measured else None,
            "average_net_r": round(
                sum(item["net_r"] for item in net_measured) / len(net_measured), 4
            ) if net_measured else None,
            "total_fees": round(
                sum(item["fees"] for item in net_measured), 8
            ) if net_measured else None,
            "total_estimated_slippage_cost": round(
                sum(item["slippage_cost"] for item in net_measured), 8
            ) if net_measured else None,
            "total_funding_pnl": round(
                sum(item["funding_pnl"] for item in net_measured), 8
            ) if net_measured else None,
            "funding_measured_signals": sum(
                item["funding_included"] for item in net_measured
            ),
        }

    @classmethod
    def summarize_by_field(cls, records, field):
        """Return independent PAPER metrics grouped by a record field."""
        if field not in ("market", "strategy", "timeframe"):
            raise ValueError("Unsupported summary grouping field")

        groups = defaultdict(list)
        if not isinstance(records, (list, tuple)):
            return {}

        for record in records:
            if isinstance(record, dict):
                context = record.get("market_context")
                value = record.get(field)
                if value is None and field == "timeframe" and isinstance(context, dict):
                    value = context.get("timeframe")
                groups[str(value or "UNKNOWN")].append(record)

        return {
            name: cls.summarize(items)
            for name, items in groups.items()
        }

    @classmethod
    def summarize_by_strategy(cls, records):
        return cls.summarize_by_field(records, "strategy")

    @classmethod
    def summarize_by_timeframe(cls, records):
        return cls.summarize_by_field(records, "timeframe")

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
