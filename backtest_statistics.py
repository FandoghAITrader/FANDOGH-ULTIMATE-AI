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
