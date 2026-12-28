"""Measure PAPER crisis-guard effectiveness without inventing counterfactual fills.

This evaluator compares actual risk-scaled PAPER exposure with a clearly
labelled full-risk counterfactual for executed trades. It also counts
crisis-blocked opportunities, but never claims those would have won or lost:
the current opportunity audit does not retain a forward price path for them.
"""
import argparse
import json
import logging
from collections import defaultdict
from pathlib import Path

from paper_metrics import PaperMetrics

logger = logging.getLogger("FANDOGH_CRISIS_EFFECTIVENESS")

MIN_EXPLORATORY_SAMPLE = 10
MIN_ACTIONABLE_SAMPLE = 30
CRISIS_REJECTION_STATUSES = {
    "REJECTED_MARKET_STRESS",
    "REJECTED_GLOBAL_CRISIS",
    "REJECTED_GLOBAL_MACRO",
}


def _label(value):
    if value is None:
        return "UNKNOWN"
    text = str(value).strip().upper()
    return text if text else "UNKNOWN"


def _sample_level(count):
    if count >= MIN_ACTIONABLE_SAMPLE:
        return "ACTIONABLE_SAMPLE"
    if count >= MIN_EXPLORATORY_SAMPLE:
        return "EXPLORATORY_ONLY"
    return "INSUFFICIENT_SAMPLE"


def _number(value):
    return PaperMetrics.number(value)


def _trade_diagnostics(record):
    context = record.get("market_context")
    context = context if isinstance(context, dict) else {}
    position = record.get("position_size")
    position = position if isinstance(position, dict) else {}

    stress = _label(context.get("market_stress_status"))
    macro = _label(context.get("global_macro_status"))
    crisis = _label(context.get("global_crisis_status"))

    multiplier = _number(context.get("environment_risk_multiplier"))
    if multiplier is None:
        multiplier = _number(context.get("global_event_multiplier"))

    measured_r = PaperMetrics.trade_r_multiple(record)
    if multiplier is None or not 0 < multiplier <= 1:
        return {
            "market_stress_status": stress,
            "global_macro_status": macro,
            "global_crisis_status": crisis,
            "risk_multiplier": None,
            "multiplier_valid": False,
            "measured_r": measured_r,
            "counterfactual_status": "MISSING_OR_INVALID_RECORDED_MULTIPLIER",
        }

    risk_budget = _number(position.get("risk_budget"))
    if risk_budget is None or risk_budget <= 0:
        risk_budget = _number(position.get("estimated_stop_loss"))

    if risk_budget is None or risk_budget <= 0 or measured_r is None:
        return {
            "market_stress_status": stress,
            "global_macro_status": macro,
            "global_crisis_status": crisis,
            "risk_multiplier": multiplier,
            "multiplier_valid": True,
            "measured_r": measured_r,
            "actual_risk_budget": risk_budget,
            "counterfactual_status": "INSUFFICIENT_R_OR_RISK_BUDGET",
        }

    full_risk_budget = risk_budget / multiplier
    actual_r_pnl = measured_r * risk_budget
    full_risk_counterfactual_pnl = measured_r * full_risk_budget
    risk_delta = full_risk_budget - risk_budget

    # These are exposure-scaled estimates, not actual exchange fills or
    # realized USDT PnL. They are intentionally kept separate from PaperMetrics.
    estimated_loss_avoided = (
        risk_delta * abs(measured_r) if measured_r < 0 else 0.0
    )
    estimated_profit_not_taken = (
        risk_delta * measured_r if measured_r > 0 else 0.0
    )

    return {
        "market_stress_status": stress,
        "global_macro_status": macro,
        "global_crisis_status": crisis,
        "risk_multiplier": multiplier,
        "multiplier_valid": True,
        "measured_r": measured_r,
        "actual_risk_budget": risk_budget,
        "estimated_full_risk_budget": full_risk_budget,
        "actual_r_scaled_pnl_estimate": actual_r_pnl,
        "full_risk_counterfactual_pnl_estimate": full_risk_counterfactual_pnl,
        "estimated_loss_avoided_vs_full_risk": estimated_loss_avoided,
        "estimated_profit_not_taken_vs_full_risk": estimated_profit_not_taken,
        "counterfactual_status": "RISK_SCALED_ESTIMATE_NOT_REALIZED_PNL",
    }


def _summarize_trades(rows):
    measured = [row for row in rows if row.get("measured_r") is not None]
    count = len(measured)
    wins = sum(1 for row in measured if row["measured_r"] > 0)
    losses = sum(1 for row in measured if row["measured_r"] < 0)
    total_r = sum(row["measured_r"] for row in measured)
    valid_counterfactuals = [
        row for row in measured
        if row.get("counterfactual_status") == "RISK_SCALED_ESTIMATE_NOT_REALIZED_PNL"
    ]
    return {
        "closed_paper_signals": len(rows),
        "measured_signals": count,
        "excluded_signals": len(rows) - count,
        "evidence_level": _sample_level(count),
        "wins": wins,
        "losses": losses,
        "win_rate_percent": round(wins / count * 100, 2) if count else None,
        "average_r": round(total_r / count, 4) if count else None,
        "total_r": round(total_r, 4) if count else None,
        "risk_reduced_trades": sum(
            1 for row in valid_counterfactuals
            if row["risk_multiplier"] < 0.999999
        ),
        "estimated_loss_avoided_vs_full_risk": round(
            sum(row["estimated_loss_avoided_vs_full_risk"] for row in valid_counterfactuals), 8
        ),
        "estimated_profit_not_taken_vs_full_risk": round(
            sum(row["estimated_profit_not_taken_vs_full_risk"] for row in valid_counterfactuals), 8
        ),
        "counterfactual_sample": len(valid_counterfactuals),
        "counterfactual_interpretation": (
            "Exposure-scaled arithmetic using measured trade R and recorded risk budget. "
            "Not realized PnL, not an execution simulation, and not proof that the guard "
            "prevented a loss."
        ),
    }


def _opportunity_summary(opportunities):
    if not isinstance(opportunities, list):
        raise ValueError("Opportunities must be a list")
    total = 0
    blocked = defaultdict(int)
    blocked_by_market = defaultdict(int)
    blocked_by_timeframe = defaultdict(int)
    missing_forward_outcome = 0
    for item in opportunities:
        if not isinstance(item, dict):
            continue
        total += 1
        events = item.get("events", [])
        statuses = []
        if isinstance(events, list):
            statuses.extend(
                _label(event.get("status"))
                for event in events if isinstance(event, dict)
            )
        statuses.append(_label(item.get("latest_status")))
        matched = sorted(set(statuses) & CRISIS_REJECTION_STATUSES)
        for status in matched:
            blocked[status] += 1
            blocked_by_market[f'{item.get("market", "UNKNOWN")}|{status}'] += 1
            blocked_by_timeframe[f'{item.get("timeframe", "UNKNOWN")}|{status}'] += 1
        if matched:
            # The audit trail has no complete future OHLC path attached to a
            # blocked setup, so its missed-opportunity outcome is unknowable.
            missing_forward_outcome += 1

    return {
        "audited_opportunities": total,
        "crisis_guard_rejected_opportunities": sum(blocked.values()),
        "rejection_status_counts": dict(sorted(blocked.items())),
        "rejections_by_market": dict(sorted(blocked_by_market.items())),
        "rejections_by_timeframe": dict(sorted(blocked_by_timeframe.items())),
        "blocked_opportunities_without_forward_outcome": missing_forward_outcome,
        "overfilter_assessment": "NOT_MEASURABLE_WITHOUT_FORWARD_PRICE_PATH",
        "overfilter_note": (
            "A rejected setup is not labelled a missed winner or a saved loss. "
            "The audit must retain post-rejection Futures candles and replay the "
            "original entry/SL/TP rules before this can be evaluated."
        ),
    }


def evaluate_crisis_effectiveness(records, opportunities=None):
    """Return descriptive crisis-guard effectiveness metrics for PAPER data only."""
    if not isinstance(records, list):
        raise ValueError("Records must be a list")

    paper = [
        record for record in records
        if isinstance(record, dict) and record.get("mode") == "PAPER_ONLY"
    ]
    closed = [
        record for record in paper if record.get("status") == "CLOSED"
    ]

    diagnostics = []
    by_stress = defaultdict(list)
    by_macro = defaultdict(list)
    by_crisis = defaultdict(list)
    by_market = defaultdict(list)
    for record in closed:
        row = _trade_diagnostics(record)
        diagnostics.append(row)
        by_stress[row["market_stress_status"]].append(row)
        by_macro[row["global_macro_status"]].append(row)
        by_crisis[row["global_crisis_status"]].append(row)
        by_market[_label(record.get("market"))].append(row)

    reduced = [
        row for row in diagnostics
        if row.get("risk_multiplier") is not None
        and row["risk_multiplier"] < 0.999999
    ]
    normal = [
        row for row in diagnostics
        if row.get("risk_multiplier") is not None
        and row["risk_multiplier"] >= 0.999999
    ]
    valid_counterfactuals = [
        row for row in diagnostics
        if row.get("counterfactual_status") == "RISK_SCALED_ESTIMATE_NOT_REALIZED_PNL"
    ]

    return {
        "mode": "PAPER_ONLY",
        "paper_records": len(paper),
        "closed_paper_signals": len(closed),
        "measured_closed_signals": sum(
            1 for row in diagnostics if row.get("measured_r") is not None
        ),
        "risk_reduced_closed_signals": len(reduced),
        "normal_risk_closed_signals": len(normal),
        "overall": _summarize_trades(diagnostics),
        "by_market_stress_status": {
            key: _summarize_trades(value)
            for key, value in sorted(by_stress.items())
        },
        "by_global_macro_status": {
            key: _summarize_trades(value)
            for key, value in sorted(by_macro.items())
        },
        "by_global_crisis_status": {
            key: _summarize_trades(value)
            for key, value in sorted(by_crisis.items())
        },
        "by_market": {
            key: _summarize_trades(value)
            for key, value in sorted(by_market.items())
        },
        "risk_reduction_counterfactual": {
            "eligible_trades": len(valid_counterfactuals),
            "estimated_loss_avoided_vs_full_risk": round(
                sum(row["estimated_loss_avoided_vs_full_risk"] for row in valid_counterfactuals), 8
            ),
            "estimated_profit_not_taken_vs_full_risk": round(
                sum(row["estimated_profit_not_taken_vs_full_risk"] for row in valid_counterfactuals), 8
            ),
            "interpretation": (
                "Hypothetical scaling comparison only. It applies the observed trade R "
                "to the recorded risk budget and a reconstructed unscaled budget. "
                "It does not establish causality or represent actual realized PnL."
            ),
        },
        "opportunity_filtering": _opportunity_summary(\n            opportunities if opportunities is not None else []\n        ),
        "limitations": [
            "No live orders; all records must be PAPER_ONLY.",
            "Only closed trades with measurable R are included in outcome statistics.",
            "The evaluator cannot determine outcomes of rejected opportunities without a saved forward Futures price path.",
            "Small samples are labelled insufficient and must not drive automatic threshold changes.",
            "Risk reduction estimates are not actual fills, fees, funding, or realized USDT PnL.",
        ],
    }


def evaluate_files(performance_path="performance.json", opportunities_path="opportunities.json"):
    performance_file = Path(performance_path)
    opportunity_file = Path(opportunities_path)
    records = json.loads(performance_file.read_text(encoding="utf-8"))
    opportunities = (
        json.loads(opportunity_file.read_text(encoding="utf-8"))
        if opportunity_file.exists() else []
    )
    return evaluate_crisis_effectiveness(records, opportunities)


def main():
    parser = argparse.ArgumentParser(description="Evaluate FANDOGH PAPER crisis-guard effectiveness")
    parser.add_argument("--performance", default="performance.json")
    parser.add_argument("--opportunities", default="opportunities.json")
    args = parser.parse_args()
    report = evaluate_files(args.performance, args.opportunities)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
