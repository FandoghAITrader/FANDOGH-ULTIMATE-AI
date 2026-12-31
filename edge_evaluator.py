"""Explainable PAPER edge evaluation by market, timeframe, strategy and regime.

This module does not alter signal generation or thresholds. It only measures
closed PAPER records using the existing PaperMetrics accounting model.
"""
import json
import logging
from collections import defaultdict
from pathlib import Path

from paper_metrics import PaperMetrics

logger = logging.getLogger("FANDOGH_EDGE_EVALUATOR")

MIN_EXPLORATORY_SAMPLE = 10
MIN_ACTIONABLE_SAMPLE = 30
CONFIDENCE_BANDS = (
    (0.0, 60.0, "lt60"),
    (60.0, 70.0, "60_69"),
    (70.0, 80.0, "70_79"),
    (80.0, 90.0, "80_89"),
    (90.0, 100.0000001, "90_100"),
)


def _label(value, default="UNKNOWN"):
    if value is None:
        return default
    text = str(value).strip()
    return text.upper() if text else default


def _confidence_band(record):
    value = PaperMetrics.number(record.get("confidence"))
    if value is None or value < 0 or value > 100:
        return "UNKNOWN"
    for lower, upper, name in CONFIDENCE_BANDS:
        if lower <= value < upper:
            return name
    return "UNKNOWN"


def _market_regime(record):
    context = record.get("market_context")
    if not isinstance(context, dict):
        return "UNKNOWN"
    for key in ("market_trend", "trend", "structure_trend"):
        value = context.get(key)
        if value is not None and str(value).strip():
            return _label(value)
    return "UNKNOWN"


def _pullback_status(record):
    context = record.get("market_context")
    if not isinstance(context, dict) or not isinstance(context.get("is_pullback"), bool):
        return "UNKNOWN"
    return "PULLBACK" if context["is_pullback"] else "NO_PULLBACK"


def _higher_timeframe_alignment(record):
    context = record.get("market_context")
    if not isinstance(context, dict):
        return "INCOMPLETE"
    direction = _label(record.get("direction"))
    if direction not in ("LONG", "SHORT"):
        return "INCOMPLETE"
    expected = "BULLISH" if direction == "LONG" else "BEARISH"
    observed = [
        _label(context.get("four_hour_trend")),
        _label(context.get("one_hour_trend")),
    ]
    if any(value not in ("BULLISH", "BEARISH") for value in observed):
        return "INCOMPLETE"
    aligned = sum(value == expected for value in observed)
    if aligned == 2:
        return "BOTH_ALIGNED"
    if aligned == 1:
        return "ONE_ALIGNED_ONE_CONFLICT"
    return "BOTH_CONFLICT"


def _evidence_level(sample_count):
    if sample_count >= MIN_ACTIONABLE_SAMPLE:
        return "ACTIONABLE_SAMPLE"
    if sample_count >= MIN_EXPLORATORY_SAMPLE:
        return "EXPLORATORY_ONLY"
    return "INSUFFICIENT_SAMPLE"


def _group_key(record, dimension):
    if dimension == "market":
        return _label(record.get("market"))
    if dimension == "timeframe":
        return _label(record.get("timeframe"))
    if dimension == "strategy":
        return _label(record.get("strategy"))
    if dimension == "direction":
        direction = _label(record.get("direction"))
        return direction if direction in ("LONG", "SHORT") else "UNKNOWN"
    if dimension == "regime":
        return _market_regime(record)
    if dimension == "confidence_band":
        return _confidence_band(record)
    if dimension == "pullback_status":
        return _pullback_status(record)
    if dimension == "higher_timeframe_alignment":
        return _higher_timeframe_alignment(record)
    raise ValueError(f"Unsupported edge dimension: {dimension}")


def _summarize_group(records):
    metrics = PaperMetrics.summarize(records)
    sample_count = metrics["measured_signals"]
    metrics["evidence_level"] = _evidence_level(sample_count)
    metrics["sample_warning"] = (
        None if sample_count >= MIN_ACTIONABLE_SAMPLE
        else f"Need {MIN_ACTIONABLE_SAMPLE - sample_count} more measured closed trades for an actionable sample"
    )
    return metrics



def _cost_coverage(records):
    """Describe why measured closed PAPER trades do or do not have net metrics."""
    measured = [
        record for record in records
        if PaperMetrics.trade_r_multiple(record) is not None
    ]
    complete = 0
    missing_cost_model = 0
    missing_position_size = 0
    invalid_cost_or_quantity = 0

    for record in measured:
        cost_model = record.get("cost_model")
        position_size = record.get("position_size")
        if not isinstance(cost_model, dict):
            missing_cost_model += 1
        if not isinstance(position_size, dict):
            missing_position_size += 1
        if PaperMetrics.trade_net_metrics(record) is not None:
            complete += 1
        elif isinstance(cost_model, dict) and isinstance(position_size, dict):
            invalid_cost_or_quantity += 1

    return {
        "measured_closed_signals": len(measured),
        "complete_net_cost_signals": complete,
        "coverage_percent": round(complete / len(measured) * 100, 2) if measured else None,
        "missing_cost_model": missing_cost_model,
        "missing_position_size": missing_position_size,
        "invalid_cost_or_quantity_inputs": invalid_cost_or_quantity,
    }


def _exit_quote_coverage(records):
    """Report all exit-leg quote observations without treating them as fills."""
    closed = [
        record for record in records
        if record.get("mode") == "PAPER_ONLY" and record.get("status") == "CLOSED"
    ]
    final_observations = [
        record.get("final_exit_quote_observation")
        for record in closed
        if isinstance(record.get("final_exit_quote_observation"), dict)
    ]
    valid_final = [
        item for item in final_observations
        if item.get("status") == "QUOTE_OBSERVED"
    ]
    all_observations = []
    signals_with_any_observation = 0
    for record in closed:
        observations = record.get("exit_quote_observations")
        if isinstance(observations, list):
            valid_items = [item for item in observations if isinstance(item, dict)]
        else:
            valid_items = []
        # Backward-compatible fallback for records persisted before exit-leg
        # arrays existed; never double-count a final item also in the array.
        if not valid_items and isinstance(record.get("final_exit_quote_observation"), dict):
            valid_items = [record["final_exit_quote_observation"]]
        if valid_items:
            signals_with_any_observation += 1
            all_observations.extend(valid_items)

    valid_legs = [
        item for item in all_observations
        if item.get("status") == "QUOTE_OBSERVED"
    ]
    statuses = defaultdict(int)
    delays = []
    spreads = []
    spread_costs = []
    fee_estimates = []
    for item in all_observations:
        statuses[_label(item.get("status"), "UNKNOWN")] += 1
        delay = PaperMetrics.number(item.get("quote_delay_after_candle_close_seconds"))
        spread = PaperMetrics.number(item.get("spread_bps"))
        spread_cost = PaperMetrics.number(item.get("spread_cost_usdt_estimate"))
        fee = PaperMetrics.number(item.get("fee_estimate_usdt"))
        if delay is not None:
            delays.append(delay)
        if spread is not None:
            spreads.append(spread)
        if spread_cost is not None:
            spread_costs.append(spread_cost)
        if fee is not None:
            fee_estimates.append(fee)

    return {
        "closed_paper_signals": len(closed),
        "signals_with_any_exit_quote_observation": signals_with_any_observation,
        "signals_with_final_exit_quote_observation": len(final_observations),
        "final_quote_available_signals": len(valid_final),
        "coverage_percent": (
            round(len(valid_final) / len(closed) * 100, 2) if closed else None
        ),
        "unavailable_or_rejected_final_quotes": len(final_observations) - len(valid_final),
        "observed_exit_legs": len(all_observations),
        "valid_observed_exit_legs": len(valid_legs),
        "exit_leg_quote_availability_percent": (
            round(len(valid_legs) / len(all_observations) * 100, 2)
            if all_observations else None
        ),
        "status_counts": dict(sorted(statuses.items())),
        "average_quote_delay_after_candle_close_seconds": (
            round(sum(delays) / len(delays), 3) if delays else None
        ),
        "maximum_quote_delay_after_candle_close_seconds": (
            round(max(delays), 3) if delays else None
        ),
        "average_observed_spread_bps": (
            round(sum(spreads) / len(spreads), 4) if spreads else None
        ),
        "sum_of_observed_exit_spread_cost_estimates_usdt": (
            round(sum(spread_costs), 8) if spread_costs else None
        ),
        "sum_of_configured_exit_fee_estimates_usdt": (
            round(sum(fee_estimates), 8) if fee_estimates else None
        ),
        "interpretation": (
            "All exit-leg values are post-candle top-of-book observations, not executed fills. "
            "Spread and configured fee sums are partial diagnostic estimates only; missing legs, "
            "actual fills, funding and market impact are not inferred. Never add these values to "
            "realized PAPER PnL or describe them as actual exit costs."
        ),
    }



def _exit_quote_coverage_by(records, dimension):
    """Return isolated exit-quote coverage for each market or timeframe."""
    groups = defaultdict(list)
    for record in records:
        groups[_group_key(record, dimension)].append(record)
    return {
        name: _exit_quote_coverage(group)
        for name, group in sorted(groups.items())
    }


def _round_trip_spread_coverage(records):
    """Combine observed entry and all exit-leg spread estimates only when complete."""
    closed = [
        record for record in records
        if record.get("mode") == "PAPER_ONLY" and record.get("status") == "CLOSED"
    ]
    complete_spread = []
    complete_fees = []
    missing_entry = 0
    missing_exit = 0
    incomplete_exit = 0
    for record in closed:
        context = record.get("market_context")
        context = context if isinstance(context, dict) else {}
        entry_valid = (
            context.get("entry_quote_status") == "QUOTE_OBSERVED"
            and PaperMetrics.number(context.get("entry_spread_cost_usdt")) is not None
        )
        if not entry_valid:
            missing_entry += 1
        observations = record.get("exit_quote_observations")
        if not isinstance(observations, list) or not observations:
            final = record.get("final_exit_quote_observation")
            observations = [final] if isinstance(final, dict) else []
        exit_valid = bool(observations) and all(
            isinstance(item, dict)
            and item.get("status") == "QUOTE_OBSERVED"
            and PaperMetrics.number(item.get("spread_cost_usdt_estimate")) is not None
            for item in observations
        )
        if not exit_valid:
            missing_exit += 1
            if observations:
                incomplete_exit += 1
        if entry_valid and exit_valid:
            entry_spread = float(context["entry_spread_cost_usdt"])
            exit_spread = sum(
                float(item["spread_cost_usdt_estimate"]) for item in observations
            )
            complete_spread.append({
                "entry": entry_spread,
                "exit": exit_spread,
                "total": entry_spread + exit_spread,
            })
            entry_fee = PaperMetrics.number(context.get("entry_fee_estimate_usdt"))
            exit_fees = [
                PaperMetrics.number(item.get("fee_estimate_usdt"))
                for item in observations
            ]
            if entry_fee is not None and all(value is not None for value in exit_fees):
                complete_fees.append(entry_fee + sum(exit_fees))

    count = len(complete_spread)
    return {
        "closed_paper_signals": len(closed),
        "complete_round_trip_spread_signals": count,
        "round_trip_spread_coverage_percent": (
            round(count / len(closed) * 100, 2) if closed else None
        ),
        "missing_or_unavailable_entry_quote": missing_entry,
        "missing_or_unavailable_exit_legs": missing_exit,
        "signals_with_partial_or_unavailable_exit_legs": incomplete_exit,
        "complete_entry_spread_cost_estimate_usdt": (
            round(sum(item["entry"] for item in complete_spread), 8)
            if complete_spread else None
        ),
        "complete_exit_spread_cost_estimate_usdt": (
            round(sum(item["exit"] for item in complete_spread), 8)
            if complete_spread else None
        ),
        "complete_round_trip_spread_cost_estimate_usdt": (
            round(sum(item["total"] for item in complete_spread), 8)
            if complete_spread else None
        ),
        "complete_round_trip_fee_estimate_signals": len(complete_fees),
        "complete_round_trip_configured_fee_estimate_usdt": (
            round(sum(complete_fees), 8) if complete_fees else None
        ),
        "interpretation": (
            "These are complete sums of observed entry and post-candle exit spread estimates "
            "only for signals with every required quote leg available. They are not actual fills, "
            "not realized costs, and are not deducted from PAPER PnL. Fee totals are reported "
            "only when explicit entry and exit fee estimates exist for every leg. Funding, "
            "market impact, and missing observations are not inferred."
        ),
    }



def _joint_dimension_summaries(records):
    """Measure combined market/timeframe/strategy/direction cohorts.

    A row is descriptive only. The same 30-trade minimum used elsewhere applies;
    no cohort automatically changes signal thresholds or strategy weights.
    """
    dimensions = ("market", "timeframe", "strategy", "direction")
    groups = defaultdict(list)
    for record in records:
        key = tuple(_group_key(record, dimension) for dimension in dimensions)
        groups[key].append(record)

    rows = []
    for key, group in sorted(groups.items()):
        row = dict(zip(dimensions, key))
        row["metrics"] = _summarize_group(group)
        rows.append(row)
    return rows


def evaluate_edge(records):
    """Return descriptive performance slices; never infer probability or causality."""
    if not isinstance(records, (list, tuple)):
        raise ValueError("PAPER records must be a list or tuple")
    if any(not isinstance(item, dict) for item in records):
        raise ValueError("Every PAPER record must be an object")

    paper_records = [
        item for item in records
        if item.get("mode") == "PAPER_ONLY"
    ]
    closed_records = [
        item for item in paper_records
        if item.get("status") == "CLOSED"
    ]
    base = _summarize_group(closed_records)
    base.update({
        "paper_records": len(paper_records),
        "open_records": sum(item.get("status") == "OPEN" for item in paper_records),
        "review_required_records": sum(
            item.get("status") == "REVIEW_REQUIRED" for item in paper_records
        ),
        "cost_coverage": _cost_coverage(closed_records),
        "exit_quote_coverage": _exit_quote_coverage(closed_records),
        "round_trip_spread_coverage": _round_trip_spread_coverage(closed_records),
        "exit_quote_dimensions": {
            "market": _exit_quote_coverage_by(closed_records, "market"),
            "timeframe": _exit_quote_coverage_by(closed_records, "timeframe"),
        },
        "dimensions": {},
        "joint_dimensions": _joint_dimension_summaries(closed_records),
        "interpretation": (
            "Descriptive historical PAPER results only. "
            "Confirmation score is not a win probability; small samples are not actionable."
        ),
    })

    for dimension in (
        "market", "timeframe", "strategy", "direction", "regime",
        "confidence_band", "pullback_status", "higher_timeframe_alignment",
    ):
        groups = defaultdict(list)
        for record in closed_records:
            groups[_group_key(record, dimension)].append(record)
        base["dimensions"][dimension] = {
            name: _summarize_group(group)
            for name, group in sorted(groups.items())
        }
    return base


def load_records(filename="performance.json"):
    path = Path(filename)
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        logger.warning("PAPER performance file does not exist: %s", path)
        return []
    if not isinstance(data, list):
        raise ValueError("PAPER performance file must contain a JSON list")
    return data


def main():
    report = evaluate_edge(load_records())
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
