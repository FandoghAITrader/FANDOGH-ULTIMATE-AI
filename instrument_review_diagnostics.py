"""Read-only diagnostics for quarantined PAPER instrument metadata.

No trade status is changed, no risk is released, and no quarantined record is
authorized for reopening. Historical entry evidence is assessed separately
from the current exchange contract context.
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
    """Return immutable-entry and current-contract diagnostics without mutation."""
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
        current_reasons = []

        if not isinstance(current, dict):
            current_reasons.append("CURRENT_CONTEXT_MISSING")
            current = {}

        current_source = str(current.get("data_source") or "").upper()
        current_symbol = str(current.get("contract_symbol") or "").upper()
        current_type = str(current.get("instrument_type") or "").upper()
        current_multiplier = current.get("contract_multiplier")

        if current_source != "TOOBIT_PERPETUAL":
            current_reasons.append("CURRENT_SOURCE_MISMATCH")
        if current_symbol != expected_symbol:
            current_reasons.append("CURRENT_SYMBOL_MISMATCH")
        if current_type != "USDT_PERPETUAL":
            current_reasons.append("CURRENT_INSTRUMENT_TYPE_MISMATCH")
        if not _positive_number(current_multiplier):
            current_reasons.append("CURRENT_CONTRACT_MULTIPLIER_INVALID")

        previous = record.get("market_context")
        if not isinstance(previous, dict):
            previous = {}
        position = record.get("position_size")
        if not isinstance(position, dict):
            position = {}

        previous_source = str(previous.get("data_source") or "").upper()
        previous_symbol = str(previous.get("contract_symbol") or "").upper()
        context_type = str(previous.get("instrument_type") or "").upper()
        position_symbol = str(position.get("symbol") or "").upper()
        position_type = str(position.get("instrument_type") or "").upper()
        quantity_unit = str(position.get("quantity_unit") or "").upper()
        sizing_mode = str(position.get("sizing_mode") or "").upper()
        context_multiplier = previous.get("contract_multiplier")
        position_multiplier = position.get("contract_multiplier")

        if previous_source != "TOOBIT_PERPETUAL":
            reasons.append(
                "ENTRY_SOURCE_MISSING" if not previous_source
                else "ENTRY_SOURCE_MISMATCH"
            )
        if previous_symbol != expected_symbol:
            reasons.append(
                "ENTRY_SYMBOL_UNVERIFIABLE" if not previous_symbol
                else "ENTRY_SYMBOL_MISMATCH"
            )
        if position_symbol != expected_symbol:
            reasons.append("ENTRY_POSITION_SYMBOL_MISMATCH")
        if context_type != "USDT_PERPETUAL":
            reasons.append("ENTRY_CONTEXT_INSTRUMENT_TYPE_MISMATCH")
        if position_type != "USDT_PERPETUAL":
            reasons.append("ENTRY_INSTRUMENT_TYPE_MISMATCH")
        if quantity_unit != "CONTRACTS":
            reasons.append("ENTRY_QUANTITY_UNIT_MISMATCH")
        if sizing_mode != "PAPER_ONLY_EXCHANGE_RULES":
            reasons.append("ENTRY_SIZING_MODE_MISMATCH")

        if not _positive_number(context_multiplier):
            reasons.append("ENTRY_CONTEXT_CONTRACT_MULTIPLIER_INVALID")
        if not _positive_number(position_multiplier):
            reasons.append("ENTRY_CONTRACT_MULTIPLIER_INVALID")
        elif _positive_number(context_multiplier) and not math.isclose(
            float(context_multiplier), float(position_multiplier),
            rel_tol=1e-9, abs_tol=1e-12,
        ):
            reasons.append("ENTRY_CONTEXT_POSITION_MULTIPLIER_MISMATCH")

        # Current exchange rules are a comparison only. They cannot prove
        # what the historical contract multiplier was at the entry timestamp.
        if (
            _positive_number(position_multiplier)
            and _positive_number(current_multiplier)
            and not math.isclose(
                float(position_multiplier), float(current_multiplier),
                rel_tol=1e-9, abs_tol=1e-12,
            )
        ):
            current_reasons.append("CONTRACT_MULTIPLIER_CHANGED")

        historical_verified = not reasons
        if status == "REVIEW_REQUIRED":
            reasons.append("QUARANTINED_RECORD_REQUIRES_MANUAL_REVIEW")

        all_reasons = sorted(set(reasons + current_reasons))
        if all_reasons:
            findings.append({
                "signal_id": record.get("id"),
                "market": market,
                "status": status,
                "evaluation_status": evaluation_status,
                "risk_reserved": position.get("risk_budget"),
                "historical_entry_metadata": (
                    "INTERNALLY_CONSISTENT" if historical_verified
                    else "INCOMPLETE_OR_MISMATCHED"
                ),
                "current_contract_comparison": (
                    "MISMATCH_OR_UNAVAILABLE" if current_reasons
                    else "MATCHES_CURRENT_CONTEXT"
                ),
                "historical_entry_metadata_details": {
                    "data_source": previous.get("data_source"),
                    "contract_symbol": previous.get("contract_symbol"),
                    "instrument_type": previous.get("instrument_type"),
                    "contract_multiplier": previous.get("contract_multiplier"),
                    "position_symbol": position.get("symbol"),
                    "position_instrument_type": position.get("instrument_type"),
                    "quantity_unit": position.get("quantity_unit"),
                    "sizing_mode": position.get("sizing_mode"),
                    "position_contract_multiplier": position.get("contract_multiplier"),
                },
                "current_contract_details": {
                    "data_source": current.get("data_source"),
                    "contract_symbol": current.get("contract_symbol"),
                    "instrument_type": current.get("instrument_type"),
                    "contract_multiplier": current.get("contract_multiplier"),
                },
                "reasons": all_reasons,
            })

    reason_counts = {}
    market_counts = {}
    historical_counts = {}
    for finding in findings:
        market = finding["market"]
        market_counts[market] = market_counts.get(market, 0) + 1
        historical = finding["historical_entry_metadata"]
        historical_counts[historical] = historical_counts.get(historical, 0) + 1
        for reason in finding["reasons"]:
            reason_counts[reason] = reason_counts.get(reason, 0) + 1

    return {
        "finding_count": len(findings),
        "market_counts": market_counts,
        "historical_entry_metadata_counts": historical_counts,
        "reason_counts": reason_counts,
        "findings": findings,
        "read_only": True,
        "risk_reservations_released": False,
        "quarantined_positions_reopened": False,
    }
