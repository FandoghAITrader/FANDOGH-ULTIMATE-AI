import math


def resolve_entry_price(
    main_timeframe_price,
    entry_timeframe_result,
    atr,
    max_deviation_atr=1.0,
):
    """
    Use the latest closed entry-timeframe price only when it remains
    reasonably aligned with the main-timeframe reference price.

    The ATR is taken from the main analysis timeframe (15m).
    """
    values = {
        "main timeframe price": main_timeframe_price,
        "ATR": atr,
        "maximum deviation": max_deviation_atr,
    }

    parsed = {}
    for name, value in values.items():
        if isinstance(value, bool) or value is None:
            raise ValueError(f"Invalid {name}")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"Invalid {name}")
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"Invalid {name}")
        parsed[name] = number

    if not isinstance(entry_timeframe_result, dict):
        raise ValueError("Missing entry timeframe result")

    entry = entry_timeframe_result.get("price")
    if isinstance(entry, bool) or entry is None:
        raise ValueError("Missing entry timeframe price")

    try:
        entry = float(entry)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Invalid entry timeframe price")

    if not math.isfinite(entry) or entry <= 0:
        raise ValueError("Invalid entry timeframe price")

    main_price = parsed["main timeframe price"]
    atr_value = parsed["ATR"]
    max_deviation = parsed["maximum deviation"]

    deviation = abs(entry - main_price)
    allowed_deviation = atr_value * max_deviation

    if deviation > allowed_deviation:
        raise ValueError(
            "Entry timeframe price diverges too far from "
            "the main timeframe reference"
        )

    return entry
