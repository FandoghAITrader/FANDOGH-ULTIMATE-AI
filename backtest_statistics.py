"""Dependence-aware uncertainty statistics for out-of-sample PAPER backtests."""
import math
import random
from datetime import datetime, timezone

MINIMUM_INTERPRETATION_SAMPLE = 30
MINIMUM_BOOTSTRAP_DAYS = 10
BOOTSTRAP_REPLICATES = 2000
BOOTSTRAP_SEED = 20261228
Z_95 = 1.959963984540054

def _percentile(values, probability):
    if not values: return None
    position = (len(values) - 1) * probability
    lower, upper = int(math.floor(position)), int(math.ceil(position))
    if lower == upper: return float(values[lower])
    weight = position - lower
    return float(values[lower]) * (1.0 - weight) + float(values[upper]) * weight

def _wilson_interval(successes, sample_size):
    if sample_size <= 0: return None
    p = successes / sample_size
    z2 = Z_95 * Z_95
    denominator = 1.0 + z2 / sample_size
    center = (p + z2 / (2.0 * sample_size)) / denominator
    margin = Z_95 * math.sqrt(p * (1.0 - p) / sample_size + z2 / (4.0 * sample_size * sample_size)) / denominator
    return [round(max(0.0, center - margin) * 100.0, 4), round(min(1.0, center + margin) * 100.0, 4)]

def _validate(values):
    if not isinstance(values, (list, tuple)): raise ValueError("trade sample must be a list or tuple")
    result = []
    for value in values:
        if isinstance(value, bool): raise ValueError("trade sample contains a boolean")
        try: number = float(value)
        except (TypeError, ValueError, OverflowError) as error: raise ValueError("trade sample contains a non-numeric value") from error
        if not math.isfinite(number): raise ValueError("trade sample contains a non-finite value")
        result.append(number)
    return result

def _group_by_utc_day(sample, timestamps):
    if not isinstance(timestamps, (list, tuple)) or len(timestamps) != len(sample):
        raise ValueError("timestamps must match trade sample length")
    grouped = {}
    for value, timestamp in zip(sample, timestamps):
        if isinstance(timestamp, bool) or timestamp is None: raise ValueError("missing or invalid trade timestamp")
        try: stamp = int(timestamp)
        except (TypeError, ValueError, OverflowError) as error: raise ValueError("invalid trade timestamp") from error
        if stamp <= 0: raise ValueError("trade timestamp must be positive")
        day = datetime.fromtimestamp(stamp / 1000.0, tz=timezone.utc).date().isoformat()
        grouped.setdefault(day, []).append(value)
    return [grouped[key] for key in sorted(grouped)]

def _moving_block_bootstrap(groups):
    count = len(groups)
    block_length = min(count, max(2, int(math.ceil(count ** (1.0 / 3.0)))))
    target_trades = sum(len(group) for group in groups)
    rng = random.Random(BOOTSTRAP_SEED)
    expectancy, win_rates = [], []
    for _ in range(BOOTSTRAP_REPLICATES):
        selected = []
        while len(selected) < target_trades:
            start = rng.randrange(count - block_length + 1)
            for offset in range(block_length):
                selected.extend(groups[start + offset])
                if len(selected) >= target_trades: break
        selected = selected[:target_trades]
        expectancy.append(sum(selected) / len(selected))
        win_rates.append(sum(value > 0 for value in selected) / len(selected) * 100.0)
    expectancy.sort(); win_rates.sort()
    return expectancy, win_rates, block_length

def evaluate_trade_sample(values, timestamps=None):
    """Timestamped production samples use contiguous UTC-day block resampling.

    Without timestamps this retains the legacy IID method for compatibility;
    production walk-forward summaries must provide timestamps or intervals are withheld.
    """
    sample = _validate(values)
    n = len(sample)
    result = {
        "method": "MOVING_BLOCK_BOOTSTRAP_BY_UTC_ENTRY_DAY" if timestamps is not None else "LEGACY_IID_BOOTSTRAP_NO_TIMESTAMP",
        "sample_size": n,
        "minimum_interpretation_sample": MINIMUM_INTERPRETATION_SAMPLE,
        "sample_adequacy": "INSUFFICIENT_SAMPLE" if n < MINIMUM_INTERPRETATION_SAMPLE else "SAMPLE_SIZE_THRESHOLD_MET",
        "win_rate_95_ci_percent": None,
        "expectancy_95_ci_r": None,
        "bootstrap_replicates": 0,
        "bootstrap_day_count": 0,
        "bootstrap_block_length_days": None,
        "statistical_status": "INSUFFICIENT_SAMPLE" if n < 2 else "NOT_COMPUTED",
        "interpretation": "Descriptive uncertainty interval only; not a probability of future wins.",
    }
    if not sample: return result
    if timestamps is not None:
        try: groups = _group_by_utc_day(sample, timestamps)
        except (ValueError, OverflowError, OSError):
            result["statistical_status"] = "INVALID_TIMESTAMP_COVERAGE"
            return result
        result["bootstrap_day_count"] = len(groups)
        if len(groups) < MINIMUM_BOOTSTRAP_DAYS:
            result["statistical_status"] = "INSUFFICIENT_INDEPENDENT_TIME_CLUSTERS"
            return result
        means, win_rates, block_length = _moving_block_bootstrap(groups)
        result["expectancy_95_ci_r"] = [round(_percentile(means, 0.025), 6), round(_percentile(means, 0.975), 6)]
        result["win_rate_95_ci_percent"] = [round(_percentile(win_rates, 0.025), 4), round(_percentile(win_rates, 0.975), 4)]
        result["bootstrap_replicates"] = BOOTSTRAP_REPLICATES
        result["bootstrap_block_length_days"] = block_length
        result["statistical_status"] = "DEPENDENCE_AWARE_INTERVALS_AVAILABLE"
        return result
    result["win_rate_95_ci_percent"] = _wilson_interval(sum(value > 0 for value in sample), n)
    if n < 2: return result
    rng = random.Random(BOOTSTRAP_SEED)
    means = [sum(sample[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOTSTRAP_REPLICATES)]
    means.sort()
    result["expectancy_95_ci_r"] = [round(_percentile(means, 0.025), 6), round(_percentile(means, 0.975), 6)]
    result["bootstrap_replicates"] = BOOTSTRAP_REPLICATES
    result["statistical_status"] = "LEGACY_IID_INTERVAL_NO_TIMESTAMP_CLUSTERING"
    return result


def evaluate_execution_cost_stress(
    trades,
    slippage_multipliers=(1.0, 1.5, 2.0),
    fee_multipliers=(1.0, 1.25, 1.5),
):
    """Stress closed PAPER outcomes under harsher fee and slippage assumptions.

    This is a sensitivity diagnostic, not a fill simulator. It scales only
    explicitly modeled fees and slippage; funding is included only when present
    and reconciled for every closed trade. Market impact remains unmodelled.
    """
    def validate_multipliers(values, label):
        if not isinstance(values, (list, tuple)):
            raise ValueError(f"{label} multipliers must be a list or tuple")
        parsed = []
        for value in values:
            if isinstance(value, bool):
                raise ValueError(f"{label} multipliers must be finite numbers >= 1")
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError) as error:
                raise ValueError(f"{label} multipliers must be finite numbers >= 1") from error
            if not math.isfinite(number) or number < 1:
                raise ValueError(f"{label} multipliers must be finite numbers >= 1")
            if number in parsed:
                raise ValueError(f"{label} multipliers must be unique")
            parsed.append(number)
        if not parsed:
            raise ValueError(f"at least one {label} multiplier is required")
        return parsed

    if not isinstance(trades, (list, tuple)):
        raise ValueError("trades must be a list or tuple")
    slippage_values = validate_multipliers(slippage_multipliers, "slippage")
    fee_values = validate_multipliers(fee_multipliers, "fee")

    closed = [
        item for item in trades
        if isinstance(item, dict) and item.get("status") == "CLOSED"
    ]
    base = {
        "engine": "PAPER_EXECUTION_COST_STRESS_V2",
        "scope": "CLOSED_OUT_OF_SAMPLE_PAPER_TRADES",
        "diagnostic_only": True,
        "does_not_change_signals_or_risk": True,
        "closed_trades": len(closed),
        "cost_complete_trades": 0,
        "status": "NO_CLOSED_TRADES" if not closed else "INCOMPLETE_COST_COVERAGE",
        "scenarios": [],
        "limitations": (
            "Sensitivity analysis scales configured fee and slippage estimates; it is not "
            "an exchange fill simulation and does not model nonlinear market impact, "
            "partial fills, queue position or changing fee tiers."
        ),
    }
    if not closed:
        return base

    rows = []
    for trade in closed:
        costs = trade.get("costs")
        if not isinstance(costs, dict):
            return base
        before_funding = costs.get("net_pnl_before_funding")
        fees = costs.get("fees")
        slippage = costs.get("slippage_cost")
        try:
            before_funding = float(before_funding)
            fees = float(fees)
            slippage = float(slippage)
        except (TypeError, ValueError, OverflowError):
            return base
        if not all(math.isfinite(x) for x in (before_funding, fees, slippage)):
            return base
        if fees < 0 or slippage < 0:
            return base
        funding_included = costs.get("funding_included") is True
        funding_pnl = costs.get("funding_pnl")
        net_pnl = costs.get("net_pnl")
        if funding_included:
            try:
                funding_pnl = float(funding_pnl)
                net_pnl = float(net_pnl)
            except (TypeError, ValueError, OverflowError):
                return base
            if not math.isfinite(funding_pnl) or not math.isfinite(net_pnl):
                return base
            if not math.isclose(
                net_pnl, before_funding + funding_pnl,
                rel_tol=1e-8, abs_tol=1e-7,
            ):
                return base
        else:
            funding_pnl = None
        rows.append({
            "before_funding": before_funding,
            "fees": fees,
            "slippage": slippage,
            "funding_included": funding_included,
            "funding_pnl": funding_pnl,
        })

    all_funding = all(row["funding_included"] for row in rows)
    base["cost_complete_trades"] = len(rows)
    base["funding_complete_trades"] = sum(row["funding_included"] for row in rows)
    base["status"] = "COMPLETE_WITH_FUNDING" if all_funding else "COMPLETE_BEFORE_FUNDING_ONLY"
    for slippage_multiplier in slippage_values:
        for fee_multiplier in fee_values:
            before_funding_total = sum(
                row["before_funding"]
                - row["slippage"] * (slippage_multiplier - 1.0)
                - row["fees"] * (fee_multiplier - 1.0)
                for row in rows
            )
            scenario = {
                "slippage_multiplier": slippage_multiplier,
                "fee_multiplier": fee_multiplier,
                "incremental_slippage_cost_usdt": round(sum(
                    row["slippage"] * (slippage_multiplier - 1.0)
                    for row in rows
                ), 8),
                "incremental_fee_cost_usdt": round(sum(
                    row["fees"] * (fee_multiplier - 1.0)
                    for row in rows
                ), 8),
                "net_pnl_before_funding": round(before_funding_total, 8),
                "net_pnl": (
                    round(before_funding_total + sum(row["funding_pnl"] for row in rows), 8)
                    if all_funding else None
                ),
            }
            base["scenarios"].append(scenario)
    base["interpretation"] = (
        "Compare the joint fee/slippage scenarios to assess cost sensitivity. "
        "A positive result under these assumptions is not proof of future profitability."
    )
    return base
