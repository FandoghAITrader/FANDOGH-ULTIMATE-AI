"""Read-only leave-one-strategy-out diagnostics for PAPER signal evidence.

This measures marginal score sensitivity only. It is not a probability, a
performance estimate, or proof that strategy votes are statistically independent.
"""
import math


def _score(value):
    if isinstance(value, bool):
        raise ValueError("Boolean strategy scores are invalid")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Strategy score must be numeric") from error
    if not math.isfinite(number) or number < 0:
        raise ValueError("Strategy score must be finite and non-negative")
    return number


def _direction(long_score, short_score):
    if long_score > short_score:
        return "LONG"
    if short_score > long_score:
        return "SHORT"
    return "WAIT"


def evaluate_strategy_ablation(strategies):
    """Return baseline vs. leave-one-out score effects without mutating inputs."""
    if not isinstance(strategies, (list, tuple)) or not strategies:
        return {
            "status": "INSUFFICIENT_STRATEGIES",
            "method": "LEAVE_ONE_STRATEGY_OUT_SCORE_ABLATION",
            "baseline": None,
            "effects": [],
            "interpretation": "No strategy independence claim can be made.",
        }

    rows = []
    names = set()
    try:
        for item in strategies:
            if not isinstance(item, dict):
                raise ValueError("Each strategy result must be an object")
            name = str(item.get("name") or "").strip()
            if not name or name in names:
                raise ValueError("Strategy names must be non-empty and unique")
            names.add(name)
            rows.append({
                "name": name,
                "long_score": _score(item.get("long_score", 0)),
                "short_score": _score(item.get("short_score", 0)),
            })
    except ValueError as error:
        return {
            "status": "INVALID_STRATEGY_EVIDENCE",
            "method": "LEAVE_ONE_STRATEGY_OUT_SCORE_ABLATION",
            "baseline": None,
            "effects": [],
            "reason": str(error),
            "interpretation": "Invalid strategy evidence is withheld.",
        }

    total_long = sum(row["long_score"] for row in rows)
    total_short = sum(row["short_score"] for row in rows)
    baseline_direction = _direction(total_long, total_short)
    baseline_margin = total_long - total_short
    effects = []

    for row in rows:
        reduced_long = total_long - row["long_score"]
        reduced_short = total_short - row["short_score"]
        reduced_direction = _direction(reduced_long, reduced_short)
        contribution = row["long_score"] - row["short_score"]
        if baseline_direction == "WAIT":
            effect = "UNRESOLVED_BASELINE"
        elif contribution == 0:
            effect = "NEUTRAL"
        elif contribution * baseline_margin > 0:
            effect = "SUPPORTIVE"
        else:
            effect = "OPPOSING"
        effects.append({
            "strategy": row["name"],
            "removed_long_score": round(row["long_score"], 4),
            "removed_short_score": round(row["short_score"], 4),
            "direction_without_strategy": reduced_direction,
            "direction_changed": (
                baseline_direction != "WAIT"
                and reduced_direction != baseline_direction
            ),
            "signed_margin_contribution": round(contribution, 4),
            "margin_without_strategy": round(reduced_long - reduced_short, 4),
            "marginal_effect": effect,
        })

    return {
        "status": "OK",
        "method": "LEAVE_ONE_STRATEGY_OUT_SCORE_ABLATION",
        "baseline": {
            "direction": baseline_direction,
            "long_score": round(total_long, 4),
            "short_score": round(total_short, 4),
            "signed_margin": round(baseline_margin, 4),
            "strategy_count": len(rows),
        },
        "effects": effects,
        "interpretation": (
            "Marginal score sensitivity only; strategy outputs may share correlated inputs "
            "and must not be treated as independent confirmations."
        ),
    }
