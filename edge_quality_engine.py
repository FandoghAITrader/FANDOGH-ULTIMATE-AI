"""Evidence-first diagnostics for PAPER trading edge.

This module evaluates closed PAPER trades by market/strategy/regime/timeframe.
It never changes signal approval, risk, sizing, or strategy weights.
"""
from collections import defaultdict
import math
from datetime import datetime, timezone

from profitability_evidence import evaluate_profitability_evidence


GROUP_FIELDS = ("market", "strategy", "regime", "timeframe")


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _utc_day(value):
    if isinstance(value, bool):
        return None
    try:
        stamp = int(value)
        if stamp <= 0:
            return None
        # Accept milliseconds or seconds, but do not guess other formats.
        if stamp >= 100_000_000_000:
            stamp //= 1000
        return datetime.fromtimestamp(stamp, tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _trade_net_r(trade):
    costs = trade.get("costs")
    position = trade.get("position_size")
    if isinstance(position, dict) and position.get("estimated_stop_loss") is not None:
        # Match PaperMetrics.trade_net_metrics: R is normalized by the
        # position's actual modeled stop loss after exchange-step rounding,
        # not the larger pre-rounding risk allowance.
        risk = _finite(position.get("estimated_stop_loss"))
    else:
        risk = _finite(trade.get("risk_budget"))
        if risk is None or risk <= 0:
            if isinstance(position, dict):
                risk = _finite(position.get("risk_budget"))
    if not isinstance(costs, dict) or risk is None or risk <= 0:
        return None, "COST_OR_RISK_BUDGET_MISSING"
    if costs.get("funding_included") is not True:
        return None, "FUNDING_INCOMPLETE"
    net_pnl = _finite(costs.get("net_pnl"))
    if net_pnl is None:
        return None, "NET_PNL_MISSING"
    return net_pnl / risk, None


def _summarize(rows):
    values = [row["net_r"] for row in rows]
    wins = [v for v in values if v > 0]
    losses = [v for v in values if v < 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    equity = peak = drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    days = sorted({row["utc_day"] for row in rows if row["utc_day"]})
    return {
        "closed_trades": len(values),
        "independent_utc_days": len(days),
        "net_expectancy_r": round(sum(values) / len(values), 6) if values else None,
        "net_profit_factor": round(gross_win / gross_loss, 6) if gross_loss else (None if not gross_win else "INFINITE_NO_LOSSES"),
        "win_rate_percent": round(100 * len(wins) / len(values), 3) if values else None,
        "net_max_drawdown_r": round(drawdown, 6),
        "positive_trade_count": len(wins),
        "negative_trade_count": len(losses),
    }


def evaluate_edge_quality(trades, minimum_group_trades=10):
    """Build conservative aggregate and segmented diagnostics for closed trades."""
    if not isinstance(trades, (list, tuple)):
        raise TypeError("trades must be a list or tuple")
    if isinstance(minimum_group_trades, bool) or not isinstance(minimum_group_trades, int) or minimum_group_trades < 2:
        raise ValueError("minimum_group_trades must be an integer >= 2")

    closed = [t for t in trades if isinstance(t, dict) and t.get("status") == "CLOSED"]
    eligible, excluded = [], defaultdict(int)
    for trade in closed:
        net_r, reason = _trade_net_r(trade)
        day = _utc_day(trade.get("entry_candle_time"))
        if reason:
            excluded[reason] += 1
            continue
        if day is None:
            excluded["ENTRY_TIMESTAMP_INVALID"] += 1
            continue
        eligible.append({
            "net_r": net_r,
            "utc_day": day,
            "source_trade": trade,
            **{field: str(trade.get(field) or "UNKNOWN").upper() for field in GROUP_FIELDS},
        })

    grouped = defaultdict(list)
    for row in eligible:
        grouped[tuple(row[field] for field in GROUP_FIELDS)].append(row)

    grouped_source = defaultdict(list)
    for trade in closed:
        key = tuple(
            str(trade.get(field) or "UNKNOWN").upper()
            for field in GROUP_FIELDS
        )
        grouped_source[key].append(trade)

    segments = []
    for key in sorted(grouped_source):
        rows = grouped.get(key, [])
        source_trades = grouped_source[key]
        summary = _summarize(rows)
        segment_evidence = evaluate_profitability_evidence(
            source_trades
        )
        evidence_status = segment_evidence.get("status", "UNKNOWN")
        learning_status = (
            "PAPER_RESEARCH_CANDIDATE_ONLY"
            if segment_evidence.get("edge_confirmed") is True
            else "NO_AUTOMATIC_ADAPTATION"
        )
        segments.append({
            "market": key[0], "strategy": key[1], "regime": key[2],
            "timeframe": key[3], **summary,
            "status": (
                "NO_ELIGIBLE_NET_SAMPLE" if not rows
                else "DESCRIPTIVE_ONLY" if len(rows) < minimum_group_trades
                else "SEGMENT_SAMPLE_AVAILABLE"
            ),
            "minimum_group_trades": minimum_group_trades,
            "profitability_evidence": segment_evidence,
            "strategy_learning_status": learning_status,
            "strategy_learning_policy": (
                "Evidence may nominate a segment for additional isolated PAPER validation only. "
                "No signal threshold, strategy weight, or risk setting is changed automatically."
            ),
        })

    evidence = evaluate_profitability_evidence(closed)
    return {
        "engine": "PAPER_EDGE_QUALITY_V1",
        "scope": "CLOSED_PAPER_TRADES_ONLY",
        "no_live_orders": True,
        "does_not_change_strategy_or_signal_policy": True,
        "closed_trade_count": len(closed),
        "eligible_net_trade_count": len(eligible),
        "excluded_trade_count": len(closed) - len(eligible),
        "exclusion_reasons": dict(sorted(excluded.items())),
        "overall_net_metrics": _summarize(eligible),
        "profitability_evidence": evidence,
        "segmentation_fields": list(GROUP_FIELDS),
        "segments": segments,
        "interpretation": (
            "Segment metrics are descriptive, not proof of predictive edge. "
            "Do not disable, promote, or retune strategies from small samples. "
            "Only the independent profitability evidence gate can label positive "
            "edge evidence, and that is not a guarantee of future performance."
        ),
    }
