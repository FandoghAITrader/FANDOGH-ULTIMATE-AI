from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from math import gcd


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
    """Parse current Toobit spot/USDT-M instrument rules; never guess."""
    if not isinstance(exchange_info, dict):
        raise ValueError("Invalid exchange information")
    symbol = config["symbol"]
    source = config["source"]
    is_spot = source == "TOOBIT_SPOT"
    collection = "symbols" if is_spot else "contracts"
    instruments = exchange_info.get(collection)
    if not isinstance(instruments, list):
        raise ValueError(f"Missing Toobit {collection}")
    matches = [
        row for row in instruments
        if isinstance(row, dict) and row.get("symbol") == symbol
    ]
    if len(matches) != 1:
        raise ValueError(f"Symbol metadata missing or ambiguous: {symbol}")
    instrument = matches[0]
    if instrument.get("status") != "TRADING":
        raise ValueError(f"Symbol is not trading: {symbol}")

    price_filter = _filter(instrument, "PRICE_FILTER")
    lot_filter = _filter(instrument, "LOT_SIZE")
    tick_size = _decimal(price_filter.get("tickSize"), "tickSize")
    min_qty = _decimal(lot_filter.get("minQty"), "minQty")
    step_size = _decimal(lot_filter.get("stepSize"), "stepSize")
    max_qty = _decimal(lot_filter.get("maxQty"), "maxQty")

    rules = {
        "market": market,
        "symbol": symbol,
        "instrument_type": "SPOT" if is_spot else "USDT_PERPETUAL",
        "tick_size": str(tick_size),
        "min_qty": str(min_qty),
        "max_qty": str(max_qty),
        "step_size": str(step_size),
        # Order quantity is contracts for perpetuals, while Toobit LOT_SIZE
        # filters for both markets are denominated in base/underlying units.
        "quantity_unit": "BASE_ASSET" if is_spot else "CONTRACTS",
        "lot_size_unit": "BASE_ASSET",
        "underlying_step_size": str(step_size),
    }

    if is_spot:
        rules["contract_multiplier"] = "1"
        notional_filters = [
            row for row in instrument.get("filters", [])
            if isinstance(row, dict) and row.get("filterType") == "MIN_NOTIONAL"
        ]
        if len(notional_filters) != 1:
            raise ValueError("Missing or ambiguous MIN_NOTIONAL")
        min_notional_value = Decimal(str(
            notional_filters[0].get("minNotional", "0")
        ))
        if not min_notional_value.is_finite() or min_notional_value < 0:
            raise ValueError("Invalid minNotional")
        rules["min_notional"] = str(min_notional_value)

        trade_amount = _filter(instrument, "TRADE_AMOUNT")
        min_amount = Decimal(str(trade_amount.get("minAmount", "0")))
        max_amount = Decimal(str(trade_amount.get("maxAmount", "0")))
        if (
            not min_amount.is_finite()
            or not max_amount.is_finite()
            or min_amount < 0
            or max_amount < 0
            or (max_amount > 0 and min_amount > max_amount)
        ):
            raise ValueError("Invalid TRADE_AMOUNT limits")
        rules["min_trade_amount"] = str(min_amount)
        rules["max_trade_amount"] = str(max_amount)

        raw_precision = instrument.get("baseAssetPrecision")
        rules["quantity_precision"] = _parse_base_asset_precision(
            raw_precision
        )
    else:
        multiplier = _decimal(instrument.get("contractMultiplier"), "contractMultiplier")
        precision = _decimal(instrument.get("minTradePrecision"), "minTradePrecision")
        if precision > 1 or precision.as_tuple().exponent > 0:
            raise ValueError("Invalid minTradePrecision")
        rules["contract_multiplier"] = str(multiplier)
        rules["min_trade_precision"] = str(precision)
        rules["quantity_precision"] = max(0, -precision.as_tuple().exponent)
        rules["min_notional"] = "0"

    return rules


def calculate_position_size(risk, rules):
    """Size a PAPER position so stop-loss loss does not exceed risk budget."""
    if not isinstance(risk, dict) or not isinstance(rules, dict):
        raise ValueError("Invalid risk or instrument rules")
    entry = _decimal(risk.get("entry"), "entry")
    stop = _decimal(risk.get("stop_loss"), "stop_loss")
    risk_amount = _decimal(risk.get("risk_amount"), "risk_amount")
    distance = abs(entry - stop)
    if distance <= 0:
        raise ValueError("Invalid stop distance")

    multiplier = _decimal(rules.get("contract_multiplier"), "contract_multiplier")
    min_qty = _decimal(rules.get("min_qty"), "min_qty")
    max_qty = _decimal(rules.get("max_qty"), "max_qty")
    underlying_step = _decimal(rules.get("underlying_step_size"), "underlying_step_size")
    is_spot = rules.get("instrument_type") == "SPOT"

    raw_underlying = risk_amount / distance
    raw_units = raw_underlying if is_spot else raw_underlying / multiplier

    if is_spot:
        unit_step = underlying_step
    else:
        # LOT_SIZE minQty/maxQty/stepSize are underlying-asset quantities.
        # Contract quantity must additionally honor minTradePrecision.
        precision = _decimal(rules.get("min_trade_precision"), "min_trade_precision")
        unit_step = _common_step(precision, underlying_step / multiplier)

    quantity = (raw_units / unit_step).to_integral_value(rounding=ROUND_FLOOR) * unit_step
    underlying_quantity = quantity if is_spot else quantity * multiplier

    if quantity <= 0 or underlying_quantity < min_qty:
        raise ValueError("Risk budget is below the exchange minimum quantity")
    if underlying_quantity > max_qty:
        quantity = (max_qty / (unit_step if is_spot else multiplier)).to_integral_value(rounding=ROUND_FLOOR) * unit_step
        underlying_quantity = quantity if is_spot else quantity * multiplier
    if quantity <= 0 or underlying_quantity < min_qty or underlying_quantity > max_qty:
        raise ValueError("No valid quantity within exchange limits")
    if underlying_quantity % underlying_step != 0:
        raise ValueError("Calculated quantity violates LOT_SIZE stepSize")

    estimated_loss = distance * underlying_quantity
    if estimated_loss > risk_amount:
        raise ValueError("Calculated stop loss exceeds risk budget")

    min_notional = Decimal(str(rules.get("min_notional", "0")))
    notional = entry * underlying_quantity
    if is_spot:
        min_trade_amount = Decimal(str(rules.get("min_trade_amount", "0")))
        max_trade_amount = Decimal(str(rules.get("max_trade_amount", "0")))
        minimum_value = max(min_notional, min_trade_amount)
        if minimum_value > 0 and notional < minimum_value:
            raise ValueError("Position is below exchange minimum notional")
        if max_trade_amount > 0 and notional > max_trade_amount:
            raise ValueError("Position exceeds exchange maximum trade amount")

    return {
        "quantity": float(quantity),
        "quantity_unit": rules["quantity_unit"],
        "underlying_quantity": float(underlying_quantity),
        "contract_multiplier": float(multiplier),
        "notional_value": float(notional),
        "estimated_stop_loss": float(estimated_loss),
        "risk_budget": float(risk_amount),
        "risk_utilization_percent": float(estimated_loss / risk_amount * 100),
        "symbol": rules["symbol"],
        "instrument_type": rules["instrument_type"],
        "sizing_mode": "PAPER_ONLY_EXCHANGE_RULES",
    }
