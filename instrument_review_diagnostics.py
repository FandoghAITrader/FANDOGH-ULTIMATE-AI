"""Read-only diagnostics for quarantined PAPER instrument metadata.

This module never changes trade status, releases reserved risk, or authorizes
reopening a REVIEW_REQUIRED position. It only compares the immutable entry
metadata with the currently verified Toobit USDT perpetual contract context.
"""

import math


EXPECTED_INSTRUMENTS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}


def _positive_number(value):
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
        return math.isfinite(number) and number > 0
    except (TypeError, ValueError, OverflowError):
        return False


def audit_instrument_consistency(records, current_contexts):
    """Return field-level mismatch reasons without mutating input records."""
    if not isinstance(records, (list, tuple)):
        raise ValueError("records must be a list or tuple")
    if not isinstance(current_contexts, dict):
        raise ValueError("current_contexts must be a dictionary")

    findings = []
    for record in records:
        if not isinstance(record, dict):
            continue
        market = record.get("market")
        if market not in EXPECTED_INSTRUMENTS:
            continue

        status = record.get("status")
        evaluation_status = record.get("evaluation_status")
        if status == "REVIEW_REQUIRED":
            if evaluation_status != "INSTRUMENT_SOURCE_MISMATCH":
                continue
        elif status != "OPEN":
            continue

        expected_symbol = EXPECTED_INSTRUMENTS[market]
        current = current_contexts.get(market)
        reasons = []

        if not isinstance(current, dict):
            reasons.append("CURRENT_CONTEXT_MISSING")
            current = {}

        current_source = str(current.get("data_source") or "").upper()
        current_symbol = str(current.get("contract_symbol") or "").upper()
        current_type = str(current.get("instrument_type") or "").upper()
        current_multiplier = current.get("contract_multiplier")

        if current_source != "TOOBIT_PERPETUAL":
            reasons.append("CURRENT_SOURCE_MISMATCH")
        if current_symbol != expected_symbol:
            reasons.append("CURRENT_SYMBOL_MISMATCH")
        if current_type != "USDT_PERPETUAL":
            reasons.append("CURRENT_INSTRUMENT_TYPE_MISMATCH")
        if not _positive_number(current_multiplier):
            reasons.append("CURRENT_CONTRACT_MULTIPLIER_INVALID")

        previous = record.get("market_context")
        if not isinstance(previous, dict):
            previous = {}
        position = record.get("position_size")
        if not isinstance(position, dict):
            position = {}

        previous_source = str(previous.get("data_source") or "").upper()
        previous_symbol = str(previous.get("contract_symbol") or "").upper()
        previous_type = str(position.get("instrument_type") or "").upper()
        previous_multiplier = position.get("contract_multiplier")

        if not previous_source:
            reasons.append("ENTRY_SOURCE_MISSING")
        elif previous_source != "TOOBIT_PERPETUAL":
            reasons.append("ENTRY_SOURCE_MISMATCH")

        # Preserve the existing compatibility rule: a missing legacy symbol
        # is acceptable only when the stored source explicitly says perpetual.
        if previous_symbol and previous_symbol != expected_symbol:
            reasons.append("ENTRY_SYMBOL_MISMATCH")
        elif not previous_symbol and previous_source != "TOOBIT_PERPETUAL":
            reasons.append("ENTRY_SYMBOL_UNVERIFIABLE")

        if previous_type != "USDT_PERPETUAL":
            reasons.append("ENTRY_INSTRUMENT_TYPE_MISMATCH")
        if not _positive_number(previous_multiplier):
            reasons.append("ENTRY_CONTRACT_MULTIPLIER_INVALID")
        elif _positive_number(current_multiplier) and not math.isclose(
            float(previous_multiplier),
            float(current_multiplier),
            rel_tol=1e-9,
            abs_tol=1e-12,
        ):
            reasons.append("CONTRACT_MULTIPLIER_CHANGED")

        # A previously quarantined record remains quarantined even if its
        # metadata now matches. Human review is still required.
        if status == "REVIEW_REQUIRED" and not reasons:
            reasons.append("QUARANTINED_RECORD_REQUIRES_MANUAL_REVIEW")

        if reasons:
            position_size = record.get("position_size")
            risk_reserved = (
                position_size.get("risk_budget")
                if isinstance(position_size, dict) else None
            )
            findings.append({
                "signal_id": record.get("id"),
                "market": market,
                "status": status,
                "evaluation_status": evaluation_status,
                "risk_reserved": risk_reserved,
                "reasons": sorted(set(reasons)),
            })

    reason_counts = {}
    market_counts = {}
    for finding in findings:
        market_counts[finding["market"]] = market_counts.get(finding["market"], 0) + 1
        for reason in finding["reasons"]:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

    return {
        "finding_count": len(findings),
        "market_counts": market_counts,
        "reason_counts": reason_counts,
        "findings": findings,
        "read_only": True,
        "risk_reservations_released": False,
    }
