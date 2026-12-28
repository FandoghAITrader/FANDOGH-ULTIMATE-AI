"""Read-only audit of encrypted PAPER instrument records against Toobit Futures."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from instrument_review_diagnostics import audit_instrument_consistency
from market_data import fetch_market_rules

MARKETS = ("BTC/USD", "XAU/USD")


def build_current_contexts(fetch_rules=fetch_market_rules):
    """Fetch exact current Toobit perpetual metadata without requesting candles."""
    contexts, errors = {}, {}
    for market in MARKETS:
        try:
            rules = fetch_rules(market, force_refresh=True)
            if not isinstance(rules, dict):
                raise ValueError("Toobit returned invalid contract rules")
            contexts[market] = {
                "data_source": "TOOBIT_PERPETUAL",
                "contract_symbol": rules.get("symbol"),
                "instrument_type": rules.get("instrument_type"),
                "contract_multiplier": rules.get("contract_multiplier"),
            }
        except Exception as error:
            contexts[market] = None
            errors[market] = type(error).__name__ + ": " + str(error)
    return contexts, errors


def audit_records(records, fetch_rules=fetch_market_rules):
    contexts, errors = build_current_contexts(fetch_rules)
    return audit_instrument_consistency(records, contexts), errors


def main():
    state_path = Path("performance.json")
    if not state_path.is_file():
        raise RuntimeError("Restored PAPER performance.json is missing")
    with state_path.open("r", encoding="utf-8") as handle:
        records = json.load(handle)
    if not isinstance(records, list):
        raise RuntimeError("PAPER performance state must be a JSON list")

    result, errors = audit_records(records)
    print("FANDOGH READ-ONLY PAPER INSTRUMENT AUDIT")
    print("No state changes, trade transitions, or risk releases are performed.")
    print("Current Toobit metadata errors: " + json.dumps(errors, ensure_ascii=False))
    summary = {
        "finding_count": result["finding_count"],
        "market_counts": result["market_counts"],
        "historical_entry_metadata_counts": result["historical_entry_metadata_counts"],
        "reason_counts": result["reason_counts"],
        "read_only": result["read_only"],
        "risk_reservations_released": result["risk_reservations_released"],
        "quarantined_positions_reopened": result["quarantined_positions_reopened"],
    }
    print("Audit summary: " + json.dumps(summary, ensure_ascii=False))
    for finding in result["findings"]:
        print("INSTRUMENT_FINDING " + json.dumps(finding, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
