"""Uncertainty-aware statistics for out-of-sample PAPER backtests.

Intervals describe sampling uncertainty in the observed trade sample. They are
not win probabilities, forecasts, or guarantees of future performance.
"""
import math
import random


MINIMUM_INTERPRETATION_SAMPLE = 30
BOOTSTRAP_REPLICATES = 2000
BOOTSTRAP_SEED = 20261228
Z_95 = 1.959963984540054


def _percentile(sorted_values, probability):
    if not sorted_values:
        return None
    position = (len(sorted_values) - 1) * probability
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(sorted_values[lower])
    weight = position - lower
    return (
        float(sorted_values[lower]) * (1.0 - weight)
        + float(sorted_values[upper]) * weight
    )


def _wilson_interval(successes, sample_size):
    if sample_size <= 0:
        return None
    proportion = successes / sample_size
    z2 = Z_95 * Z_95
    denominator = 1.0 + z2 / sample_size
    center = (proportion + z2 / (2.0 * sample_size)) / denominator
    margin = (
        Z_95
        * math.sqrt(
            proportion * (1.0 - proportion) / sample_size
            + z2 / (4.0 * sample_size * sample_size)
        )
        / denominator
    )
    return [round(max(0.0, center - margin) * 100.0, 4),
            round(min(1.0, center + margin) * 100.0, 4)]


def evaluate_trade_sample(values):
    """Return descriptive confidence intervals without overstating small samples."""
    if not isinstance(values, (list, tuple)):
        raise ValueError("trade sample must be a list or tuple")
    sample = []
    for value in values:
        if isinstance(value, bool):
            raise ValueError("trade sample contains a boolean")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError("trade sample contains a non-numeric value") from error
        if not math.isfinite(number):
            raise ValueError("trade sample contains a non-finite value")
        sample.append(number)

    n = len(sample)
    wins = sum(value > 0 for value in sample)
    break_even = sum(value == 0 for value in sample)
    result = {
        "method": "WILSON_95_PERCENT_AND_DETERMINISTIC_PERCENTILE_BOOTSTRAP",
        "sample_size": n,
        "minimum_interpretation_sample": MINIMUM_INTERPRETATION_SAMPLE,
        "sample_adequacy": (
            "INSUFFICIENT_SAMPLE" if n < MINIMUM_INTERPRETATION_SAMPLE
            else "SAMPLE_SIZE_THRESHOLD_MET"
        ),
        "win_rate_95_ci_percent": _wilson_interval(wins, n),
        "expectancy_95_ci_r": None,
        "bootstrap_replicates": 0,
        "interpretation": (
            "Descriptive uncertainty interval only; not a probability of future wins."
        ),
    }
    if n < 2:
        return result

    rng = random.Random(BOOTSTRAP_SEED)
    means = []
    for _ in range(BOOTSTRAP_REPLICATES):
        means.append(
            sum(sample[rng.randrange(n)] for _ in range(n)) / n
        )
    means.sort()
    result["expectancy_95_ci_r"] = [
        round(_percentile(means, 0.025), 6),
        round(_percentile(means, 0.975), 6),
    ]
    result["bootstrap_replicates"] = BOOTSTRAP_REPLICATES
    return result
