"""Read-only research report from encrypted PAPER state and verified Toobit archives.

No network, Telegram, account access, order execution, or production-policy changes.
"""
from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from research_optimization_engine import (
    classify_market_regime,
    evaluate_opportunity_outcomes,
    execution_diagnostics,
    compare_strategies,
    promotion_gate,
)

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT / "data" / "market_history"
MARKET_DIRS = {
    "BTC/USD": "BTC_USDT_SPOT",
    "XAU/USD": "XAU_USDT_PERPETUAL",
}
INTERVAL_MS = {"5m": 300_000, "15m": 900_000}
SIGNAL_TIMEFRAME_MS = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}


def to_ms(value):
    if value is None:
        return None
    try:
        number = float(value)
        if abs(number) < 100_000_000_000:
            number *= 1000
        return int(number)
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except (TypeError, ValueError, OverflowError):
        return None


def load_archive(market, interval="15m"):
    if market not in MARKET_DIRS or interval not in INTERVAL_MS:
        raise ValueError("Unsupported archive feed")
    directory = ARCHIVE / MARKET_DIRS[market] / interval
    files = sorted(directory.glob("*.csv"))
    if not files:
        raise RuntimeError(f"ARCHIVE_MISSING: {market} {interval}")
    by_time = {}
    for path in files:
        with path.open("r", newline="", encoding="utf-8") as handle:
            for raw in csv.DictReader(handle):
                try:
                    row = {
                        "time": int(raw["time"]),
                        "open": float(raw["open"]),
                        "high": float(raw["high"]),
                        "low": float(raw["low"]),
                        "close": float(raw["close"]),
                        "volume": float(raw["volume"]),
                    }
                except (KeyError, TypeError, ValueError) as exc:
                    raise RuntimeError(f"ARCHIVE_INVALID_ROW: {path}") from exc
                if (min(row["open"], row["high"], row["low"], row["close"]) <= 0
                        or row["high"] < max(row["open"], row["close"], row["low"])
                        or row["low"] > min(row["open"], row["close"])):
                    raise RuntimeError(f"ARCHIVE_INVALID_OHLC: {path}")
                if row["time"] in by_time:
                    raise RuntimeError(f"ARCHIVE_DUPLICATE_TIMESTAMP: {market} {row['time']}")
                by_time[row["time"]] = row
    rows = [by_time[key] for key in sorted(by_time)]
    step = INTERVAL_MS[interval]
    gaps = [(a["time"], b["time"]) for a, b in zip(rows, rows[1:])
            if b["time"] - a["time"] != step]
    if gaps:
        first = datetime.fromtimestamp(gaps[0][0] / 1000, timezone.utc).isoformat()
        raise RuntimeError(f"ARCHIVE_COVERAGE_GAP: {market} {interval} after {first}")
    return rows


def load_json_list(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"RESEARCH_STATE_UNAVAILABLE: {path.name}") from exc
    if not isinstance(data, list):
        raise RuntimeError(f"RESEARCH_STATE_INVALID: {path.name}")
    return data


def opportunity_status_counts(opportunities):
    counts = Counter()
    for item in opportunities:
        if isinstance(item, dict):
            counts[str(item.get("latest_status") or "UNKNOWN")] += 1
    return dict(sorted(counts.items()))


def _strategy_vote_observations(opportunities):
    counts = Counter()
    directions = Counter()
    for item in opportunities:
        context = item.get("latest_context") if isinstance(item, dict) else None
        votes = context.get("strategy_votes", []) if isinstance(context, dict) else []
        if not isinstance(votes, list):
            continue
        for vote in votes:
            if not isinstance(vote, dict):
                continue
            name = str(vote.get("name") or "UNKNOWN")
            direction = str(vote.get("direction") or "UNKNOWN")
            counts[name] += 1
            directions[(name, direction)] += 1
    return {
        "total_vote_observations": sum(counts.values()),
        "by_strategy": dict(sorted(counts.items())),
        "by_strategy_direction": [
            {"strategy": name, "direction": direction, "observations": count}
            for (name, direction), count in sorted(directions.items())
        ],
        "interpretation": "Vote frequencies are descriptive only; they do not attribute realized P&L to individual strategy components.",
    }


def build_research_report(opportunities, trades, candles_by_market, observed_at=None):
    candle_map = {}
    normalized_opportunities = []
    regimes = Counter()
    risk_sources = Counter()
    timeframe_counts = Counter()

    trade_index = {}
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        key = (trade.get("market"), trade.get("direction"),
               str(trade.get("timeframe") or "").lower(),
               str(trade.get("signal_candle_time") or ""))
        trade_index[key] = trade

    for market, candles in candles_by_market.items():
        candle_map[market] = candles

    for item in opportunities:
        if not isinstance(item, dict):
            continue
        market = item.get("market")
        timeframe = str(item.get("timeframe") or "").lower()
        duration = SIGNAL_TIMEFRAME_MS.get(timeframe)
        signal_open = to_ms(item.get("signal_candle_time"))
        context = item.get("latest_context") if isinstance(item.get("latest_context"), dict) else {}
        key = (market, item.get("direction"), timeframe,
               str(item.get("signal_candle_time") or ""))
        matching_trade = trade_index.get(key)
        reference = context.get("price")
        risk_distance = context.get("atr")
        risk_source = "ATR_PROXY"
        if matching_trade and matching_trade.get("entry") is not None:
            reference = matching_trade.get("entry")
            try:
                risk_distance = abs(float(matching_trade["entry"]) - float(matching_trade["stop_loss"]))
                risk_source = "ACTUAL_PAPER_STOP"
            except (KeyError, TypeError, ValueError):
                pass
        normalized = {
            "opportunity_id": item.get("opportunity_id"),
            "market": market,
            "timeframe": timeframe,
            "direction": item.get("direction"),
            "signal_candle_time": (signal_open + duration - 1) if signal_open is not None and duration else None,
            "expected_first_candle_time": (signal_open + duration) if signal_open is not None and duration else None,
            "reference_price": reference,
            "risk_distance": risk_distance,
            "status": item.get("latest_status"),
            "latest_reason": item.get("latest_reason"),
            "reason": item.get("latest_reason"),
            "strategy": matching_trade.get("strategy") if matching_trade else "FANDOGH_MULTI_FACTOR",
            "risk_source": risk_source,
        }
        normalized_opportunities.append(normalized)
        timeframe_counts[timeframe or "UNKNOWN"] += 1
        risk_sources[risk_source if risk_distance is not None else "MISSING_RISK"] += 1

        rows = candle_map.get(market, [])
        if signal_open is not None and duration:
            close_boundary = signal_open + duration
            prior = [row for row in rows if row["time"] + INTERVAL_MS["15m"] <= close_boundary]
            regime = classify_market_regime(prior[-40:])
            regime_name = regime.get("regime", "UNKNOWN")
            normalized["regime"] = regime_name
            regimes[regime_name] += 1

    candles_by_key = {}
    for item in normalized_opportunities:
        market, timeframe = item["market"], item["timeframe"]
        if timeframe in SIGNAL_TIMEFRAME_MS:
            # 15m is the verified, longer-coverage base archive. Horizons are
            # explicitly counts of 15m candles, not signal-timeframe candles.
            candles_by_key[(market, timeframe)] = candle_map.get(market, [])

    outcomes = evaluate_opportunity_outcomes(
        normalized_opportunities, candles_by_key, horizons=(24, 48, 96)
    )
    complete = [row for row in outcomes if row.get("evaluation_status") == "COMPLETE"]
    pending = sum(row.get("evaluation_status") == "PENDING" for row in outcomes)
    not_evaluable = sum(row.get("evaluation_status") == "NOT_EVALUABLE" for row in outcomes)
    partial = sum(row.get("evaluation_status") == "PARTIAL" for row in outcomes)
    outcome_reason_counts = Counter(
        str(row.get("reason") or "NO_REASON")
        for row in outcomes if row.get("evaluation_status") == "NOT_EVALUABLE"
    )

    gross_trade_rows = []
    comparison_rows = []
    execution_rows = []
    for trade in trades:
        if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
            continue
        try:
            entry, stop, exit_price = map(float, (
                trade["entry"], trade["stop_loss"], trade["exit_price"]
            ))
            risk = abs(entry - stop)
            if risk <= 0:
                continue
            signed = exit_price - entry if trade.get("direction") == "LONG" else entry - exit_price
            gross_trade_rows.append({
                "id": trade.get("id"), "market": trade.get("market"),
                "strategy": trade.get("strategy"), "result": trade.get("result"),
                "gross_r_from_final_exit": round(signed / risk, 6),
                "closed_at": trade.get("closed_at"),
            })
            trade_context = trade.get("market_context") if isinstance(trade.get("market_context"), dict) else {}
            trade_signal_open = to_ms(trade.get("signal_candle_time"))
            trade_timeframe = str(trade.get("timeframe") or "").lower()
            trade_duration = SIGNAL_TIMEFRAME_MS.get(trade_timeframe)
            trade_regime = "UNKNOWN"
            if trade_signal_open is not None and trade_duration:
                prior_trade_candles = [row for row in candles_by_market.get(trade.get("market"), [])
                                       if row["time"] + INTERVAL_MS["15m"] <= trade_signal_open + trade_duration]
                trade_regime = classify_market_regime(prior_trade_candles[-40:]).get("regime", "UNKNOWN")
            comparison_rows.append({
                "status": "CLOSED", "strategy": trade.get("strategy"),
                "regime": trade_regime, "net_r": trade.get("net_r"),
            })
            market_context = trade.get("market_context") if isinstance(trade.get("market_context"), dict) else {}
            execution_rows.append({
                "expected_entry": market_context.get("price"),
                "actual_entry": entry,
                "fees": trade.get("fees"),
                "slippage_cost": trade.get("slippage_cost"),
                "net_r": trade.get("net_r"),
            })
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue

    return {
        "schema_version": 1,
        "observed_at_utc": observed_at or datetime.now(timezone.utc).isoformat(),
        "mode": "PAPER_ONLY_READ_ONLY",
        "archive": {
            market: {
                "interval": "15m",
                "candles": len(rows),
                "first_utc": datetime.fromtimestamp(rows[0]["time"] / 1000, timezone.utc).isoformat() if rows else None,
                "last_utc": datetime.fromtimestamp(rows[-1]["time"] / 1000, timezone.utc).isoformat() if rows else None,
            } for market, rows in candles_by_market.items()
        },
        "opportunities": {
            "unique_records": len(opportunities),
            "latest_status_counts": opportunity_status_counts(opportunities),
            "timeframe_counts": dict(sorted(timeframe_counts.items())),
            "risk_distance_sources": dict(sorted(risk_sources.items())),
            "regime_counts_at_signal": dict(sorted(regimes.items())),
            "outcome_rows": len(outcomes),
            "complete_horizon_rows": len(complete),
            "partial_rows": partial,
            "pending_rows": pending,
            "not_evaluable_rows": not_evaluable,
            "not_evaluable_reason_counts": dict(sorted(outcome_reason_counts.items())),
            "outcome_rows_preview": outcomes[:500],
            "horizon_unit": "15-minute archived candles",
            "risk_unit_note": "Actual paper stop distance when matched; otherwise ATR proxy. ATR-proxy rows are not realized trade R.",
        },
        "strategy_comparison": compare_strategies(comparison_rows),
        "strategy_vote_observations": _strategy_vote_observations(opportunities),
        "execution_diagnostics": {
            **execution_diagnostics(execution_rows),
            "entry_slippage_interpretation": "Reference candle close versus registered paper entry; not verified exchange fill slippage.",
        },
        "closed_paper_trades": {
            "count": len([t for t in trades if isinstance(t, dict) and t.get("status") == "CLOSED"]),
            "gross_exit_r_samples": len(gross_trade_rows),
            "gross_exit_r_total": round(sum(row["gross_r_from_final_exit"] for row in gross_trade_rows), 6),
            "gross_exit_r_mean": round(sum(row["gross_r_from_final_exit"] for row in gross_trade_rows) / len(gross_trade_rows), 6) if gross_trade_rows else None,
            "trades": gross_trade_rows[:500],
            "net_performance": "NOT_CALCULATED: complete fee, slippage, funding and position-size accounting is not established for every record.",
        },
        "promotion": promotion_gate([]),
        "production_policy_changed": False,
    }


def main():
    opportunities = load_json_list(ROOT / "opportunities.json")
    trades = load_json_list(ROOT / "performance.json")
    candles = {market: load_archive(market, "15m") for market in MARKET_DIRS}
    report = build_research_report(opportunities, trades, candles)
    output = ROOT / "research" / "reports" / "latest.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(output)
    print(json.dumps({
        "status": "RESEARCH_REPORT_CREATED",
        "output": str(output.relative_to(ROOT)),
        "opportunities": report["opportunities"]["unique_records"],
        "complete_outcome_rows": report["opportunities"]["complete_horizon_rows"],
        "not_evaluable_rows": report["opportunities"]["not_evaluable_rows"],
        "closed_paper_trades": report["closed_paper_trades"]["count"],
        "net_performance": report["closed_paper_trades"]["net_performance"],
    }, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
