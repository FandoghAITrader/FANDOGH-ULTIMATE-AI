"""Descriptive coverage diagnostics for historical Toobit top-of-book observations.

These metrics describe quote availability only. They are not fill, slippage,
depth-impact, realized execution-cost, or profitability estimates.
"""
from collections import Counter
import math
import statistics


def summarize_orderbook_observations(trades):
    rows = [
        trade.get("entry_execution_observation")
        for trade in trades
        if isinstance(trade, dict)
        and isinstance(trade.get("entry_execution_observation"), dict)
    ]
    statuses = Counter(
        str(row.get("entry_quote_status") or "UNKNOWN") for row in rows
    )
    sides = Counter(
        str(row.get("entry_quote_side"))
        for row in rows
        if row.get("entry_quote_side") in ("BID", "ASK")
    )
    ages = []
    spreads = []
    for row in rows:
        age = row.get("book_age_seconds")
        spread = row.get("spread_bps")
        if spread is None:
            spread = row.get("entry_quote_spread_bps")
        if isinstance(age, (int, float)) and not isinstance(age, bool) and math.isfinite(age) and age >= 0:
            ages.append(float(age))
        if isinstance(spread, (int, float)) and not isinstance(spread, bool) and math.isfinite(spread) and spread > 0:
            spreads.append(float(spread))

    total_trades = len(trades)
    observed = statuses.get("OK", 0)

    exit_rows = [
        observation
        for trade in trades
        if isinstance(trade, dict)
        and isinstance(trade.get("exit_execution_observations"), list)
        for observation in trade["exit_execution_observations"]
        if isinstance(observation, dict)
    ]
    exit_statuses = Counter(
        str(row.get("status") or "UNKNOWN") for row in exit_rows
    )
    exit_spreads = [
        float(row["spread_bps"])
        for row in exit_rows
        if isinstance(row.get("spread_bps"), (int, float))
        and not isinstance(row.get("spread_bps"), bool)
        and math.isfinite(row["spread_bps"])
        and row["spread_bps"] > 0
    ]
    exit_delays = [
        float(row["quote_delay_after_candle_close_seconds"])
        for row in exit_rows
        if isinstance(row.get("quote_delay_after_candle_close_seconds"), (int, float))
        and not isinstance(row.get("quote_delay_after_candle_close_seconds"), bool)
        and math.isfinite(row["quote_delay_after_candle_close_seconds"])
        and row["quote_delay_after_candle_close_seconds"] >= 0
    ]
    valid_exit = exit_statuses.get("QUOTE_OBSERVED", 0)

    return {
        "metric_scope": "TOP_OF_BOOK_AVAILABILITY_ONLY_NOT_EXECUTION",
        "trades_total": total_trades,
        "trades_with_observation_record": len(rows),
        "quote_status_counts": dict(sorted(statuses.items())),
        "valid_quote_count": observed,
        "valid_quote_coverage_percent": (
            round(observed / total_trades * 100.0, 2) if total_trades else None
        ),
        "quote_side_counts": dict(sorted(sides.items())),
        "book_age_seconds": {
            "count": len(ages),
            "median": round(statistics.median(ages), 3) if ages else None,
            "max": round(max(ages), 3) if ages else None,
        },
        "spread_bps": {
            "count": len(spreads),
            "median": round(statistics.median(spreads), 6) if spreads else None,
            "max": round(max(spreads), 6) if spreads else None,
        },
        "execution_cost_status": "NOT_ESTIMATED_FROM_COVERAGE_DIAGNOSTICS",
        "depth_impact_status": "WITHHELD_UNVERIFIED_QUANTITY_UNIT",
        "exit_quote_observation_count": len(exit_rows),
        "valid_exit_quote_count": valid_exit,
        "valid_exit_quote_coverage_percent": (
            round(valid_exit / len(exit_rows) * 100.0, 2) if exit_rows else None
        ),
        "exit_quote_status_counts": dict(sorted(exit_statuses.items())),
        "exit_spread_bps": {
            "count": len(exit_spreads),
            "median": round(statistics.median(exit_spreads), 6) if exit_spreads else None,
            "max": round(max(exit_spreads), 6) if exit_spreads else None,
        },
        "exit_quote_delay_after_candle_close_seconds": {
            "count": len(exit_delays),
            "median": round(statistics.median(exit_delays), 3) if exit_delays else None,
            "max": round(max(exit_delays), 3) if exit_delays else None,
        },
        "exit_observation_scope": "POST_CANDLE_TOP_OF_BOOK_OBSERVATIONS_NOT_FILLS",
        "profitability_claim": False,
    }
