"""Read-only, one-way execution-cost telemetry for PAPER perpetual signals.

The Toobit public depth schema does not declare the unit of its level quantities.
This module therefore measures only price-based spread and explicitly configured
entry fee. It never converts depth quantities or estimates market impact.
"""
import math
import time
from datetime import datetime, timezone


class ExecutionCostEngine:
    MAX_BOOK_AGE_SECONDS = 120.0
    MARKET_SYMBOLS = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }

    @staticmethod
    def _number(value):
        if isinstance(value, bool) or value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _timestamp_ms(value):
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
            if math.isfinite(number):
                return int(number if abs(number) >= 100_000_000_000 else number * 1000)
        except (TypeError, ValueError, OverflowError):
            pass
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.astimezone(timezone.utc).timestamp() * 1000)
        except (TypeError, ValueError, OverflowError, OSError):
            return None

    @classmethod
    def estimate_entry(
        cls,
        market,
        direction,
        planned_entry,
        position_size,
        market_context,
        fee_rate=None,
        fee_source=None,
        now_ms=None,
    ):
        """Return a conservative entry-only quote snapshot; never gates signals."""
        result = {
            "execution_cost_status": "UNAVAILABLE",
            "entry_quote_status": "UNAVAILABLE",
            "entry_quote_side": None,
            "entry_quote_price": None,
            "entry_quote_mid": None,
            "entry_quote_spread_bps": None,
            "entry_spread_atr": None,
            "entry_adverse_vs_plan_atr": None,
            "entry_spread_cost_usdt": None,
            "entry_quote_adverse_cost_usdt": None,
            "entry_fee_rate": None,
            "entry_fee_rate_source": None,
            "entry_fee_estimate_usdt": None,
            "entry_fee_status": "NOT_CONFIGURED",
            "entry_one_way_cost_usdt": None,
            "depth_impact_status": "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT",
            "depth_quantity_unit": "UNVERIFIED_BY_PUBLIC_SPEC",
            "depth_impact_estimate_usdt": None,
        }
        if not isinstance(market_context, dict) or not isinstance(position_size, dict):
            result["entry_quote_status"] = "INVALID_CONTEXT"
            return result
        expected_symbol = cls.MARKET_SYMBOLS.get(market)
        if expected_symbol is None:
            result["entry_quote_status"] = "UNSUPPORTED_MARKET"
            return result
        if (
            direction not in ("LONG", "SHORT")
            or market_context.get("data_source") != "TOOBIT_PERPETUAL"
            or market_context.get("instrument_type") != "USDT_PERPETUAL"
            or market_context.get("contract_symbol") != expected_symbol
            or position_size.get("instrument_type") != "USDT_PERPETUAL"
            or position_size.get("quantity_unit") != "CONTRACTS"
            or position_size.get("symbol") != expected_symbol
        ):
            result["entry_quote_status"] = "INSTRUMENT_MISMATCH"
            return result

        multiplier = cls._number(market_context.get("contract_multiplier"))
        sizing_multiplier = cls._number(position_size.get("contract_multiplier"))
        contracts = cls._number(position_size.get("quantity"))
        underlying = cls._number(position_size.get("underlying_quantity"))
        if (
            multiplier is None or multiplier <= 0
            or sizing_multiplier is None or sizing_multiplier <= 0
            or not math.isclose(multiplier, sizing_multiplier, rel_tol=1e-10, abs_tol=1e-12)
            or contracts is None or contracts <= 0
            or underlying is None or underlying <= 0
            or not math.isclose(contracts * multiplier, underlying, rel_tol=1e-8, abs_tol=1e-12)
        ):
            result["entry_quote_status"] = "INVALID_CONTRACT_SIZING"
            return result

        lot_keys = (
            "contract_quantity_step", "underlying_step_size",
            "min_underlying_quantity",
        )
        has_lot_metadata = any(key in position_size for key in lot_keys)
        if has_lot_metadata:
            if not all(key in position_size for key in lot_keys):
                result["status"] = "INVALID_EXIT_LOT_SIZE"
                return result
            from position_sizing import split_position_into_thirds
            valid_legs = split_position_into_thirds(position_size)
            valid_exit_quantities = (
                valid_legs
                + [sum(valid_legs[index:]) for index in range(1, 3)]
                + [sum(valid_legs)]
                if valid_legs is not None else []
            )
            if not any(
                math.isclose(underlying, leg, rel_tol=1e-9, abs_tol=1e-12)
                for leg in valid_exit_quantities
            ):
                result["status"] = "INVALID_EXIT_LOT_SIZE"
                return result
        elif "estimated_total_stop_risk_usdt" in position_size:
            result["status"] = "MISSING_EXIT_LOT_METADATA"
            return result

        bid = cls._number(market_context.get("best_bid"))
        ask = cls._number(market_context.get("best_ask"))
        mid = cls._number(market_context.get("book_mid_price"))
        book_time = cls._timestamp_ms(market_context.get("book_time"))
        current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        if (
            bid is None or ask is None or mid is None
            or bid <= 0 or ask <= bid or mid <= 0
            or not math.isclose(mid, (bid + ask) / 2.0, rel_tol=1e-8, abs_tol=1e-10)
            or book_time is None or book_time <= 0
        ):
            result["entry_quote_status"] = "INVALID_OR_MISSING_BOOK"
            return result
        age_seconds = (current_ms - book_time) / 1000.0
        if age_seconds < -5.0 or age_seconds > cls.MAX_BOOK_AGE_SECONDS:
            result["entry_quote_status"] = "STALE_OR_FUTURE_BOOK"
            return result

        side_price = ask if direction == "LONG" else bid
        spread_bps = (ask - bid) / mid * 10_000.0
        spread_cost = underlying * abs(side_price - mid)
        entry = cls._number(planned_entry)
        if entry is None or entry <= 0:
            result["entry_quote_status"] = "INVALID_PLANNED_ENTRY"
            return result
        adverse_price_delta = (
            max(0.0, side_price - entry)
            if direction == "LONG"
            else max(0.0, entry - side_price)
        )
        atr = cls._number(market_context.get("atr"))
        spread_atr = (
            (ask - bid) / atr
            if atr is not None and atr > 0 else None
        )
        adverse_atr = (
            adverse_price_delta / atr
            if atr is not None and atr > 0 else None
        )
        result.update({
            "execution_cost_status": "SPREAD_ONLY",
            "entry_quote_status": "OK",
            "entry_quote_side": "ASK" if direction == "LONG" else "BID",
            "entry_quote_price": side_price,
            "entry_quote_mid": mid,
            "entry_quote_spread_bps": spread_bps,
            "entry_spread_atr": (
                round(spread_atr, 8) if spread_atr is not None else None
            ),
            "entry_adverse_vs_plan_atr": (
                round(adverse_atr, 8) if adverse_atr is not None else None
            ),
            "entry_spread_cost_usdt": spread_cost,
            "entry_quote_adverse_cost_usdt": underlying * adverse_price_delta,
        })

        if fee_rate is not None:
            configured_fee = cls._number(fee_rate)
            if configured_fee is None or configured_fee < 0 or configured_fee >= 0.05:
                result["entry_fee_status"] = "INVALID_CONFIGURATION"
            else:
                fee = underlying * side_price * configured_fee
                result.update({
                    "entry_fee_rate": configured_fee,
                    "entry_fee_rate_source": (
                        str(fee_source) if fee_source is not None else "EXPLICIT_CONFIGURATION"
                    ),
                    "entry_fee_estimate_usdt": fee,
                    "entry_fee_status": "ESTIMATED_FROM_EXPLICIT_RATE",
                    "execution_cost_status": "ENTRY_SPREAD_AND_CONFIGURED_FEE",
                })
        result["entry_one_way_cost_usdt"] = (
            spread_cost
            + (result["entry_fee_estimate_usdt"] or 0.0)
        )
        return result

    @classmethod
    def estimate_exit_observation(
        cls,
        market,
        direction,
        theoretical_exit_price,
        exit_quantity,
        position_size,
        market_context,
        candle_time,
        interval_ms,
        fee_rate=None,
        now_ms=None,
    ):
        """Capture a fresh quote near a just-closed candle; never call it a fill."""
        result = {
            "status": "UNAVAILABLE",
            "observation_type": "POST_CANDLE_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
            "quote_side": None,
            "quote_price": None,
            "quote_mid": None,
            "spread_bps": None,
            "spread_atr": None,
            "adverse_vs_theoretical_exit_atr": None,
            "spread_cost_usdt_estimate": None,
            "fee_rate": None,
            "fee_estimate_usdt": None,
            "fee_status": "NOT_CONFIGURED",
            "adverse_vs_theoretical_exit_usdt_estimate": None,
            "book_time": None,
            "book_age_seconds": None,
            "quote_delay_after_candle_close_seconds": None,
            "quantity_underlying": None,
            "quantity_unit": "UNDERLYING_UNITS_VALIDATED_FROM_POSITION_SIZE",
        }
        if not isinstance(market_context, dict) or not isinstance(position_size, dict):
            result["status"] = "INVALID_CONTEXT"
            return result
        expected_symbol = cls.MARKET_SYMBOLS.get(market)
        if expected_symbol is None:
            result["status"] = "UNSUPPORTED_MARKET"
            return result
        if (
            direction not in ("LONG", "SHORT")
            or market_context.get("data_source") != "TOOBIT_PERPETUAL"
            or market_context.get("instrument_type") != "USDT_PERPETUAL"
            or market_context.get("contract_symbol") != expected_symbol
            or position_size.get("instrument_type") != "USDT_PERPETUAL"
            or position_size.get("quantity_unit") != "CONTRACTS"
            or position_size.get("symbol") != expected_symbol
        ):
            result["status"] = "INSTRUMENT_MISMATCH"
            return result
        multiplier = cls._number(market_context.get("contract_multiplier"))
        sizing_multiplier = cls._number(position_size.get("contract_multiplier"))
        underlying = cls._number(exit_quantity)
        total_underlying = cls._number(position_size.get("underlying_quantity"))
        contracts = cls._number(position_size.get("quantity"))
        if (
            multiplier is None or multiplier <= 0
            or sizing_multiplier is None or sizing_multiplier <= 0
            or not math.isclose(multiplier, sizing_multiplier, rel_tol=1e-10, abs_tol=1e-12)
            or total_underlying is None or total_underlying <= 0
            or contracts is None or contracts <= 0
            or not math.isclose(contracts * multiplier, total_underlying, rel_tol=1e-8, abs_tol=1e-12)
            or underlying is None or underlying <= 0
            or underlying > total_underlying + 1e-10
        ):
            result["status"] = "INVALID_CONTRACT_SIZING"
            return result
        bid = cls._number(market_context.get("best_bid"))
        ask = cls._number(market_context.get("best_ask"))
        mid = cls._number(market_context.get("book_mid_price"))
        book_time = cls._timestamp_ms(market_context.get("book_time"))
        candle_start = cls._timestamp_ms(candle_time)
        if (
            bid is None or ask is None or mid is None
            or bid <= 0 or ask <= bid or mid <= 0
            or not math.isclose(mid, (bid + ask) / 2.0, rel_tol=1e-8, abs_tol=1e-10)
            or book_time is None or book_time <= 0
            or candle_start is None or candle_start <= 0
            or isinstance(interval_ms, bool) or not isinstance(interval_ms, int) or interval_ms <= 0
        ):
            result["status"] = "INVALID_OR_MISSING_BOOK_OR_CANDLE"
            return result
        current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        age_seconds = (current_ms - book_time) / 1000.0
        candle_close_ms = candle_start + interval_ms
        delay_seconds = (book_time - candle_close_ms) / 1000.0
        if age_seconds < -5.0 or age_seconds > cls.MAX_BOOK_AGE_SECONDS:
            result["status"] = "STALE_OR_FUTURE_BOOK"
            return result
        if delay_seconds < -5.0 or delay_seconds > cls.MAX_BOOK_AGE_SECONDS:
            result["status"] = "QUOTE_NOT_CONTEMPORANEOUS_WITH_CANDLE_CLOSE"
            return result
        side_price = bid if direction == "LONG" else ask
        theoretical = cls._number(theoretical_exit_price)
        if theoretical is None or theoretical <= 0:
            result["status"] = "INVALID_THEORETICAL_EXIT_PRICE"
            return result
        spread_bps = (ask - bid) / mid * 10_000.0
        spread_cost = underlying * abs(side_price - mid)
        adverse_delta = (
            max(0.0, theoretical - side_price)
            if direction == "LONG"
            else max(0.0, side_price - theoretical)
        )
        atr = cls._number(market_context.get("atr"))
        spread_atr = (
            (ask - bid) / atr
            if atr is not None and atr > 0 else None
        )
        adverse_atr = (
            adverse_delta / atr
            if atr is not None and atr > 0 else None
        )
        result.update({
            "status": "QUOTE_OBSERVED",
            "quote_side": "BID" if direction == "LONG" else "ASK",
            "quote_price": side_price,
            "quote_mid": mid,
            "spread_bps": spread_bps,
            "spread_atr": round(spread_atr, 8) if spread_atr is not None else None,
            "adverse_vs_theoretical_exit_atr": (
                round(adverse_atr, 8) if adverse_atr is not None else None
            ),
            "spread_cost_usdt_estimate": spread_cost,
            "adverse_vs_theoretical_exit_usdt_estimate": underlying * adverse_delta,
            "book_time": book_time,
            "book_age_seconds": age_seconds,
            "quote_delay_after_candle_close_seconds": delay_seconds,
            "quantity_underlying": underlying,
        })
        if fee_rate is not None:
            configured_fee = cls._number(fee_rate)
            if configured_fee is None or configured_fee < 0 or configured_fee >= 0.05:
                result["fee_status"] = "INVALID_CONFIGURATION"
            else:
                result.update({
                    "fee_rate": configured_fee,
                    "fee_estimate_usdt": underlying * side_price * configured_fee,
                    "fee_status": "ESTIMATED_FROM_SNAPSHOTTED_RATE",
                })
        return result

