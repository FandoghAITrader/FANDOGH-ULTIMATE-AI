import math


def resolve_entry_price(
    main_timeframe_price,
    entry_timeframe_result,
    atr,
    max_deviation_atr=1.0,
    direction=None,
    best_bid=None,
    best_ask=None,
    book_age_seconds=None,
    max_quote_age_seconds=30.0,
):
    """
    Use the latest closed entry-timeframe price only when it remains
    reasonably aligned with the main-timeframe reference price.

    The ATR is taken from the main analysis timeframe (1h).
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

    if direction is not None:
        normalized_direction = str(direction).strip().upper()
        if normalized_direction not in ("LONG", "SHORT"):
            raise ValueError("Invalid direction for executable entry quote")
        quote = best_ask if normalized_direction == "LONG" else best_bid
        if isinstance(quote, bool) or quote is None:
            raise ValueError("Fresh executable Toobit bid/ask is required")
        try:
            quote = float(quote)
            quote_age = float(book_age_seconds)
            max_quote_age = float(max_quote_age_seconds)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Invalid executable Toobit quote metadata")
        if (
            not math.isfinite(quote) or quote <= 0
            or not math.isfinite(quote_age) or quote_age < 0
            or not math.isfinite(max_quote_age) or max_quote_age <= 0
            or quote_age > max_quote_age
        ):
            raise ValueError("Executable Toobit quote is stale or invalid")
        entry = quote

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
