"""Read-only research pipeline over encrypted PAPER state and Toobit archives.

No Telegram, exchange credentials, account access, or order execution.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import pandas as pd
from collections import Counter, defaultdict
from pathlib import Path

from paper_metrics import PaperMetrics
from research_optimization_engine import (
    classify_market_regime,
    compare_strategies,
    evaluate_opportunity_outcomes,
    evaluate_paper_trade_paths,
    execution_diagnostics,
    promotion_gate,
)

INTERVAL_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}
MARKET_DIR = {
    "BTC/USD": "BTC_USDT_PERPETUAL",
    "XAU/USD": "XAU_USDT_PERPETUAL",
}
REQUIRED = ("time", "open", "high", "low", "close", "volume")


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _stamp(value):
    if value is None:
        return None
    try:
        number = float(value)
        if not math.isfinite(number):
            return None
        return int(number * 1000 if abs(number) < 100_000_000_000 else number)
    except (TypeError, ValueError, OverflowError):
        from datetime import datetime, timezone
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp() * 1000)
        except (TypeError, ValueError, OverflowError, OSError):
            return None


def load_15m_archive(root: Path, market: str) -> list[dict]:
    directory = root / MARKET_DIR[market] / "15m"
    files = sorted(directory.glob("*.csv"))
    if not files:
        return []
    by_time = {}
    for path in files:
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != REQUIRED:
                raise ValueError(f"ARCHIVE_SCHEMA_INVALID: {path}")
            for row in reader:
                timestamp = _stamp(row["time"])
                values = {key: _number(row[key]) for key in REQUIRED[1:]}
                if timestamp is None or any(value is None for value in values.values()):
                    raise ValueError(f"ARCHIVE_ROW_INVALID: {path}")
                candle = {"time": timestamp, **values}
                if (timestamp <= 0 or timestamp % INTERVAL_MS["15m"] != 0
                        or min(values["open"], values["high"], values["low"], values["close"]) <= 0
                        or values["volume"] < 0
                        or values["high"] < max(values["open"], values["close"], values["low"])
                        or values["low"] > min(values["open"], values["close"])):
                    raise ValueError(f"ARCHIVE_OHLC_INVALID: {path}")
                if timestamp in by_time and by_time[timestamp] != candle:
                    raise ValueError(f"ARCHIVE_CONFLICTING_DUPLICATE: {timestamp}")
                by_time[timestamp] = candle
    rows = [by_time[key] for key in sorted(by_time)]
    if any(b["time"] - a["time"] != INTERVAL_MS["15m"] for a, b in zip(rows, rows[1:])):
        raise ValueError(f"ARCHIVE_COVERAGE_GAP: {market} 15m")
    return rows


def aggregate_timeframe(rows: list[dict], timeframe: str) -> list[dict]:
    if timeframe == "15m":
        return list(rows)
    interval = INTERVAL_MS[timeframe]
    base = INTERVAL_MS["15m"]
    count = interval // base
    groups = defaultdict(list)
    for row in rows:
        groups[(row["time"] // interval) * interval].append(row)
    result = []
    for start, group in sorted(groups.items()):
        group.sort(key=lambda item: item["time"])
        expected = [start + index * base for index in range(count)]
        if [item["time"] for item in group] != expected:
            continue
        result.append({
            "time": start,
            "open": group[0]["open"],
            "high": max(item["high"] for item in group),
            "low": min(item["low"] for item in group),
            "close": group[-1]["close"],
            "volume": sum(item["volume"] for item in group),
        })
    return result


def reconstruct_atr14(candles: list[dict], signal_time: int):
    """Rebuild ATR14 from completed candles up to and including the signal candle."""
    history = [row for row in candles if row["time"] <= signal_time]
    signal_candle = next((row for row in history if row["time"] == signal_time), None)
    if signal_candle is None or len(history) < 14:
        return None, signal_candle
    frame = pd.DataFrame(history)
    previous_close = frame["close"].shift(1)
    true_range = pd.concat([
        frame["high"] - frame["low"],
        (frame["high"] - previous_close).abs(),
        (frame["low"] - previous_close).abs(),
    ], axis=1).max(axis=1)
    atr = true_range.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean().iloc[-1]
    value = _number(atr)
    return (value if value is not None and value > 0 else None), signal_candle


def _latest_context(item):
    context = item.get("latest_context")
    if not isinstance(context, dict):
        context = item.get("context")
    return context if isinstance(context, dict) else {}


def _match_trade(opportunity, trades):
    signal_time = _stamp(opportunity.get("signal_candle_time"))
    for trade in trades:
        if (trade.get("market") == opportunity.get("market")
                and str(trade.get("timeframe") or "").lower() == str(opportunity.get("timeframe") or "").lower()
                and trade.get("direction") == opportunity.get("direction")
                and _stamp(trade.get("signal_candle_time")) == signal_time):
            return trade
    return None


def rejection_reason_category(reason: str) -> str:
    text = str(reason or "").upper()
    if "ADX" in text and "BELOW" in text:
        return "ADX_BELOW_MINIMUM"
    if "STRATEGY VOTES ARE TIED" in text:
        return "STRATEGY_VOTE_TIE"
    if "MARKET STRUCTURE IS RANGING" in text:
        return "RANGING_STRUCTURE"
    if "15M_DIRECTION_NOT_CONFIRMED" in text:
        return "15M_DIRECTION_NOT_CONFIRMED"
    if "1H_DIRECTION_NOT_CONFIRMED" in text:
        return "1H_DIRECTION_NOT_CONFIRMED"
    if "5M_PULLBACK_RECOVERY_NOT_CONFIRMED" in text:
        return "5M_PULLBACK_RECOVERY_NOT_CONFIRMED"
    if "15M_PULLBACK_RECOVERY_NOT_CONFIRMED" in text:
        return "15M_PULLBACK_RECOVERY_NOT_CONFIRMED"
    if "DAILY TREND OPPOSES" in text:
        return "DAILY_TREND_OPPOSITION"
    if "ORDER BLOCK" in text:
        return "ORDER_BLOCK_CONFIRMATION"
    return "OTHER"


def aggregate_rejection_diagnostics(outcomes: list[dict]) -> list[dict]:
    """Summarize rejected-candidate excursions without treating partial windows as final."""
    groups = defaultdict(list)
    rejected_statuses = {
        "REJECTED_DECISION",
        "REJECTED_ENTRY_CONFIRMATION",
        "REJECTED_STRATEGY_VALIDATION",
        "REJECTED_COMPONENT",
        "REJECTED_TIMEFRAME_SUPPORT",
        "REJECTED_RISK_BUDGET",
        "REJECTED_DAILY_LOSS_LIMIT",
    }
    for item in outcomes:
        if not isinstance(item, dict) or item.get("source_status") not in rejected_statuses:
            continue
        key = (
            item.get("market"),
            item.get("timeframe"),
            item.get("source_status"),
            rejection_reason_category(item.get("reason", "")),
            item.get("horizon_candles"),
        )
        groups[key].append(item)
    output = []
    for (market, timeframe, status, reason, horizon), rows in sorted(
        groups.items(), key=lambda pair: tuple(str(value) for value in pair[0])
    ):
        complete = [row for row in rows if row.get("evaluation_status") == "COMPLETE"]
        partial = [row for row in rows if row.get("evaluation_status") == "PARTIAL"]
        pending = [row for row in rows if row.get("evaluation_status") == "PENDING"]
        not_evaluable = [row for row in rows if row.get("evaluation_status") == "NOT_EVALUABLE"]

        def average(items, field):
            values = [_number(row.get(field)) for row in items]
            values = [value for value in values if value is not None]
            return round(sum(values) / len(values), 6) if values else None

        output.append({
            "market": market,
            "timeframe": timeframe,
            "source_status": status,
            "reason_category": reason,
            "horizon_candles": horizon,
            "complete_samples": len(complete),
            "partial_samples": len(partial),
            "pending_samples": len(pending),
            "not_evaluable_samples": len(not_evaluable),
            "mean_mfe_r_complete": average(complete, "mfe_r"),
            "mean_mae_r_complete": average(complete, "mae_r"),
            "mean_mfe_r_partial": average(partial, "mfe_r"),
            "mean_mae_r_partial": average(partial, "mae_r"),
            "interpretation": (
                "COMPLETE_WINDOW_EVIDENCE"
                if complete and not partial
                else "MIXED_COMPLETE_AND_PARTIAL"
                if complete and partial
                else "PRELIMINARY_PARTIAL_ONLY"
                if partial
                else "NO_MEASURABLE_FORWARD_WINDOW"
            ),
        })
    return output



def audit_trade_instrument_provenance(trades):
    """Read-only audit of Toobit perpetual provenance on persisted PAPER trades.

    Missing legacy fields are reported separately from explicit mismatches;
    this function never changes trade state or risk reservations.
    """
    expected_symbols = {
        "BTC/USD": "BTC-SWAP-USDT",
        "XAU/USD": "XAU-SWAP-USDT",
    }
    findings = []
    eligible_statuses = {"OPEN", "CLOSED", "REVIEW_REQUIRED"}
    for trade in trades:
        if not isinstance(trade, dict) or trade.get("status") not in eligible_statuses:
            continue
        market = trade.get("market")
        if market not in expected_symbols:
            continue
        context = trade.get("market_context")
        context = context if isinstance(context, dict) else {}
        position = trade.get("position_size")
        position = position if isinstance(position, dict) else {}
        source = str(context.get("data_source") or "").upper()
        context_symbol = str(context.get("contract_symbol") or "").upper()
        position_symbol = str(position.get("symbol") or "").upper()
        instrument_type = str(position.get("instrument_type") or "").upper()
        multiplier = _number(position.get("contract_multiplier"))
        reasons = []
        missing = []
        if not source:
            missing.append("DATA_SOURCE_MISSING")
        elif source != "TOOBIT_PERPETUAL":
            reasons.append("DATA_SOURCE_MISMATCH")
        if not context_symbol:
            missing.append("CONTEXT_CONTRACT_SYMBOL_MISSING")
        elif context_symbol != expected_symbols[market]:
            reasons.append("CONTEXT_CONTRACT_SYMBOL_MISMATCH")
        if not position_symbol:
            missing.append("POSITION_SYMBOL_MISSING")
        elif position_symbol != expected_symbols[market]:
            reasons.append("POSITION_SYMBOL_MISMATCH")
        if context_symbol and position_symbol and context_symbol != position_symbol:
            reasons.append("CONTEXT_POSITION_SYMBOL_CONFLICT")
        if not instrument_type:
            missing.append("INSTRUMENT_TYPE_MISSING")
        elif instrument_type != "USDT_PERPETUAL":
            reasons.append("INSTRUMENT_TYPE_MISMATCH")
        if multiplier is None or multiplier <= 0:
            missing.append("CONTRACT_MULTIPLIER_MISSING_OR_INVALID")

        if reasons or missing:
            findings.append({
                "trade_id": trade.get("id"),
                "market": market,
                "status": trade.get("status"),
                "classification": "EXPLICIT_MISMATCH" if reasons else "LEGACY_PROVENANCE_INCOMPLETE",
                "mismatch_reasons": sorted(set(reasons)),
                "missing_fields": sorted(set(missing)),
                "expected_contract_symbol": expected_symbols[market],
                "recorded_context_symbol": context_symbol or None,
                "recorded_position_symbol": position_symbol or None,
                "recorded_instrument_type": instrument_type or None,
                "recorded_contract_multiplier": multiplier,
            })

    market_counts = defaultdict(int)
    classification_counts = defaultdict(int)
    reason_counts = defaultdict(int)
    for finding in findings:
        market_counts[finding["market"]] += 1
        classification_counts[finding["classification"]] += 1
        for reason in finding["mismatch_reasons"] + finding["missing_fields"]:
            reason_counts[reason] += 1
    return {
        "audited_trade_count": sum(
            1 for trade in trades
            if isinstance(trade, dict)
            and trade.get("status") in eligible_statuses
            and trade.get("market") in expected_symbols
        ),
        "finding_count": len(findings),
        "market_counts": dict(sorted(market_counts.items())),
        "classification_counts": dict(sorted(classification_counts.items())),
        "reason_counts": dict(sorted(reason_counts.items())),
        "findings": findings,
        "read_only": True,
        "trade_status_changed": False,
        "risk_reservations_changed": False,
    }


def build_research_report(opportunities, trades, archive_root: Path, folds=None):
    if not isinstance(opportunities, list) or not isinstance(trades, list):
        raise ValueError("PAPER_STATE_INVALID")
    candles_by_key = {}
    archive_status = {}
    for market in MARKET_DIR:
        try:
            base = load_15m_archive(archive_root, market)
            candles_by_key[(market, "15m")] = base
            for timeframe in ("1h", "4h"):
                candles_by_key[(market, timeframe)] = aggregate_timeframe(base, timeframe)
            archive_status[market] = {
                "status": "OK" if base else "EMPTY",
                "15m_candles": len(base),
                "1h_candles": len(candles_by_key[(market, "1h")]),
                "4h_candles": len(candles_by_key[(market, "4h")]),
                "first_15m_ms": base[0]["time"] if base else None,
                "last_15m_ms": base[-1]["time"] if base else None,
            }
        except ValueError as error:
            archive_status[market] = {"status": "INVALID", "reason": str(error)}
            for timeframe in ("1h", "4h"):
                candles_by_key[(market, timeframe)] = []

    enriched = []
    for item in opportunities:
        if not isinstance(item, dict):
            continue
        market, timeframe = item.get("market"), str(item.get("timeframe") or "").lower()
        if market not in MARKET_DIR or timeframe not in ("1h", "4h"):
            continue
        context = _latest_context(item)
        record = dict(item)
        record["status"] = item.get("latest_status", item.get("status"))
        record["reason"] = item.get("latest_reason", item.get("reason"))
        record["reference_price"] = _number(context.get("price"))
        record["reference_price_basis"] = "RECORDED_SIGNAL_PRICE" if record["reference_price"] is not None else None
        record["strategy_votes"] = context.get("strategy_votes", [])
        record["risk_distance"] = None
        record["risk_basis"] = None
        matched = _match_trade(item, trades)
        signal_time = _stamp(item.get("signal_candle_time"))
        history = candles_by_key.get((market, timeframe), [])
        signal_candle = next(
            (row for row in history if signal_time is not None and row["time"] == signal_time),
            None,
        )
        record["signal_candle_available"] = signal_candle is not None
        if record["reference_price"] is None and signal_candle is not None:
            record["reference_price"] = float(signal_candle["close"])
            record["reference_price_basis"] = "SIGNAL_CANDLE_CLOSE_PROXY"
        if matched and _number(matched.get("entry")) and _number(matched.get("stop_loss")):
            record["reference_price"] = float(matched["entry"])
            record["reference_price_basis"] = "ACTUAL_PAPER_ENTRY"
            record["risk_distance"] = abs(float(matched["entry"]) - float(matched["stop_loss"]))
            record["risk_basis"] = "ACTUAL_PAPER_SIGNAL_STOP"
        else:
            atr = _number(context.get("atr"))
            if atr is None or atr <= 0:
                atr, reconstructed_signal_candle = reconstruct_atr14(history, signal_time) if signal_time is not None else (None, None)
                if record["reference_price"] is None and reconstructed_signal_candle is not None:
                    record["reference_price"] = float(reconstructed_signal_candle["close"])
                    record["reference_price_basis"] = "SIGNAL_CANDLE_CLOSE_PROXY"
                if atr is not None:
                    record["risk_basis"] = "ARCHIVE_RECONSTRUCTED_ATR14_1_5X"
            else:
                record["risk_basis"] = "RECORDED_ATR14_1_5X"
            if atr is not None and atr > 0:
                record["risk_distance"] = atr * 1.5
        record["expected_first_candle_time"] = (
            signal_time + INTERVAL_MS[timeframe] if signal_time is not None else None
        )
        history = [
            row for row in candles_by_key.get((market, timeframe), [])
            if signal_time is not None and row["time"] <= signal_time
        ]
        regime = classify_market_regime(history, lookback=20)
        record["regime"] = regime.get("regime", "UNKNOWN")
        record["regime_valid"] = regime.get("valid", False)
        record["strategy"] = matched.get("strategy", "FANDOGH_MULTI_FACTOR") if matched else "UNCLASSIFIED_CANDIDATE"
        enriched.append(record)

    evaluable = [
        item for item in enriched
        if archive_status.get(item.get("market"), {}).get("status") == "OK"
    ]
    outcomes = evaluate_opportunity_outcomes(
        evaluable, candles_by_key, horizons=(24, 48, 96)
    )
    trade_path_outcomes = evaluate_paper_trade_paths(trades, candles_by_key)
    instrument_provenance = audit_trade_instrument_provenance(trades)

    closed = []
    for trade in trades:
        if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
            continue
        row = dict(trade)
        gross_r = PaperMetrics.trade_r_multiple(trade)
        net = PaperMetrics.trade_net_metrics(trade)
        position = trade.get("position_size")
        instrument_type = position.get("instrument_type") if isinstance(position, dict) else None
        # PaperMetrics returns a net result for supported Toobit perpetuals only
        # when exact contract sizing, explicit fees/slippage, and complete funding
        # evidence are present. Incomplete perpetual costs stay gross-only.
        net_is_complete = bool(net) and instrument_type == "USDT_PERPETUAL"
        row["gross_r"] = gross_r
        row["net_r"] = net.get("net_r") if net_is_complete else None
        row["fees"] = net.get("fees") if net else None
        row["slippage_cost"] = net.get("slippage_cost") if net else None
        market = row.get("market")
        timeframe = str(row.get("timeframe") or "").lower()
        signal_time = _stamp(row.get("signal_candle_time"))
        history = [
            candle for candle in candles_by_key.get((market, timeframe), [])
            if signal_time is not None and candle["time"] <= signal_time
        ]
        regime = classify_market_regime(history, lookback=20)
        row["regime"] = regime.get("regime", "UNKNOWN")
        row["expected_entry"] = None
        row["actual_entry"] = row.get("entry")
        closed.append(row)

    execution = execution_diagnostics(closed)
    strategy = compare_strategies(closed, minimum_sample=30)
    gate = promotion_gate(folds or [])
    status_counts = defaultdict(int)
    audit_event_status_counts = defaultdict(int)
    approved_event_opportunity_ids = set()
    approved_latest_opportunity_ids = set()
    approved_event_trade_matches = set()
    registration_event_status_counts = defaultdict(int)
    registered_opportunity_ids = set()
    registration_rejected_opportunity_ids = set()
    outcome_counts = defaultdict(int)
    for item in enriched:
        latest_status = str(item.get("latest_status", item.get("status", "UNKNOWN")))
        status_counts[latest_status] += 1
        if latest_status == "APPROVED_PAPER_SIGNAL":
            approved_latest_opportunity_ids.add(item.get("opportunity_id"))
        events = item.get("events", [])
        if isinstance(events, list):
            for event in events:
                if not isinstance(event, dict):
                    continue
                event_status = str(event.get("status", "UNKNOWN"))
                audit_event_status_counts[event_status] += 1
                if event_status == "APPROVED_PAPER_SIGNAL":
                    opportunity_id = item.get("opportunity_id")
                    approved_event_opportunity_ids.add(opportunity_id)
                    if _match_trade(item, trades):
                        approved_event_trade_matches.add(opportunity_id)
                if event_status in (
                    "PAPER_SIGNAL_REGISTERED",
                    "PAPER_SIGNAL_REGISTRATION_REJECTED",
                ):
                    registration_event_status_counts[event_status] += 1
                    opportunity_id = item.get("opportunity_id")
                    if event_status == "PAPER_SIGNAL_REGISTERED":
                        registered_opportunity_ids.add(opportunity_id)
                    else:
                        registration_rejected_opportunity_ids.add(opportunity_id)

    approved_without_registered_trade = sorted(
        opportunity_id for opportunity_id in approved_event_opportunity_ids
        if opportunity_id not in registered_opportunity_ids
    )
    trade_keys_with_approval = {
        (
            trade.get("market"),
            str(trade.get("timeframe") or "").lower(),
            trade.get("direction"),
            _stamp(trade.get("signal_candle_time")),
        )
        for item in enriched
        if any(
            isinstance(event, dict)
            and event.get("status") == "APPROVED_PAPER_SIGNAL"
            for event in item.get("events", [])
        )
        for trade in trades
        if _match_trade(item, [trade]) is not None
    }
    trades_without_approval_by_timeframe = defaultdict(int)
    for trade in trades:
        trade_key = (
            trade.get("market"),
            str(trade.get("timeframe") or "").lower(),
            trade.get("direction"),
            _stamp(trade.get("signal_candle_time")),
        )
        if trade_key not in trade_keys_with_approval:
            trades_without_approval_by_timeframe[
                str(trade.get("timeframe") or "UNKNOWN").lower()
            ] += 1

    for item in outcomes:
        outcome_counts[item.get("evaluation_status", "UNKNOWN")] += 1

    vote_groups = defaultdict(lambda: {"observations": 0, "aligned": 0, "mean_mfe_r_values": [], "mean_mae_r_values": []})
    for outcome in outcomes:
        if outcome.get("evaluation_status") != "COMPLETE":
            continue
        votes = outcome.get("strategy_votes", [])
        if not isinstance(votes, list):
            continue
        for vote in votes:
            if not isinstance(vote, dict):
                continue
            name = str(vote.get("name") or "UNKNOWN")
            vote_direction = str(vote.get("direction") or "UNKNOWN")
            key = (name, vote_direction, outcome.get("horizon_candles"))
            group = vote_groups[key]
            group["observations"] += 1
            if vote_direction == outcome.get("direction"):
                group["aligned"] += 1
            if _number(outcome.get("mfe_r")) is not None:
                group["mean_mfe_r_values"].append(float(outcome["mfe_r"]))
            if _number(outcome.get("mae_r")) is not None:
                group["mean_mae_r_values"].append(float(outcome["mae_r"]))
    strategy_vote_outcomes = [
        {
            "strategy": key[0], "vote_direction": key[1], "horizon_candles": key[2],
            "observations": value["observations"], "direction_aligned_count": value["aligned"],
            "direction_alignment_rate": round(value["aligned"] / value["observations"], 4),
            "mean_mfe_r": round(sum(value["mean_mfe_r_values"]) / len(value["mean_mfe_r_values"]), 6) if value["mean_mfe_r_values"] else None,
            "mean_mae_r": round(sum(value["mean_mae_r_values"]) / len(value["mean_mae_r_values"]), 6) if value["mean_mae_r_values"] else None,
        }
        for key, value in sorted(vote_groups.items())
    ]

    return {
        "schema_version": 1,
        "mode": "READ_ONLY_PAPER_RESEARCH",
        "production_policy_changed": False,
        "automatic_promotion": False,
        "archive": archive_status,
        "counts": {
            "opportunities": len(enriched),
            "closed_paper_trades": len(closed),
            "opportunity_statuses": dict(sorted(status_counts.items())),
            "audit_event_statuses": dict(sorted(audit_event_status_counts.items())),
            "approved_latest_opportunities": len(approved_latest_opportunity_ids),
            "approved_historical_opportunities": len(approved_event_opportunity_ids),
            "approved_historical_opportunities_with_trade_match": len(approved_event_trade_matches),
            "approved_opportunities_without_registration_event": len(approved_without_registered_trade),
            "paper_registration_events": dict(sorted(registration_event_status_counts.items())),
            "paper_registered_opportunities": len(registered_opportunity_ids),
            "paper_registration_rejected_opportunities": len(registration_rejected_opportunity_ids),
            "trades_without_matching_approved_opportunity_by_timeframe": dict(sorted(trades_without_approval_by_timeframe.items())),
            "outcome_statuses": dict(sorted(outcome_counts.items())),
        },
        "opportunity_outcomes": outcomes,
        "paper_trade_path_outcomes": trade_path_outcomes,
        "instrument_provenance_diagnostics": instrument_provenance,
        "paper_trade_path_counts": dict(sorted(
            Counter(
                item.get("evaluation_status", "UNKNOWN")
                for item in trade_path_outcomes
            ).items()
        )),
        "rejection_diagnostics": aggregate_rejection_diagnostics(outcomes),
        "execution_diagnostics": execution,
        "strategy_comparison": strategy,
        "strategy_vote_outcomes": {
            "groups": strategy_vote_outcomes,
            "interpretation": "Descriptive alignment of component votes with subsequent market excursions; not isolated strategy P&L or causal attribution.",
        },
        "promotion_gate": gate,
        "limitations": [
            "Recorded or archive-reconstructed ATR14 1.5x units are proxies, not historical stored stops.",
            "Legacy opportunities without a stored price and ATR remain NOT_EVALUABLE.",
            "Entry slippage cannot be measured until expected and actual fill prices are both recorded.",
            "Opportunity outcomes are withheld when the first archived candle is not exactly the next candle after the signal timeframe closes.",
            "Perpetual funding is excluded unless complete funding evidence is available.",
            "Promotion remains blocked until genuine out-of-sample fold summaries are supplied.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description="Build a read-only FANDOGH research report")
    parser.add_argument("--archive-dir", default="data/market_history")
    parser.add_argument("--opportunities", default="opportunities.json")
    parser.add_argument("--performance", default="performance.json")
    parser.add_argument("--folds", default="research_folds.json")
    parser.add_argument("--output", default="research_report.json")
    args = parser.parse_args()

    def load_json(path, expected):
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
        if not isinstance(value, expected):
            raise ValueError(f"INVALID_JSON_STRUCTURE: {path}")
        return value

    opportunities = load_json(args.opportunities, list)
    trades = load_json(args.performance, list)
    folds = load_json(args.folds, list) if Path(args.folds).is_file() else []
    report = build_research_report(opportunities, trades, Path(args.archive_dir), folds)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(output)
    print(json.dumps({
        "mode": report["mode"],
        "opportunities": report["counts"]["opportunities"],
        "closed_paper_trades": report["counts"]["closed_paper_trades"],
        "outcomes": report["counts"]["outcome_statuses"],
        "promotion_eligible": report["promotion_gate"]["eligible_for_human_review"],
        "output": str(output),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
