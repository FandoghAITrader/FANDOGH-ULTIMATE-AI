"""Read-only feature dependence diagnostics for aligned PAPER evidence.

Correlations describe input redundancy only. They are not causal estimates,
trade outcomes, probabilities, or permission to change signal weights.
"""
from __future__ import annotations

import math


DEFAULT_MIN_SAMPLES = 30
DEFAULT_HIGH_CORRELATION = 0.85


def _finite_series(values, name):
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{name}: feature values must be a list or tuple")
    result = []
    for value in values:
        if isinstance(value, bool):
            raise ValueError(f"{name}: boolean feature value is invalid")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"{name}: feature value must be numeric") from error
        result.append(number if math.isfinite(number) else None)
    return result


def _rank(values):
    ordered = sorted((value, index) for index, value in enumerate(values))
    ranks = [0.0] * len(values)
    i = 0
    while i < len(ordered):
        j = i + 1
        while j < len(ordered) and ordered[j][0] == ordered[i][0]:
            j += 1
        # Average 1-based rank handles ties deterministically.
        average_rank = ((i + 1) + j) / 2.0
        for k in range(i, j):
            ranks[ordered[k][1]] = average_rank
        i = j
    return ranks


def _pearson(left, right):
    if len(left) < 2:
        return None
    mean_left = sum(left) / len(left)
    mean_right = sum(right) / len(right)
    centered_left = [x - mean_left for x in left]
    centered_right = [y - mean_right for y in right]
    sum_left = sum(x * x for x in centered_left)
    sum_right = sum(y * y for y in centered_right)
    if sum_left <= 0 or sum_right <= 0:
        return None
    covariance = sum(x * y for x, y in zip(centered_left, centered_right))
    return max(-1.0, min(1.0, covariance / math.sqrt(sum_left * sum_right)))


def evaluate_feature_dependence(
    features,
    min_samples=DEFAULT_MIN_SAMPLES,
    high_correlation=DEFAULT_HIGH_CORRELATION,
):
    """Report pairwise-complete Pearson/Spearman dependence without mutation."""
    if not isinstance(features, dict) or len(features) < 2:
        return {
            "status": "INSUFFICIENT_FEATURES",
            "method": "PAIRWISE_COMPLETE_PEARSON_AND_SPEARMAN",
            "pairs": [],
            "high_correlation_pairs": [],
        }
    if isinstance(min_samples, bool) or not isinstance(min_samples, int) or min_samples < 3:
        raise ValueError("min_samples must be an integer >= 3")
    if (
        isinstance(high_correlation, bool)
        or not isinstance(high_correlation, (int, float))
        or not math.isfinite(float(high_correlation))
        or not 0 < float(high_correlation) <= 1
    ):
        raise ValueError("high_correlation must be in (0, 1]")

    normalized = {}
    lengths = set()
    for raw_name, values in features.items():
        name = str(raw_name).strip()
        if not name or name in normalized:
            raise ValueError("Feature names must be non-empty and unique")
        normalized[name] = _finite_series(values, name)
        lengths.add(len(normalized[name]))
    if len(lengths) != 1:
        raise ValueError("Feature series must share one aligned timeline")

    names = sorted(normalized)
    pairs = []
    high_pairs = []
    for i, left_name in enumerate(names):
        for right_name in names[i + 1:]:
            left_all, right_all = normalized[left_name], normalized[right_name]
            aligned = [
                (left, right) for left, right in zip(left_all, right_all)
                if left is not None and right is not None
            ]
            count = len(aligned)
            if count < min_samples:
                pairs.append({
                    "left": left_name, "right": right_name,
                    "sample_count": count, "status": "INSUFFICIENT_PAIRWISE_SAMPLES",
                    "pearson": None, "spearman": None,
                })
                continue
            left = [item[0] for item in aligned]
            right = [item[1] for item in aligned]
            pearson = _pearson(left, right)
            spearman = _pearson(_rank(left), _rank(right))
            status = "OK" if pearson is not None and spearman is not None else "CONSTANT_FEATURE"
            pair = {
                "left": left_name, "right": right_name,
                "sample_count": count, "status": status,
                "pearson": round(pearson, 6) if pearson is not None else None,
                "spearman": round(spearman, 6) if spearman is not None else None,
            }
            pairs.append(pair)
            if status == "OK" and max(abs(pearson), abs(spearman)) >= float(high_correlation):
                high_pairs.append({
                    "left": left_name, "right": right_name,
                    "pearson": pair["pearson"], "spearman": pair["spearman"],
                    "sample_count": count,
                    "review": "POTENTIALLY_REDUNDANT_INPUTS_NOT_INDEPENDENT_CONFIRMATIONS",
                })

    return {
        "status": "OK",
        "method": "PAIRWISE_COMPLETE_PEARSON_AND_SPEARMAN",
        "feature_count": len(names),
        "pair_count": len(pairs),
        "minimum_pairwise_samples": min_samples,
        "high_correlation_threshold": float(high_correlation),
        "pairs": pairs,
        "high_correlation_pairs": high_pairs,
        "interpretation": (
            "Correlation flags possible redundancy only; it does not prove causation, "
            "independence, predictive value, or justify automatic signal-weight changes."
        ),
    }
