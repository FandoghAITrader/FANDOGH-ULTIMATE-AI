# Component health validation.
valid_timeframes = mtf.get("valid_timeframes", 0)

if (
    isinstance(valid_timeframes, bool)
    or not isinstance(valid_timeframes, int)
):
    valid_timeframes = 0

analysis_components_ok = (
    structure.get("status") == "OK"
    and liquidity.get("status") == "OK"
    and order_blocks.get("status") == "OK"
    and mtf.get("status") in ("OK", "PARTIAL")
    and valid_timeframes >= 3
)
