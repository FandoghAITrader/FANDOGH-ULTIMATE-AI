"""Descriptive PAPER trade breakdowns by production signal context.

These summaries are diagnostics only. They never alter signal approval,
risk sizing, entries, exits, or profitability-evidence decisions.
"""
import math


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _bucket(value, thresholds, labels):
    number = _number(value)
    if number is None:
        return "UNKNOWN"
    for threshold, label in zip(thresholds, labels):
        if number < threshold:
            return label
    return labels[-1]


def _outcome_summary(items):
    closed = [
        item for item in items
        if item.get("status") == "CLOSED" and _number(item.get("gross_r")) is not None
    ]
    values = [_number(item.get("gross_r")) for item in closed]
    wins = sum(value > 0 for value in values)
    losses = sum(value < 0 for value in values)
    return {
        "signals": len(items),
        "closed_trades": len(closed),
        "wins": wins,
        "losses": losses,
        "unresolved_trades": sum(item.get("status") == "UNRESOLVED" for item in items),
        "ambiguous_trades": sum(item.get("status") == "AMBIGUOUS" for item in items),
        "win_rate_percent": round(100.0 * wins / len(closed), 2) if closed else None,
        "expectancy_gross_r": round(sum(values) / len(values), 6) if values else None,
        "total_gross_r": round(sum(values), 6) if values else None,
        "funding_adjusted_net_pnl": None,
        "interpretation": "Descriptive PAPER diagnostics only; not a strategy filter or profitability proof.",
    }


def summarize_signal_context(trades):
    """Group PAPER outcomes by the context recorded at signal generation."""
    dimensions = {
        "market_regime": lambda trade, ctx: ctx.get("market_regime") or "UNKNOWN",
        "market_regime_direction": lambda trade, ctx: ctx.get("market_regime_direction") or "UNKNOWN",
        "direction": lambda trade, ctx: trade.get("direction") or "UNKNOWN",
        "pullback": lambda trade, ctx: (
            str(bool(ctx.get("is_pullback"))).upper()
            if isinstance(ctx.get("is_pullback"), bool) else "UNKNOWN"
        ),
        "adx_band": lambda trade, ctx: _bucket(
            ctx.get("adx"), (20.0, 25.0), ("BELOW_20", "20_TO_25", "25_OR_ABOVE")
        ),
        "atr_ratio_band": lambda trade, ctx: _bucket(
            ctx.get("market_regime_atr_ratio"), (0.8, 1.5),
            ("BELOW_0_8", "0_8_TO_1_5", "1_5_OR_ABOVE")
        ),
        "quality_band": lambda trade, ctx: _bucket(
            (trade.get("quality_score") if trade.get("quality_score") is not None else ctx.get("quality_score")),
            (70.0, 80.0), ("BELOW_70", "70_TO_80", "80_OR_ABOVE")
        ),
        "entry_quote_status": lambda trade, ctx: ctx.get("entry_quote_status") or "UNKNOWN",
    }

    grouped = {name: {} for name in dimensions}
    context_count = 0
    missing_context = 0
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        context = trade.get("signal_context")
        if not isinstance(context, dict) or not context:
            missing_context += 1
            continue
        context_count += 1
        for name, resolver in dimensions.items():
            label = str(resolver(trade, context))
            grouped[name].setdefault(label, []).append(trade)

        direction = trade.get("direction")
        expected = "BULLISH" if direction == "LONG" else "BEARISH" if direction == "SHORT" else None
        trend_keys = ("four_hour_trend", "one_hour_trend", "entry_timeframe_trend")
        trends = [context.get(key) for key in trend_keys if context.get(key) in ("BULLISH", "BEARISH")]
        if expected is None or not trends:
            alignment = "UNKNOWN"
        elif all(value == expected for value in trends):
            alignment = "ALIGNED"
        elif all(value != expected for value in trends):
            alignment = "OPPOSED"
        else:
            alignment = "MIXED"
        grouped.setdefault("timeframe_alignment", {}).setdefault(alignment, []).append(trade)

    return {
        "scope": "SIGNALS_WITH_RECORDED_PRODUCTION_CONTEXT",
        "signals_with_context": context_count,
        "signals_missing_context": missing_context,
        "dimensions": {
            name: {
                label: _outcome_summary(items)
                for label, items in sorted(buckets.items())
            }
            for name, buckets in sorted(grouped.items())
            if buckets
        },
        "guardrail": (
            "Groups are descriptive and may overlap across dimensions. "
            "Do not infer a reliable edge from small samples or use these buckets "
            "as entry filters without separate out-of-sample validation."
        ),
    }
