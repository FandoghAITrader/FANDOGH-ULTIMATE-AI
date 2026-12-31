
import math
import os
from collections import defaultdict
from datetime import datetime, timezone

from position_sizing import split_position_into_thirds


class PaperMetrics:
    """
    PAPER ONLY performance metrics.

    Exit model:
    - Split current Toobit perpetual positions into three individually
      lot-valid partial exits, with the final leg absorbing the remainder.
    - Preserve equal-third estimates only for legacy records without the
      newer exchange lot metadata.
    - Remaining position is closed at SL or manual exit.

    Gross estimates only. Fees and slippage are excluded.
    """

    EXIT_MODEL = "THREE_LOT_VALID_PARTIALS"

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
        cls, direction, entry, targets, risk, highest, weights=None
    ):
        weights = weights or [1.0 / 3.0] * 3
        if len(weights) != 3 or not math.isclose(sum(weights), 1.0, rel_tol=1e-9, abs_tol=1e-9):
            return None
        total = 0.0

        for index in range(highest):
            value = cls.directional_r(
                direction, entry, targets[index], risk
            )

            if value is None:
                return None

            total += value * weights[index]

        return total

    @classmethod
    def _lot_valid_exit_quantities(cls, position, exit_count=3):
        legs = split_position_into_thirds(position)
        if legs is None or not 1 <= exit_count <= 3:
            return None
        if exit_count == 3:
            return legs
        return legs[:exit_count - 1] + [sum(legs[exit_count - 1:])]

    @classmethod
    def _exit_weights(cls, record):
        # Older archived records may not contain exchange sizing metadata.
        # Preserve their historical equal-third estimate, but use exact
        # Toobit lot-valid quantities whenever current position metadata exists.
        position = record.get("position_size")
        if not isinstance(position, dict):
            return [1.0 / 3.0] * 3
        if record.get("market") not in ("BTC/USD", "XAU/USD"):
            return [1.0 / 3.0] * 3
        lot_keys = ("contract_quantity_step", "underlying_step_size", "min_underlying_quantity")
        if not any(key in position for key in lot_keys):
            # Current all-in-risk sizing always writes this marker together
            # with exchange lot metadata. If it is present but the lot fields
            # are absent, this is malformed current data, not a legacy record.
            if "estimated_total_stop_risk_usdt" in position:
                return None
            return [1.0 / 3.0] * 3
        if not all(key in position for key in lot_keys):
            return None
        legs = cls._lot_valid_exit_quantities(position, 3)
        if legs is None:
            return None
        total = sum(legs)
        if not math.isfinite(total) or total <= 0:
            return None
        return [value / total for value in legs]

    @classmethod
    def trade_r_multiple(cls, record):
        if not isinstance(record, dict):
            return None

        if record.get("status") != "CLOSED":
            return None

        if record.get("mode") != "PAPER_ONLY":
            return None

        if str(record.get("evaluation_status") or "").upper() == "INSTRUMENT_SOURCE_MISMATCH":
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
        weights = cls._exit_weights(record)

        if risk <= 0 or weights is None:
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

        # Automatic stop loss. A gap fill uses the adverse candle-open
        # price, not the stop trigger, for the remaining position.
        if evaluation == "STOP_LOSS_TOUCHED":
            stop_fill = (
                cls.number(record.get("exit_price"))
                if record.get("stop_gap_filled") is True else stop
            )
            if stop_fill is None or stop_fill <= 0:
                return None
            remaining_r = cls.directional_r(
                direction, entry, stop_fill, risk
            )
            if remaining_r is None:
                return None
            if highest == 0 and result == "LOSS":
                return remaining_r

            if 1 <= highest <= 2 and result == "MIXED":
                realized = cls.partial_target_r(
                    direction, entry, targets, risk, highest, weights
                )
                if realized is None:
                    return None
                remaining = sum(weights[highest:])
                return realized + remaining * remaining_r

            return None

        # Automatic completion at TP3.
        if evaluation == "TP3_TOUCHED" and result == "WIN":
            if highest != 3:
                return None

            return cls.partial_target_r(
                direction, entry, targets, risk, 3, weights
            )

        # Manual close: include previously realized target portions.
        if evaluation == "MANUALLY_CLOSED":
            if highest >= 3:
                return None

            exit_price = cls.number(record.get("exit_price"))

            if exit_price is None or exit_price <= 0:
                return None

            realized = cls.partial_target_r(
                direction, entry, targets, risk, highest, weights
            )

            if realized is None:
                return None

            remaining = sum(weights[highest:])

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

        if str(record.get("evaluation_status") or "").upper() == "INSTRUMENT_SOURCE_MISMATCH":
            return None

        cost_model = record.get("cost_model")
        position = record.get("position_size")
        if not isinstance(cost_model, dict) or not isinstance(position, dict):
            return None

        fee_rate = cls.number(cost_model.get("fee_rate"))
        slippage_bps = cls.number(cost_model.get("slippage_bps"))
        quantity = cls.number(position.get("underlying_quantity"))
        risk_amount = cls.number(position.get("estimated_total_stop_risk_usdt"))
        if risk_amount is None:
            # Backward compatibility for historical records sized before
            # round-trip execution costs were included in the risk budget.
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
        supported_symbols = {
            "BTC/USD": "BTC-SWAP-USDT",
            "XAU/USD": "XAU-SWAP-USDT",
        }
        market = record.get("market")
        supported_perpetual_market = market in supported_symbols
        is_perpetual = position.get("instrument_type") == "USDT_PERPETUAL"
        if supported_perpetual_market:
            # A market label alone is not proof of a Futures contract. Net
            # accounting requires the exact Toobit contract, contract units,
            # and a self-consistent contract-to-underlying conversion.
            contracts = cls.number(position.get("quantity"))
            multiplier = cls.number(position.get("contract_multiplier"))
            expected_symbol = supported_symbols[market]
            if (
                not is_perpetual
                or position.get("quantity_unit") != "CONTRACTS"
                or position.get("symbol") != expected_symbol
                or contracts is None or contracts <= 0
                or multiplier is None or multiplier <= 0
                or not math.isclose(
                    contracts * multiplier, quantity,
                    rel_tol=1e-8, abs_tol=1e-10,
                )
            ):
                return None
        elif is_perpetual:
            # Keep generic perpetual records out of this Toobit-only cost
            # model until their instrument contract metadata is supported.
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
            stop_fill = (
                cls.number(record.get("exit_price"))
                if record.get("stop_gap_filled") is True else stop
            )
            if stop_fill is None or stop_fill <= 0:
                return None
            exit_prices = targets[:highest] + [stop_fill]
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
        if supported_perpetual_market:
            lot_keys = ("contract_quantity_step", "underlying_step_size", "min_underlying_quantity")
            has_lot_metadata = any(key in position for key in lot_keys)
            if has_lot_metadata and not all(key in position for key in lot_keys):
                return None
            if has_lot_metadata:
                exit_quantities = cls._lot_valid_exit_quantities(position, len(exit_prices))
                if exit_quantities is None or not math.isclose(
                    sum(exit_quantities), quantity, rel_tol=1e-8, abs_tol=1e-10
                ):
                    return None
            else:
                # Only pre-all-in-sizing legacy records may use equal thirds.
                # Current sizing writes estimated_total_stop_risk_usdt and all
                # exchange lot fields; missing lot fields must fail closed.
                if "estimated_total_stop_risk_usdt" in position:
                    return None
                exit_quantity = quantity / 3.0
                exit_quantities = [
                    exit_quantity if index < len(exit_prices) - 1
                    else quantity - exit_quantity * (len(exit_prices) - 1)
                    for index in range(len(exit_prices))
                ]
        else:
            exit_quantity = quantity / 3.0
            exit_quantities = [
                exit_quantity if index < len(exit_prices) - 1
                else quantity - exit_quantity * (len(exit_prices) - 1)
                for index in range(len(exit_prices))
            ]

        for raw_exit, units in zip(exit_prices, exit_quantities):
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
    def observed_execution_costs(cls, record):
        """Audit entry/exit quote observations without treating them as fills."""
        base = {
            "status": "UNAVAILABLE",
            "quote_observations_complete": False,
            "fee_estimates_complete": False,
            "entry_spread_cost_usdt": None,
            "exit_spread_cost_usdt": None,
            "round_trip_spread_cost_estimate_usdt": None,
            "entry_fee_estimate_usdt": None,
            "exit_fee_estimate_usdt": None,
            "round_trip_fee_estimate_usdt": None,
            "round_trip_cost_estimate_usdt": None,
            "exit_adverse_vs_theoretical_levels_usdt": None,
            "expected_exit_legs": 0,
            "observed_exit_legs": 0,
            "exit_quantity_underlying": None,
        }
        if not isinstance(record, dict) or record.get("status") != "CLOSED":
            base["status"] = "NOT_CLOSED"
            return base

        evaluation = str(record.get("evaluation_status") or "").upper()
        highest = record.get("highest_target_hit", 0)
        if isinstance(highest, bool) or not isinstance(highest, int) or not 0 <= highest <= 3:
            base["status"] = "INVALID_TARGET_PROGRESS"
            return base
        if evaluation == "TP3_TOUCHED" and highest == 3:
            expected_levels = ["TP1", "TP2", "TP3"]
        elif evaluation == "STOP_LOSS_TOUCHED":
            expected_levels = [f"TP{number}" for number in range(1, highest + 1)]
            expected_levels.append("STOP_LOSS")
        else:
            base["status"] = "EXIT_PATTERN_NOT_SUPPORTED"
            return base
        base["expected_exit_legs"] = len(expected_levels)

        position = record.get("position_size")
        total_quantity = (
            cls.number(position.get("underlying_quantity"))
            if isinstance(position, dict) else None
        )
        if total_quantity is None or total_quantity <= 0:
            base["status"] = "INVALID_POSITION_QUANTITY"
            return base

        context = record.get("market_context")
        if not isinstance(context, dict) or context.get("entry_quote_status") != "OK":
            base["status"] = "ENTRY_QUOTE_UNAVAILABLE"
            return base
        entry_spread = cls.number(context.get("entry_spread_cost_usdt"))
        if entry_spread is None or entry_spread < 0:
            base["status"] = "INVALID_ENTRY_SPREAD_OBSERVATION"
            return base

        observations = record.get("exit_quote_observations")
        if not isinstance(observations, list):
            base["status"] = "EXIT_QUOTE_OBSERVATIONS_MISSING"
            return base
        by_level = {}
        for observation in observations:
            if not isinstance(observation, dict):
                continue
            level = observation.get("level")
            if level in expected_levels:
                if level in by_level:
                    base["status"] = "DUPLICATE_EXIT_LEVEL_OBSERVATION"
                    return base
                by_level[level] = observation
        base["observed_exit_legs"] = len(by_level)
        if any(level not in by_level for level in expected_levels):
            base["status"] = "INCOMPLETE_EXIT_QUOTE_OBSERVATIONS"
            return base

        exit_spread = 0.0
        exit_fee = 0.0
        exit_adverse = 0.0
        exit_quantity = 0.0
        all_fees_valid = True
        cost_model = record.get("cost_model")
        configured_fee = (
            cls.number(cost_model.get("fee_rate"))
            if isinstance(cost_model, dict) else None
        )
        if configured_fee is None or configured_fee < 0 or configured_fee >= 0.05:
            all_fees_valid = False

        for level in expected_levels:
            observation = by_level[level]
            if (
                observation.get("status") != "QUOTE_OBSERVED"
                or observation.get("observation_type")
                != "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION"
            ):
                base["status"] = "EXIT_QUOTE_UNAVAILABLE_OR_NOT_CONTEMPORANEOUS"
                return base
            spread = cls.number(observation.get("spread_cost_usdt_estimate"))
            quantity = cls.number(observation.get("quantity_underlying"))
            adverse = cls.number(
                observation.get("adverse_vs_theoretical_exit_usdt_estimate")
            )
            if spread is None or spread < 0 or quantity is None or quantity <= 0:
                base["status"] = "INVALID_EXIT_QUOTE_COST_OR_QUANTITY"
                return base
            exit_spread += spread
            exit_quantity += quantity
            if adverse is not None and adverse >= 0:
                exit_adverse += adverse

            fee = cls.number(observation.get("fee_estimate_usdt"))
            fee_rate = cls.number(observation.get("fee_rate"))
            if (
                fee is None or fee < 0
                or observation.get("fee_status") != "ESTIMATED_FROM_SNAPSHOTTED_RATE"
                or configured_fee is None
                or fee_rate is None
                or not math.isclose(fee_rate, configured_fee, rel_tol=1e-10, abs_tol=1e-12)
            ):
                all_fees_valid = False
            else:
                exit_fee += fee

        if not math.isclose(exit_quantity, total_quantity, rel_tol=1e-7, abs_tol=1e-10):
            base["status"] = "EXIT_QUANTITY_DOES_NOT_MATCH_POSITION"
            base["exit_quantity_underlying"] = exit_quantity
            return base

        base.update({
            "quote_observations_complete": True,
            "entry_spread_cost_usdt": round(entry_spread, 8),
            "exit_spread_cost_usdt": round(exit_spread, 8),
            "round_trip_spread_cost_estimate_usdt": round(entry_spread + exit_spread, 8),
            "exit_adverse_vs_theoretical_levels_usdt": round(exit_adverse, 8),
            "exit_quantity_underlying": round(exit_quantity, 12),
        })

        entry_fee = cls.number(context.get("entry_fee_estimate_usdt"))
        if (
            all_fees_valid
            and entry_fee is not None and entry_fee >= 0
            and context.get("entry_fee_status") == "ESTIMATED_FROM_EXPLICIT_RATE"
            and cls.number(context.get("entry_fee_rate")) is not None
            and math.isclose(
                cls.number(context.get("entry_fee_rate")),
                configured_fee,
                rel_tol=1e-10,
                abs_tol=1e-12,
            )
        ):
            base.update({
                "fee_estimates_complete": True,
                "entry_fee_estimate_usdt": round(entry_fee, 8),
                "exit_fee_estimate_usdt": round(exit_fee, 8),
                "round_trip_fee_estimate_usdt": round(entry_fee + exit_fee, 8),
                "round_trip_cost_estimate_usdt": round(
                    entry_spread + exit_spread + entry_fee + exit_fee, 8
                ),
                "status": "COMPLETE_ENTRY_AND_EXIT_QUOTES_WITH_FEES",
            })
        else:
            base["status"] = "COMPLETE_QUOTES_FEES_NOT_FULLY_CONFIGURED"
        return base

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

        observed_cost_audits = [
            cls.observed_execution_costs(record) for record in closed
        ]
        quote_complete = [
            item for item in observed_cost_audits
            if item.get("quote_observations_complete") is True
        ]
        fee_complete = [
            item for item in quote_complete
            if item.get("fee_estimates_complete") is True
        ]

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
            # Separate quote-based execution-cost audit. These are market
            # observations, not exchange fills and not realized net PnL.
            "exit_quote_complete_signals": len(quote_complete),
            "exit_quote_incomplete_signals": len(closed) - len(quote_complete),
            "round_trip_quote_spread_measured_signals": len(quote_complete),
            "total_round_trip_quote_spread_cost_estimate_usdt": round(
                sum(item["round_trip_spread_cost_estimate_usdt"] for item in quote_complete), 8
            ) if quote_complete else None,
            "round_trip_quote_fee_measured_signals": len(fee_complete),
            "total_round_trip_quote_fee_estimate_usdt": round(
                sum(item["round_trip_fee_estimate_usdt"] for item in fee_complete), 8
            ) if fee_complete else None,
            "total_round_trip_quote_cost_estimate_usdt": round(
                sum(item["round_trip_cost_estimate_usdt"] for item in fee_complete), 8
            ) if fee_complete else None,
            "total_exit_adverse_vs_theoretical_levels_usdt": round(
                sum(item["exit_adverse_vs_theoretical_levels_usdt"] for item in quote_complete), 8
            ) if quote_complete else None,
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
