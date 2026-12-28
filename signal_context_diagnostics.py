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


def _strategy_vote_attribution(trades):
    """Describe which recorded strategy votes aligned with each closed trade."""
    groups = {}
    records_with_votes = 0
    records_missing_votes = 0
    observation_count = 0

    for trade_index, trade in enumerate(trades):
        if not isinstance(trade, dict):
            continue
        context = trade.get("signal_context")
        votes = context.get("strategy_votes") if isinstance(context, dict) else None
        if not isinstance(votes, list) or not votes:
            records_missing_votes += 1
            continue
        records_with_votes += 1
        actual = str(trade.get("direction") or "").upper()
        for vote in votes:
            if not isinstance(vote, dict):
                continue
            name = str(vote.get("name") or "").strip().upper()
            if not name:
                continue
            direction = str(vote.get("direction") or "WAIT").upper()
            if actual not in ("LONG", "SHORT") or direction not in ("LONG", "SHORT"):
                alignment = "NEUTRAL"
            elif direction == actual:
                alignment = "ALIGNED"
            else:
                alignment = "OPPOSED"
            weight = _number(vote.get("regime_weight"))
            group = groups.setdefault(name, {}).setdefault(alignment, [])
            group.append({
                "trade_index": trade_index,
                "trade": trade,
                "raw_direction": str(vote.get("raw_direction") or "UNKNOWN").upper(),
                "effective_direction": direction,
                "regime_weight": weight,
                "breakout_validation_status": (
                    str(vote.get("breakout_validation_status") or "UNKNOWN").upper()
                ),
            })
            observation_count += 1

    summaries = {}
    for name, alignments in sorted(groups.items()):
        summaries[name] = {}
        for alignment, observations in sorted(alignments.items()):
            closed = [
                item for item in observations
                if item["trade"].get("status") == "CLOSED"
                and _number(item["trade"].get("gross_r")) is not None
            ]
            gross = [_number(item["trade"].get("gross_r")) for item in closed]
            weights = [
                item["regime_weight"] for item in observations
                if item["regime_weight"] is not None
            ]
            raw_directions = {}
            effective_directions = {}
            breakout_statuses = {}
            for item in observations:
                raw = item["raw_direction"]
                effective = item["effective_direction"]
                breakout_status = item["breakout_validation_status"]
                raw_directions[raw] = raw_directions.get(raw, 0) + 1
                effective_directions[effective] = (
                    effective_directions.get(effective, 0) + 1
                )
                breakout_statuses[breakout_status] = (
                    breakout_statuses.get(breakout_status, 0) + 1
                )
            summaries[name][alignment] = {
                "vote_observations": len(observations),
                "closed_trade_observations": len(closed),
                "unresolved_or_nonclosed_observations": (
                    len(observations) - len(closed)
                ),
                "wins": sum(value > 0 for value in gross),
                "losses": sum(value < 0 for value in gross),
                "win_rate_percent": (
                    round(100.0 * sum(value > 0 for value in gross) / len(gross), 2)
                    if gross else None
                ),
                "expectancy_gross_r": (
                    round(sum(gross) / len(gross), 6) if gross else None
                ),
                "average_regime_weight": (
                    round(sum(weights) / len(weights), 4) if weights else None
                ),
                "raw_direction_counts": dict(sorted(raw_directions.items())),
                "effective_direction_counts": dict(sorted(effective_directions.items())),
                "breakout_validation_status_counts": dict(
                    sorted(breakout_statuses.items())
                ),
                "funding_adjusted_net_pnl": None,
            }

    return {
        "status": "AVAILABLE" if observation_count else "NO_RECORDED_STRATEGY_VOTES",
        "trade_records_with_votes": records_with_votes,
        "trade_records_missing_votes": records_missing_votes,
        "vote_observations": observation_count,
        "by_strategy_and_alignment": summaries,
        "interpretation": (
            "Descriptive vote attribution only. A strategy vote is not an independent "
            "trade or causal contribution. Outcomes are gross R; this report does not "
            "change strategy weights, signal thresholds, risk, or profitability evidence."
        ),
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
        "strategy_vote_attribution": _strategy_vote_attribution(trades),
        "guardrail": (
            "Groups are descriptive and may overlap across dimensions. "
            "Do not infer a reliable edge from small samples or use these buckets "
            "as entry filters without separate out-of-sample validation."
        ),
    }
