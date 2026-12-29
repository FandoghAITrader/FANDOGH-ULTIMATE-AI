"""Conservative evidence gate for net PAPER performance.

A positive backtest is not promoted as an edge unless every closed trade has
complete fees, slippage, funding, risk-budget, and timestamp data.
"""
import math

from backtest_statistics import evaluate_trade_sample

MINIMUM_CLOSED_TRADES = 30
MINIMUM_INDEPENDENT_UTC_DAYS = 10


def _finite_positive(value):
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def evaluate_profitability_evidence(trades):
    """Return evidence status; never equate a paper result with future returns."""
    closed = [
        item for item in trades
        if isinstance(item, dict) and item.get("status") == "CLOSED"
    ]
    base = {
        "closed_trade_count": len(closed),
        "minimum_closed_trades": MINIMUM_CLOSED_TRADES,
        "minimum_independent_utc_days": MINIMUM_INDEPENDENT_UTC_DAYS,
        "net_cost_and_funding_complete": False,
        "independent_utc_days": 0,
        "net_expectancy_r": None,
        "net_expectancy_95_ci_r": None,
        "net_profit_factor": None,
        "net_win_rate_percent": None,
        "net_max_drawdown_r": None,
        "edge_confirmed": False,
        "interpretation": (
            "PAPER evidence only; even a positive result is not a guarantee "
            "of future or live profitability."
        ),
    }
    if not closed:
        return {**base, "status": "NO_CLOSED_TRADES"}

    net_r = []
    timestamps = []
    for trade in closed:
        costs = trade.get("costs")
        position = trade.get("position_size")
        if isinstance(position, dict) and position.get("estimated_stop_loss") is not None:
            # Keep profitability R consistent with the modeled realized
            # stop-risk denominator used by PaperMetrics.
            risk_budget = position.get("estimated_stop_loss")
        else:
            risk_budget = trade.get("risk_budget")
            if not _finite_positive(risk_budget) and isinstance(position, dict):
                risk_budget = position.get("risk_budget")
        timestamp = trade.get("entry_candle_time")
        if (
            not isinstance(costs, dict)
            or costs.get("funding_included") is not True
            or not _finite_positive(risk_budget)
            or timestamp is None
            or isinstance(timestamp, bool)
        ):
            return {**base, "status": "NET_COST_FUNDING_COVERAGE_INCOMPLETE"}
        try:
            net_pnl = float(costs.get("net_pnl"))
            stamp = int(timestamp)
        except (TypeError, ValueError, OverflowError):
            return {**base, "status": "NET_COST_FUNDING_COVERAGE_INCOMPLETE"}
        if not math.isfinite(net_pnl) or stamp <= 0:
            return {**base, "status": "NET_COST_FUNDING_COVERAGE_INCOMPLETE"}
        net_r.append(net_pnl / float(risk_budget))
        timestamps.append(stamp)

    base["net_cost_and_funding_complete"] = True
    if len(net_r) < MINIMUM_CLOSED_TRADES:
        return {**base, "status": "INSUFFICIENT_SAMPLE"}

    statistics = evaluate_trade_sample(net_r, timestamps)
    days = int(statistics.get("bootstrap_day_count", 0) or 0)
    base["independent_utc_days"] = days
    base["net_expectancy_r"] = round(sum(net_r) / len(net_r), 6)
    base["net_win_rate_percent"] = round(
        100.0 * sum(value > 0 for value in net_r) / len(net_r), 4
    )
    winners = sum(value for value in net_r if value > 0)
    losers = abs(sum(value for value in net_r if value < 0))
    profit_factor = winners / losers if losers > 0 else None
    base["net_profit_factor"] = round(profit_factor, 6) if profit_factor is not None else None

    equity = peak = max_drawdown = 0.0
    for value in net_r:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    base["net_max_drawdown_r"] = round(max_drawdown, 6)

    if days < MINIMUM_INDEPENDENT_UTC_DAYS or statistics.get("statistical_status") != "DEPENDENCE_AWARE_INTERVALS_AVAILABLE":
        return {**base, "status": "INSUFFICIENT_INDEPENDENT_TIME_CLUSTERS"}

    interval = statistics.get("expectancy_95_ci_r")
    if not isinstance(interval, (list, tuple)) or len(interval) != 2:
        return {**base, "status": "STATISTICAL_INTERVAL_UNAVAILABLE"}
    try:
        lower, upper = float(interval[0]), float(interval[1])
    except (TypeError, ValueError, OverflowError):
        return {**base, "status": "STATISTICAL_INTERVAL_UNAVAILABLE"}
    if not math.isfinite(lower) or not math.isfinite(upper):
        return {**base, "status": "STATISTICAL_INTERVAL_UNAVAILABLE"}
    base["net_expectancy_95_ci_r"] = [round(lower, 6), round(upper, 6)]

    if lower <= 0 or profit_factor is None or profit_factor <= 1.0:
        return {**base, "status": "EDGE_NOT_CONFIRMED"}
    return {
        **base,
        "status": "POSITIVE_EDGE_EVIDENCE_NOT_GUARANTEE",
        "edge_confirmed": True,
    }
