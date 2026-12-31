from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from math import gcd
import math


def _decimal(value, name):
    if isinstance(value, bool):
        raise ValueError(f"Invalid {name}")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Invalid {name}")
    if not result.is_finite() or result <= 0:
        raise ValueError(f"Invalid {name}")
    return result


def _filter(instrument, filter_type):
    matches = [
        item for item in instrument.get("filters", [])
        if isinstance(item, dict) and item.get("filterType") == filter_type
    ]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous {filter_type}")
    return matches[0]


def _common_step(left, right):
    """Smallest positive common multiple of two finite decimal steps."""
    left = _decimal(left, "left step")
    right = _decimal(right, "right step")
    places = max(
        max(0, -left.as_tuple().exponent),
        max(0, -right.as_tuple().exponent),
    )
    scale = Decimal(10) ** places
    a = int(left * scale)
    b = int(right * scale)
    return Decimal(abs(a * b) // gcd(a, b)) / scale


def _parse_base_asset_precision(value):
    """Convert Toobit's precision quantum (e.g. 0.0001) to decimal places.

    Older/alternate payloads may express precision as a digit count (e.g. 8).
    Both documented decimal quanta and integral digit counts are supported.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError("Invalid baseAssetPrecision")
    try:
        precision = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid baseAssetPrecision")
    if not precision.is_finite() or precision <= 0:
        raise ValueError("Invalid baseAssetPrecision")

    if precision <= 1:
        normalized = precision.normalize()
        places = max(0, -normalized.as_tuple().exponent)
        if Decimal(1).scaleb(-places) != precision:
            raise ValueError("Invalid baseAssetPrecision")
        return places

    if precision != precision.to_integral_value() or precision > 18:
        raise ValueError("Invalid baseAssetPrecision")
    return int(precision)


def parse_market_rules(exchange_info, market, config):
    """Parse only the configured Toobit USDT perpetual contract; reject Spot."""
    expected_symbols = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }
    expected_symbol = expected_symbols.get(market)
    if expected_symbol is None:
        raise ValueError(f"Unsupported market for Toobit perpetual rules: {market}")
    if not isinstance(exchange_info, dict) or not isinstance(config, dict):
        raise ValueError("Invalid exchange information or market configuration")
    if (
        config.get("source") != "TOOBIT_PERPETUAL"
        or config.get("symbol") != expected_symbol
    ):
        raise ValueError(
            f"{market}: only the exact Toobit USDT perpetual contract "
            f"{expected_symbol} is supported"
        )
    instruments = exchange_info.get("contracts")
    if not isinstance(instruments, list):
        raise ValueError("Missing Toobit contracts")
    matches = [
        row for row in instruments
        if isinstance(row, dict) and row.get("symbol") == expected_symbol
    ]
    if len(matches) != 1:
        raise ValueError(f"Symbol metadata missing or ambiguous: {expected_symbol}")
    instrument = matches[0]
    if instrument.get("status") != "TRADING":
        raise ValueError(f"Symbol is not trading: {expected_symbol}")

    price_filter = _filter(instrument, "PRICE_FILTER")
    lot_filter = _filter(instrument, "LOT_SIZE")
    tick_size = _decimal(price_filter.get("tickSize"), "tickSize")
    min_qty = _decimal(lot_filter.get("minQty"), "minQty")
    step_size = _decimal(lot_filter.get("stepSize"), "stepSize")
    max_qty = _decimal(lot_filter.get("maxQty"), "maxQty")
    multiplier = _decimal(instrument.get("contractMultiplier"), "contractMultiplier")
    precision_places = _parse_base_asset_precision(instrument.get("minTradePrecision"))
    precision = Decimal(1).scaleb(-precision_places)
    if min_qty > max_qty:
        raise ValueError("Invalid LOT_SIZE minimum/maximum quantity range")

    return {
        "market": market,
        "symbol": expected_symbol,
        "instrument_type": "USDT_PERPETUAL",
        "tick_size": str(tick_size),
        "min_qty": str(min_qty),
        "max_qty": str(max_qty),
        "step_size": str(step_size),
        "quantity_unit": "CONTRACTS",
        "lot_size_unit": "BASE_ASSET",
        "underlying_step_size": str(step_size),
        "contract_multiplier": str(multiplier),
        "min_trade_precision": str(precision),
        "quantity_precision": precision_places,
        "min_notional": "0",
    }


def calculate_position_size(risk, rules, cost_model=None):
    """Size a PAPER position from stop loss plus explicit round-trip fee/slippage costs."""
    if not isinstance(risk, dict) or not isinstance(rules, dict):
        raise ValueError("Invalid risk or instrument rules")
    expected_symbols = {"BTC/USD": "BTC-SWAP-USDT", "XAU/USD": "XAU-SWAP-USDT"}
    market = rules.get("market")
    expected_symbol = expected_symbols.get(market)
    if (expected_symbol is None or rules.get("symbol") != expected_symbol
            or rules.get("instrument_type") != "USDT_PERPETUAL"
            or rules.get("quantity_unit") != "CONTRACTS"
            or rules.get("lot_size_unit") != "BASE_ASSET"):
        raise ValueError("Only exact Toobit USDT_PERPETUAL contract sizing is supported")
    direction = risk.get("direction")
    if direction not in ("LONG", "SHORT"):
        raise ValueError("Invalid position direction")
    entry = _decimal(risk.get("entry"), "entry")
    stop = _decimal(risk.get("stop_loss"), "stop_loss")
    if direction == "LONG" and stop >= entry:
        raise ValueError("LONG stop loss must be below entry")
    if direction == "SHORT" and stop <= entry:
        raise ValueError("SHORT stop loss must be above entry")
    risk_amount = _decimal(risk.get("risk_amount"), "risk_amount")
    if not isinstance(cost_model, dict):
        raise ValueError("Explicit PAPER fee and slippage cost model is required")
    try:
        fee_rate = Decimal(str(cost_model.get("fee_rate")))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid fee_rate")
    if not fee_rate.is_finite() or fee_rate < 0 or fee_rate >= Decimal("0.05"):
        raise ValueError("Invalid fee_rate")
    try:
        slippage_bps = Decimal(str(cost_model.get("slippage_bps")))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("Invalid slippage_bps")
    if not slippage_bps.is_finite() or slippage_bps < 0 or slippage_bps > 1000:
        raise ValueError("Invalid slippage_bps")
    distance = abs(entry - stop)
    if distance <= 0:
        raise ValueError("Invalid stop distance")
    multiplier = _decimal(rules.get("contract_multiplier"), "contract_multiplier")
    min_qty = _decimal(rules.get("min_qty"), "min_qty")
    max_qty = _decimal(rules.get("max_qty"), "max_qty")
    underlying_step = _decimal(rules.get("underlying_step_size"), "underlying_step_size")
    precision = _decimal(rules.get("min_trade_precision"), "min_trade_precision")
    unit_step = _common_step(precision, underlying_step / multiplier)
    # Charge conservative round-trip fee and slippage at entry and stop exit.
    # Funding is excluded from sizing because holding duration/rate are unknown.
    slippage_rate = slippage_bps / Decimal("10000")
    entry_cost_per_unit = entry * (fee_rate + slippage_rate)
    stop_cost_per_unit = stop * (fee_rate + slippage_rate)
    all_in_risk_per_unit = distance + entry_cost_per_unit + stop_cost_per_unit
    if not all_in_risk_per_unit.is_finite() or all_in_risk_per_unit <= 0:
        raise ValueError("Invalid all-in stop risk")
    raw_units = (risk_amount / all_in_risk_per_unit) / multiplier
    quantity = (raw_units / unit_step).to_integral_value(rounding=ROUND_FLOOR) * unit_step
    underlying_quantity = quantity * multiplier
    if quantity <= 0 or underlying_quantity < min_qty:
        raise ValueError("Risk budget is below the exchange minimum quantity")
    if underlying_quantity > max_qty:
        quantity = (max_qty / multiplier / unit_step).to_integral_value(rounding=ROUND_FLOOR) * unit_step
        underlying_quantity = quantity * multiplier
    if quantity <= 0 or underlying_quantity < min_qty or underlying_quantity > max_qty:
        raise ValueError("No valid quantity within exchange limits")
    if underlying_quantity % underlying_step != 0:
        raise ValueError("Calculated quantity violates LOT_SIZE stepSize")
    estimated_stop_loss = distance * underlying_quantity
    estimated_entry_cost = entry_cost_per_unit * underlying_quantity
    estimated_exit_cost = stop_cost_per_unit * underlying_quantity
    estimated_execution_cost = estimated_entry_cost + estimated_exit_cost
    estimated_loss = estimated_stop_loss + estimated_execution_cost
    if estimated_loss > risk_amount:
        raise ValueError("Calculated stop loss exceeds risk budget")
    result = {
        "quantity": float(quantity), "quantity_unit": "CONTRACTS",
        "underlying_quantity": float(underlying_quantity),
        "contract_multiplier": float(multiplier),
        "notional_value": float(entry * underlying_quantity),
        "estimated_stop_loss": float(estimated_stop_loss),
        "estimated_entry_cost_usdt": float(estimated_entry_cost),
        "estimated_exit_cost_at_stop_usdt": float(estimated_exit_cost),
        "estimated_round_trip_cost_usdt": float(estimated_execution_cost),
        "estimated_total_stop_risk_usdt": float(estimated_loss),
        "cost_model_source": str(cost_model.get("source", "EXPLICIT_CONFIGURATION")),
        "risk_budget": float(risk_amount),
        "risk_utilization_percent": float(estimated_loss / risk_amount * 100),
        "symbol": expected_symbol, "instrument_type": "USDT_PERPETUAL",
        "contract_quantity_step": float(unit_step),
        "underlying_step_size": float(underlying_step),
        "min_underlying_quantity": float(min_qty),
        "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
    }
    if split_position_into_thirds(result) is None:
        raise ValueError(
            "Position size cannot support three individually lot-valid PAPER exits"
        )
    return result


def split_position_into_thirds(position):
    """Split a Toobit PAPER position into three lot-valid exit quantities.

    The first two legs receive the same number of contract steps; the final
    leg receives the remainder. Return underlying units, or None when three
    individually valid exchange-sized exits cannot be represented.
    """
    if not isinstance(position, dict):
        return None
    try:
        contracts = _decimal(position.get("quantity"), "position quantity")
        multiplier = _decimal(position.get("contract_multiplier"), "contract multiplier")
        contract_step = _decimal(position.get("contract_quantity_step"), "contract quantity step")
        underlying_step = _decimal(position.get("underlying_step_size"), "underlying step size")
        min_underlying = _decimal(position.get("min_underlying_quantity"), "minimum underlying quantity")
        total_underlying = _decimal(position.get("underlying_quantity"), "underlying quantity")
    except ValueError:
        return None

    raw_steps = contracts / contract_step
    whole_steps = raw_steps.to_integral_value()
    if raw_steps != whole_steps or contracts * multiplier != total_underlying:
        return None

    total_steps = int(whole_steps)
    base_steps, remainder = divmod(total_steps, 3)
    leg_steps = (base_steps, base_steps, base_steps + remainder)
    min_steps = int((min_underlying / (contract_step * multiplier)).to_integral_value(rounding=ROUND_CEILING))
    if min_steps < 1 or any(value < min_steps for value in leg_steps):
        return None

    legs = []
    for value in leg_steps:
        underlying = contract_step * value * multiplier
        if underlying % underlying_step != 0 or underlying < min_underlying:
            return None
        legs.append(float(underlying))

    if not math.isclose(sum(legs), float(total_underlying), rel_tol=1e-10, abs_tol=1e-12):
        return None
    return legs
