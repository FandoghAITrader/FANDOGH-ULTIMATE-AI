"""Conservative forward replay for crisis-filtered PAPER opportunities.

Only Toobit USDT perpetual candle paths are eligible. This module never places
orders and never assumes an intrabar path. If SL and a target touch in one
candle, the result is AMBIGUOUS and excluded from win/loss attribution.
"""
import math
from datetime import datetime, timezone

SUPPORTED_MARKETS = {"BTC/USD", "XAU/USD"}
SUPPORTED_SOURCE = "TOOBIT_PERPETUAL"
SUPPORTED_CONTRACTS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}
SUPPORTED_INSTRUMENT_TYPE = "USDT_PERPETUAL"


def _number(value, name):
    if isinstance(value, bool):
        raise ValueError(f"{name} must be finite")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be finite") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")
    return result


def _timestamp(value):
    """Normalize epoch seconds/milliseconds and timezone-aware ISO-8601 to ms."""
    if isinstance(value, bool):
        raise ValueError("timestamp must be numeric milliseconds or ISO-8601")
    if isinstance(value, (int, float)):
        number = _number(value, "timestamp")
        if number <= 0:
            raise ValueError("timestamp must be positive")
        # Real-world Unix seconds are ~1e9; milliseconds are ~1e12.
        # Keep small synthetic millisecond values used by deterministic tests.
        if 1_000_000_000 <= number < 100_000_000_000:
            number *= 1000
        return int(number)
    if not isinstance(value, str):
        raise ValueError("timestamp must be numeric milliseconds or ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timestamp must include timezone")
        result = parsed.timestamp()
        if not math.isfinite(result) or result <= 0:
            raise ValueError("timestamp must be positive and finite")
        return int(result * 1000)
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError("invalid ISO-8601 timestamp") from exc


def _candle(row):
    if not isinstance(row, dict):
        raise ValueError("each forward candle must be a mapping")
    ts = _timestamp(row.get("timestamp", row.get("time")))
    values = {key: _number(row.get(key), key) for key in ("open", "high", "low", "close")}
    if min(values.values()) <= 0:
        raise ValueError("candle prices must be positive")
    if values["low"] > min(values["open"], values["close"]) or values["high"] < max(values["open"], values["close"]) or values["low"] > values["high"]:
        raise ValueError("invalid OHLC candle geometry")
    return {"timestamp": ts, **values}


def replay_rejected_opportunity(opportunity, forward_candles, max_candles=96):
    """Replay a recorded setup against strictly post-decision Futures candles."""
    if not isinstance(opportunity, dict):
        raise ValueError("opportunity must be a mapping")
    if opportunity.get("market") not in SUPPORTED_MARKETS:
        raise ValueError("unsupported market")
    if opportunity.get("data_source") != SUPPORTED_SOURCE:
        raise ValueError("replay requires Toobit perpetual provenance")
    if opportunity.get("instrument_type") != SUPPORTED_INSTRUMENT_TYPE:
        raise ValueError("replay requires a Toobit USDT perpetual instrument")
    expected_contract = SUPPORTED_CONTRACTS[opportunity["market"]]
    if opportunity.get("contract_symbol") != expected_contract:
        raise ValueError("replay requires the exact configured Toobit contract")
    if opportunity.get("mode") != "PAPER_ONLY":
        raise ValueError("replay is restricted to PAPER_ONLY opportunities")
    if not isinstance(max_candles, int) or isinstance(max_candles, bool) or max_candles < 1:
        raise ValueError("max_candles must be a positive integer")

    direction = opportunity.get("direction")
    if direction not in ("LONG", "SHORT"):
        raise ValueError("direction must be LONG or SHORT")
    decision_ts = _timestamp(opportunity.get("decision_time"))
    entry = _number(opportunity.get("entry"), "entry")
    stop = _number(opportunity.get("stop_loss"), "stop_loss")
    targets = opportunity.get("take_profits")
    if not isinstance(targets, list) or not targets:
        raise ValueError("take_profits must be a non-empty list")
    targets = [_number(item, "take_profit") for item in targets]
    if entry <= 0 or stop <= 0 or any(item <= 0 for item in targets):
        raise ValueError("entry, stop and targets must be positive")
    if direction == "LONG" and not (stop < entry < targets[0] and targets == sorted(targets)):
        raise ValueError("invalid LONG price ordering")
    if direction == "SHORT" and not (stop > entry > targets[0] and targets == sorted(targets, reverse=True)):
        raise ValueError("invalid SHORT price ordering")

    if not isinstance(forward_candles, list):
        raise ValueError("forward_candles must be a list")
    candles = sorted((_candle(item) for item in forward_candles), key=lambda x: x["timestamp"])
    if any(item["timestamp"] <= decision_ts for item in candles):
        raise ValueError("forward candles must be strictly after decision_time")
    if len({item["timestamp"] for item in candles}) != len(candles):
        raise ValueError("duplicate forward candle timestamps")
    candles = candles[:max_candles]

    result = {
        "mode": "PAPER_ONLY",
        "opportunity_id": str(opportunity.get("opportunity_id", "")),
        "market": opportunity["market"],
        "direction": direction,
        "data_source": SUPPORTED_SOURCE,
        "instrument_type": opportunity["instrument_type"],
        "contract_symbol": expected_contract,
        "decision_time": decision_ts,
        "entry": entry,
        "stop_loss": stop,
        "take_profits": targets,
        "candles_examined": len(candles),
        "targets_hit": [],
        "entry_triggered": False,
        "entry_trigger_candle_time": None,
        "outcome": "NO_FORWARD_DATA" if not candles else "UNRESOLVED",
        "ambiguous": False,
        "interpretation": "Counterfactual candle replay only; not an executable fill or realized PnL.",
    }
    entry_triggered = False
    for candle in candles:
        # A counterfactual position does not exist until the entry level is
        # observed inside a post-decision candle's OHLC range.
        if not entry_triggered:
            entry_touched = candle["low"] <= entry <= candle["high"]
            if not entry_touched:
                continue

            result["entry_triggered"] = True
            result["entry_trigger_candle_time"] = candle["timestamp"]
            entry_triggered = True

            if direction == "LONG":
                stop_hit = candle["low"] <= stop
                hit_indices = [i for i, target in enumerate(targets) if candle["high"] >= target]
            else:
                stop_hit = candle["high"] >= stop
                hit_indices = [i for i, target in enumerate(targets) if candle["low"] <= target]

            # OHLC cannot reveal whether entry happened before the stop/target
            # within this candle. Do not invent an intrabar sequence or fill.
            if stop_hit or hit_indices:
                result.update(
                    outcome="AMBIGUOUS",
                    ambiguous=True,
                    terminal_candle_time=candle["timestamp"],
                )
                return result
            continue

        if direction == "LONG":
            stop_hit = candle["low"] <= stop
            hit_indices = [i for i, target in enumerate(targets) if candle["high"] >= target]
        else:
            stop_hit = candle["high"] >= stop
            hit_indices = [i for i, target in enumerate(targets) if candle["low"] <= target]

        next_target = len(result["targets_hit"])
        target_hit = next_target in hit_indices
        if stop_hit and target_hit:
            result.update(outcome="AMBIGUOUS", ambiguous=True, terminal_candle_time=candle["timestamp"])
            return result
        if stop_hit:
            result.update(outcome="STOP_LOSS", terminal_candle_time=candle["timestamp"])
            return result
        while next_target in hit_indices:
            result["targets_hit"].append(next_target + 1)
            next_target += 1
        if len(result["targets_hit"]) == len(targets):
            result.update(outcome=f"TP{len(targets)}", terminal_candle_time=candle["timestamp"])
            return result

    if candles:
        result["last_candle_time"] = candles[-1]["timestamp"]
        if not entry_triggered:
            result["outcome"] = "ENTRY_NOT_TRIGGERED"
    return result


def summarize_replays(results):
    if not isinstance(results, list):
        raise ValueError("results must be a list")
    eligible = [row for row in results if isinstance(row, dict) and row.get("mode") == "PAPER_ONLY"]
    counts = {}
    for row in eligible:
        outcome = str(row.get("outcome", "UNKNOWN"))
        counts[outcome] = counts.get(outcome, 0) + 1
    measured = sum(counts.get(key, 0) for key in ("STOP_LOSS",) if key in counts)
    measured += sum(value for key, value in counts.items() if key.startswith("TP") and key[2:].isdigit())
    return {
        "mode": "PAPER_ONLY",
        "replayed_opportunities": len(eligible),
        "outcome_counts": dict(sorted(counts.items())),
        "ambiguous_excluded": counts.get("AMBIGUOUS", 0),
        "unresolved": counts.get("UNRESOLVED", 0) + counts.get("NO_FORWARD_DATA", 0),
        "entry_not_triggered": counts.get("ENTRY_NOT_TRIGGERED", 0),
        "measured_terminal_outcomes": measured,
        "overfilter_assessment": "DESCRIPTIVE_ONLY",
        "warning": "Replay outcomes are counterfactual OHLC observations, not actual fills, net PnL, or proof of causality.",
    }
