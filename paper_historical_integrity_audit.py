"""Read-only integrity audit for historical PAPER trade lifecycle records.

This audit never edits performance.json and never replays mark-price candles as
traded-contract OHLC. Archived 1m/5m/15m contract candles are used only to detect
possible entry-candle overlap; they cannot prove intrabar event ordering.
"""
import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from paper_metrics import PaperMetrics

EXPECTED_ARCHIVE_MARKETS = {
    "BTC/USD": "BTC_USDT_PERPETUAL",
    "XAU/USD": "XAU_USDT_PERPETUAL",
}
SUPPORTED_ARCHIVE_INTERVALS = {60_000: "1m", 300_000: "5m", 900_000: "15m"}
CURRENT_LIFECYCLE_POLICY_VERSION = 2


def timestamp_ms(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)) or float(value) <= 0:
            return None
        number = int(value)
        return number if number >= 100_000_000_000 else number * 1000
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        numeric = float(text)
        if not math.isfinite(numeric) or numeric <= 0:
            return None
        number = int(numeric)
        return number if number >= 100_000_000_000 else number * 1000
    except (ValueError, OverflowError):
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _positive_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def load_contract_candles(archive_root, market, interval_ms):
    """Load exact Toobit perpetual OHLCV candles; never reads mark-price/spot data."""
    archive_market = EXPECTED_ARCHIVE_MARKETS.get(market)
    interval_name = SUPPORTED_ARCHIVE_INTERVALS.get(interval_ms)
    if not archive_market or not interval_name:
        return {}
    directory = Path(archive_root) / archive_market / interval_name
    candles = {}
    if not directory.is_dir():
        return None
    for path in sorted(directory.glob("*.csv")):
        with path.open("r", encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                stamp = timestamp_ms(row.get("time"))
                high = _positive_number(row.get("high"))
                low = _positive_number(row.get("low"))
                if stamp is None or high is None or low is None or high < low:
                    continue
                candles[stamp] = {"time": stamp, "high": high, "low": low}
    return candles


def _expected_result(record):
    evaluation = str(record.get("evaluation_status") or "").upper()
    highest = record.get("highest_target_hit", 0)
    if isinstance(highest, bool) or not isinstance(highest, int) or not 0 <= highest <= 3:
        return None
    if evaluation == "TP3_TOUCHED":
        return "WIN" if highest == 3 else "__INVALID_STATE__"
    if evaluation in {
        "STOP_LOSS_TOUCHED",
        "STOP_LOSS_TOUCHED_GAP_AWARE",
        "AMBIGUOUS_CANDLE_STOP_FIRST",
        "ENTRY_CANDLE_OVERLAP_CONSERVATIVE_STOP",
    }:
        return "MIXED" if highest > 0 else "LOSS"
    return None


def audit_historical_records(records, archive_root="data/market_history"):
    """Classify historical evidence without changing records or claiming a replay."""
    if not isinstance(records, (list, tuple)):
        raise ValueError("records must be a list or tuple")

    closed = [
        record for record in records
        if isinstance(record, dict) and record.get("status") == "CLOSED"
    ]
    archive_cache = {}
    findings = []
    counts = {
        "closed_records": len(closed),
        "current_policy_records": 0,
        "legacy_policy_records": 0,
        "entry_overlap_candidates": 0,
        "entry_overlap_level_touches": 0,
        "outcome_contradictions": 0,
        "net_cost_funding_complete": 0,
        "net_cost_funding_incomplete": 0,
        "records_with_archived_entry_candle": 0,
    }

    for record in closed:
        reasons = []
        signal_id = record.get("id")
        market = record.get("market")
        policy = record.get("lifecycle_policy_version")
        if (
            isinstance(policy, int) and not isinstance(policy, bool)
            and policy >= CURRENT_LIFECYCLE_POLICY_VERSION
        ):
            counts["current_policy_records"] += 1
        else:
            counts["legacy_policy_records"] += 1
            reasons.append("LEGACY_LIFECYCLE_POLICY_UNVERIFIED")

        expected = _expected_result(record)
        if expected is not None and (
            expected == "__INVALID_STATE__"
            or str(record.get("result") or "").upper() != expected
        ):
            reasons.append("RESULT_EVALUATION_CONTRADICTION")
            counts["outcome_contradictions"] += 1

        entry_time = timestamp_ms(record.get("entry_candle_time"))
        exit_time = timestamp_ms(record.get("exit_candle_time"))
        interval = record.get("candle_interval_ms")
        if (
            isinstance(interval, bool) or not isinstance(interval, (int, float))
            or not math.isfinite(float(interval)) or int(interval) <= 0
            or entry_time is None or exit_time is None
        ):
            reasons.append("LIFECYCLE_TIMESTAMPS_INCOMPLETE")
            interval = None
        else:
            interval = int(interval)

        created_time = timestamp_ms(record.get("created_at"))
        overlap_candidate = (
            created_time is not None
            and entry_time is not None
            and interval is not None
            and entry_time <= created_time < entry_time + interval
        )
        evidence = {"entry_candle_archive": "NOT_CHECKED", "entry_candle_level_touches": []}
        if overlap_candidate:
            counts["entry_overlap_candidates"] += 1
            reasons.append("ENTRY_CANDLE_OVERLAP_CANDIDATE")
            interval_name = SUPPORTED_ARCHIVE_INTERVALS.get(interval)
            if interval_name and market in EXPECTED_ARCHIVE_MARKETS:
                cache_key = (market, interval)
                if cache_key not in archive_cache:
                    archive_cache[cache_key] = load_contract_candles(
                        archive_root, market, interval
                    )
                archived_candles = archive_cache[cache_key]
                if archived_candles is None:
                    evidence["entry_candle_archive"] = (
                        "NO_1M_TRADED_CONTRACT_OHLC_ARCHIVE"
                        if interval == 60_000
                        else "NO_MATCHING_TRADED_CONTRACT_OHLC_ARCHIVE"
                    )
                    reasons.append("ENTRY_CANDLE_ARCHIVE_UNAVAILABLE")
                    candle = None
                else:
                    candle = archived_candles.get(entry_time)
                if candle:
                    counts["records_with_archived_entry_candle"] += 1
                    direction = str(record.get("direction") or "").upper()
                    stop = _positive_number(record.get("stop_loss"))
                    targets = record.get("take_profits")
                    hits = []
                    if direction == "LONG":
                        if stop is not None and candle["low"] <= stop:
                            hits.append("STOP_LOSS")
                        if isinstance(targets, list):
                            hits.extend(
                                f"TP{index}"
                                for index, target in enumerate(targets[:3], 1)
                                if _positive_number(target) is not None
                                and candle["high"] >= float(target)
                            )
                    elif direction == "SHORT":
                        if stop is not None and candle["high"] >= stop:
                            hits.append("STOP_LOSS")
                        if isinstance(targets, list):
                            hits.extend(
                                f"TP{index}"
                                for index, target in enumerate(targets[:3], 1)
                                if _positive_number(target) is not None
                                and candle["low"] <= float(target)
                            )
                    evidence["entry_candle_archive"] = "MATCHED_TOOBIT_PERPETUAL_OHLC"
                    evidence["entry_candle_level_touches"] = hits
                    if hits:
                        counts["entry_overlap_level_touches"] += 1
                        reasons.append("ENTRY_CANDLE_LEVEL_TOUCH_UNVERIFIED")
                    if "STOP_LOSS" in hits and any(item.startswith("TP") for item in hits):
                        reasons.append("ENTRY_CANDLE_STOP_TARGET_AMBIGUITY")
                elif archived_candles is not None:
                    evidence["entry_candle_archive"] = "EXACT_CANDLE_NOT_FOUND"
                    reasons.append("ENTRY_CANDLE_ARCHIVE_GAP")
            else:
                evidence["entry_candle_archive"] = "NO_MATCHING_TRADED_CONTRACT_OHLC_ARCHIVE"
                reasons.append("ENTRY_CANDLE_ARCHIVE_UNAVAILABLE")

        elif interval == 60_000:
            # No overlap candidate; the entry candle does not need intrabar replay.
            evidence["entry_candle_archive"] = "NOT_REQUIRED_NO_ENTRY_OVERLAP"

        net_metrics = PaperMetrics.trade_net_metrics(record)
        if net_metrics is None:
            counts["net_cost_funding_incomplete"] += 1
            reasons.append("NET_COST_OR_FUNDING_NOT_FULLY_VERIFIABLE")
        else:
            counts["net_cost_funding_complete"] += 1

        if reasons:
            findings.append({
                "signal_id": signal_id,
                "market": market,
                "result": record.get("result"),
                "evaluation_status": record.get("evaluation_status"),
                "lifecycle_policy_version": policy,
                "entry_candle_time": entry_time,
                "exit_candle_time": exit_time,
                "candle_interval_ms": interval,
                "reasons": sorted(set(reasons)),
                "evidence": evidence,
            })

    return {
        "audit": "FANDOGH_HISTORICAL_PAPER_INTEGRITY",
        "read_only": True,
        "records_mutated": 0,
        "risk_reservations_released": False,
        "trade_outcomes_rewritten": False,
        "full_intrabar_replay_verified": False,
        "limitation": (
            "The 1m traded-contract OHLC archive begins only when its collector is deployed; "
            "earlier missing coverage cannot be recreated from 1m mark-price candles. "
            "Mark prices are never substituted for traded-contract fills. "
            "A flagged overlap is a review candidate, not proof of a wrong outcome."
        ),
        "counts": counts,
        "finding_count": len(findings),
        "findings": findings,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", default="performance.json")
    parser.add_argument("--archive-root", default="data/market_history")
    parser.add_argument("--output", default="paper_historical_integrity_audit.json")
    args = parser.parse_args()

    with Path(args.state).open("r", encoding="utf-8") as handle:
        records = json.load(handle)
    report = audit_historical_records(records, args.archive_root)
    Path(args.output).write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({key: value for key, value in report.items() if key != "findings"}, ensure_ascii=False, indent=2))
    print(f"Full read-only findings report: {args.output}")


if __name__ == "__main__":
    main()
