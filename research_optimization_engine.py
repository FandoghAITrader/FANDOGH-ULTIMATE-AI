"""Offline research tools for improving PAPER signals without changing production rules."""
from __future__ import annotations
import math
from collections import defaultdict
from statistics import mean, median
from typing import Any, Iterable


def _finite(value: Any) -> bool:
    try:
        return value is not None and math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def _timestamp(value: Any) -> int | None:
    if not _finite(value):
        return None
    result = int(float(value))
    return result * 1000 if abs(result) < 100_000_000_000 else result


def _valid_candle(candle: dict) -> bool:
    if not isinstance(candle, dict):
        return False
    values = [candle.get(key) for key in ("time", "open", "high", "low", "close")]
    if not all(_finite(value) for value in values):
        return False
    o, h, low, close = map(float, values[1:])
    return min(o, h, low, close) > 0 and h >= max(o, close, low) and low <= min(o, close)


def classify_market_regime(candles: Iterable[dict], lookback: int = 20) -> dict:
    """Classify completed candles using path efficiency and realized volatility."""
    rows = [row for row in candles if _valid_candle(row)]
    if lookback < 5 or len(rows) < lookback + 1:
        return {"regime": "UNKNOWN", "valid": False, "reason": "INSUFFICIENT_CANDLES"}
    closes = [float(row["close"]) for row in rows[-lookback - 1:]]
    returns = [abs(b / a - 1.0) for a, b in zip(closes, closes[1:]) if a > 0]
    path = sum(abs(b - a) for a, b in zip(closes, closes[1:]))
    efficiency = abs(closes[-1] - closes[0]) / path if path else 0.0
    volatility = mean(returns) if returns else 0.0
    if not _finite(efficiency) or not _finite(volatility):
        return {"regime": "UNKNOWN", "valid": False, "reason": "NON_FINITE_FEATURE"}
    return {
        "regime": "TRENDING" if efficiency >= 0.35 else "RANGING",
        "volatility": "HIGH" if median(returns) > 0 and volatility >= median(returns) * 1.5 else "NORMAL",
        "valid": True,
        "efficiency_ratio": round(efficiency, 6),
        "mean_absolute_return": round(volatility, 8),
        "lookback": lookback,
    }


def evaluate_opportunity_outcomes(opportunities: Iterable[dict], candles_by_key: dict,
                                  horizons: tuple[int, ...] = (24, 48, 96)) -> list[dict]:
    """Label accepted/rejected candidates using only candles after their signal candle.

    candles_by_key uses (market, timeframe) keys. MFE/MAE are expressed in R;
    a reference price and positive risk_distance are required. No future candle
    is used as an entry price, and incomplete horizons are labelled PARTIAL.
    """
    if not horizons or any(not isinstance(h, int) or h <= 0 for h in horizons):
        raise ValueError("horizons must contain positive candle counts")
    results = []
    for item in opportunities:
        if not isinstance(item, dict):
            continue
        key = (item.get("market"), item.get("timeframe"))
        rows = [row for row in candles_by_key.get(key, []) if _valid_candle(row)]
        rows.sort(key=lambda row: _timestamp(row["time"]) or -1)
        signal_time = _timestamp(item.get("signal_candle_time"))
        entry = item.get("reference_price", item.get("entry"))
        risk = item.get("risk_distance")
        direction = item.get("direction")
        base = {
            "opportunity_id": item.get("opportunity_id"), "market": key[0],
            "timeframe": key[1], "direction": direction,
            "source_status": item.get("status", item.get("latest_status")),
            "reason": item.get("reason", item.get("latest_reason")),
            "strategy": item.get("strategy", "UNKNOWN"),
            "risk_basis": item.get("risk_basis", "UNSPECIFIED"),
            "reference_price_basis": item.get("reference_price_basis", "UNSPECIFIED"),
            "regime": item.get("regime", "UNKNOWN"),
            "strategy_votes": item.get("strategy_votes", []),
        }
        if item.get("signal_candle_available") is False:
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "POST_SIGNAL_ARCHIVE_COVERAGE_GAP"})
            continue
        if (signal_time is None or not _finite(entry) or float(entry) <= 0
                or not _finite(risk) or float(risk) <= 0
                or direction not in ("LONG", "SHORT")):
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "MISSING_PRICE_TIME_DIRECTION_OR_RISK"})
            continue
        future = [row for row in rows if (_timestamp(row["time"]) or 0) > signal_time]
        if not future:
            results.append({**base, "evaluation_status": "PENDING",
                            "reason": "NO_POST_SIGNAL_CLOSED_CANDLES"})
            continue
        expected_first = _timestamp(item.get("expected_first_candle_time"))
        actual_first = _timestamp(future[0].get("time"))
        if expected_first is not None and actual_first != expected_first:
            results.append({
                **base, "evaluation_status": "NOT_EVALUABLE",
                "reason": "POST_SIGNAL_ARCHIVE_COVERAGE_GAP",
                "expected_first_candle_time": expected_first,
                "actual_first_candle_time": actual_first,
            })
            continue
        entry, risk = float(entry), float(risk)
        for horizon in horizons:
            window = future[:horizon]
            if direction == "LONG":
                mfe = max(float(row["high"]) for row in window) - entry
                mae = entry - min(float(row["low"]) for row in window)
            else:
                mfe = entry - min(float(row["low"]) for row in window)
                mae = max(float(row["high"]) for row in window) - entry
            results.append({
                **base, "horizon_candles": horizon, "observed_candles": len(window),
                "mfe_r": round(mfe / risk, 6), "mae_r": round(mae / risk, 6),
                "evaluation_status": "COMPLETE" if len(window) == horizon else "PARTIAL",
            })
    return results


def execution_diagnostics(trades: Iterable[dict]) -> dict:
    """Measure entry slippage and explicit transaction-cost coverage."""
    rows = [trade for trade in trades if isinstance(trade, dict)]
    valid = []
    missing_costs = 0
    for trade in rows:
        expected, actual = trade.get("expected_entry"), trade.get("actual_entry")
        if _finite(expected) and _finite(actual) and float(expected) > 0:
            valid.append((float(actual) - float(expected)) / float(expected) * 10_000)
        if not _finite(trade.get("fees")) or not _finite(trade.get("slippage_cost")):
            missing_costs += 1
    return {
        "trade_count": len(rows), "entry_samples": len(valid),
        "mean_entry_slippage_bps": round(mean(valid), 4) if valid else None,
        "median_entry_slippage_bps": round(median(valid), 4) if valid else None,
        "max_abs_entry_slippage_bps": round(max(map(abs, valid)), 4) if valid else None,
        "trades_missing_explicit_fee_or_slippage": missing_costs,
        "net_performance_eligible": bool(rows) and missing_costs == 0
            and all(_finite(t.get("net_r")) for t in rows),
    }


def compare_strategies(trades: Iterable[dict], minimum_sample: int = 30) -> dict:
    """Compare gross and net outcomes by market, timeframe, strategy, and regime."""
    if minimum_sample < 1:
        raise ValueError("minimum_sample must be positive")
    groups = defaultdict(list)
    for trade in trades:
        if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
            continue
        key = (
            str(trade.get("market") or "UNKNOWN"),
            str(trade.get("timeframe") or "UNKNOWN"),
            str(trade.get("strategy") or "UNKNOWN"),
            str(trade.get("regime") or "UNKNOWN"),
        )
        groups[key].append(trade)
    output = []
    for (market, timeframe, strategy, regime), items in sorted(groups.items()):
        gross_values = [float(t["gross_r"]) for t in items if _finite(t.get("gross_r"))]
        net_values = [float(t["net_r"]) for t in items if _finite(t.get("net_r"))]
        gross_complete = len(gross_values) == len(items)
        net_complete = len(net_values) == len(items)
        gross_wins = sum(value > 0 for value in gross_values)
        net_wins = sum(value > 0 for value in net_values)
        gross_profit = sum(value for value in gross_values if value > 0)
        gross_loss = abs(sum(value for value in gross_values if value < 0))
        net_profit = sum(value for value in net_values if value > 0)
        net_loss = abs(sum(value for value in net_values if value < 0))
        output.append({
            "market": market,
            "timeframe": timeframe,
            "strategy": strategy,
            "regime": regime,
            "closed_trades": len(items),
            "gross_r_samples": len(gross_values),
            "gross_coverage_complete": gross_complete,
            "win_rate_gross": round(gross_wins / len(gross_values), 4) if gross_values else None,
            "expectancy_gross_r": round(mean(gross_values), 6) if gross_values and gross_complete else None,
            "profit_factor_gross": round(gross_profit / gross_loss, 4)
                if gross_complete and gross_loss > 0 else None,
            "net_r_samples": len(net_values),
            "cost_coverage_complete": net_complete,
            "win_rate_net": round(net_wins / len(net_values), 4) if net_values else None,
            "expectancy_net_r": round(mean(net_values), 6) if net_values and net_complete else None,
            "profit_factor_net": round(net_profit / net_loss, 4)
                if net_complete and net_loss > 0 else None,
            # Backward-compatible aliases remain explicitly NET metrics.
            "win_rate": round(net_wins / len(net_values), 4) if net_values else None,
            "profit_factor": round(net_profit / net_loss, 4)
                if net_complete and net_loss > 0 else None,
            "evidence_status": "SAMPLE_TOO_SMALL" if len(items) < minimum_sample
                else "INCOMPLETE_NET_COST_DATA" if not net_complete
                else "MEASURABLE",
        })
    return {"minimum_sample": minimum_sample, "groups": output}


def promotion_gate(folds: Iterable[dict], *, minimum_closed_trades: int = 100,
                   minimum_folds: int = 3,
                   minimum_positive_fold_ratio: float = 2 / 3) -> dict:
    """Require robust OOS evidence; eligible means human review only, never auto-promote."""
    rows = [fold for fold in folds if isinstance(fold, dict)]
    reasons = []
    if len(rows) < minimum_folds:
        reasons.append("INSUFFICIENT_OUT_OF_SAMPLE_FOLDS")
    trades = sum(int(row.get("closed_trades", 0) or 0) for row in rows)
    if trades < minimum_closed_trades:
        reasons.append("INSUFFICIENT_CLOSED_TRADES")
    complete = all(row.get("costs_complete") is True and _finite(row.get("net_r"))
                   for row in rows)
    if not complete:
        reasons.append("INCOMPLETE_NET_COST_EVIDENCE")
    positive = sum(float(row["net_r"]) > 0 for row in rows if _finite(row.get("net_r")))
    ratio = positive / len(rows) if rows else 0.0
    if ratio < minimum_positive_fold_ratio:
        reasons.append("OUT_OF_SAMPLE_FOLD_CONSISTENCY_FAILED")
    if any(row.get("lookahead_detected") is True for row in rows):
        reasons.append("LOOKAHEAD_BIAS_DETECTED")
    return {
        "eligible_for_human_review": not reasons, "automatic_promotion": False,
        "fold_count": len(rows), "closed_trades": trades,
        "positive_fold_ratio": round(ratio, 4), "reasons": reasons,
        "production_policy_changed": False,
    }


def evaluate_paper_trade_paths(trades: Iterable[dict], candles_by_key: dict) -> list[dict]:
    """Replay recorded PAPER entry/SL/TP levels against post-signal candles.

    This is path evidence only, not a PnL simulation: no partial-size allocation,
    fees, slippage, or funding are inferred. Same-candle stop/target collisions
    are marked ambiguous, matching the live PAPER evaluator's conservative rule.
    Closed records are bounded by last_evaluated_candle_time to avoid post-exit data.
    """
    intervals = {"15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}
    results = []
    for trade in trades:
        if not isinstance(trade, dict):
            continue
        status = str(trade.get("status") or "").upper()
        evaluation = str(trade.get("evaluation_status") or "").upper()
        if status not in {"OPEN", "CLOSED", "REVIEW_REQUIRED"}:
            continue
        base = {
            "trade_id": trade.get("id"),
            "market": trade.get("market"),
            "timeframe": trade.get("timeframe"),
            "direction": trade.get("direction"),
            "recorded_status": status,
            "recorded_evaluation_status": evaluation,
            "highest_target_hit_recorded": trade.get("highest_target_hit", 0),
            "recorded_levels": {
                "entry": float(trade["entry"]) if _finite(trade.get("entry")) else None,
                "stop_loss": float(trade["stop_loss"]) if _finite(trade.get("stop_loss")) else None,
                "take_profits": (
                    [float(value) for value in trade["take_profits"]]
                    if isinstance(trade.get("take_profits"), (list, tuple))
                    and all(_finite(value) for value in trade["take_profits"])
                    else None
                ),
            },
            "signal_candle_time": _timestamp(trade.get("signal_candle_time")),
            "recorded_exit_candle_time": _timestamp(
                trade.get("last_evaluated_candle_time")
            ),
            "recorded_execution": {
                "created_at": _timestamp(trade.get("created_at")),
                "closed_at": _timestamp(trade.get("closed_at")),
                "entry_candle_time": _timestamp(trade.get("entry_candle_time")),
                "exit_candle_time": _timestamp(trade.get("exit_candle_time")),
                "candle_interval_ms": (
                    int(trade["candle_interval_ms"])
                    if _finite(trade.get("candle_interval_ms")) else None
                ),
                "exit_price": (
                    float(trade["exit_price"])
                    if _finite(trade.get("exit_price")) else None
                ),
                "target_hit_candle_times": (
                    [_timestamp(value) for value in trade["target_hit_candle_times"]]
                    if isinstance(trade.get("target_hit_candle_times"), list) else None
                ),
            },
            "instrument_provenance": {
                "data_source": (
                    trade.get("market_context", {}).get("data_source")
                    if isinstance(trade.get("market_context"), dict) else None
                ),
                "contract_symbol": (
                    trade.get("market_context", {}).get("contract_symbol")
                    if isinstance(trade.get("market_context"), dict) else None
                ),
                "instrument_type": (
                    trade.get("position_size", {}).get("instrument_type")
                    if isinstance(trade.get("position_size"), dict) else None
                ),
                "position_symbol": (
                    trade.get("position_size", {}).get("symbol")
                    if isinstance(trade.get("position_size"), dict) else None
                ),
                "contract_multiplier": (
                    float(trade["position_size"]["contract_multiplier"])
                    if isinstance(trade.get("position_size"), dict)
                    and _finite(trade["position_size"].get("contract_multiplier"))
                    else None
                ),
            },
            "final_exit_quote_observation": (
                {
                    key: trade["final_exit_quote_observation"].get(key)
                    for key in (
                        "status", "observation_type", "quote_side", "quote_price",
                        "quote_mid", "spread_bps", "book_time",
                        "book_age_seconds", "quote_delay_after_candle_close_seconds",
                    )
                }
                if isinstance(trade.get("final_exit_quote_observation"), dict)
                else None
            ),
            "path_basis": "RECORDED_PAPER_LEVELS_AND_ARCHIVED_OHLC",
            "pnl_simulated": False,
        }
        # A quarantined position is not a closed trade. Only replay it as an
        # exit path when it already carries a recognized market-exit status.
        # Instrument/source mismatches and other review reasons must not be
        # counted as unreproducible exits merely because no SL/TP was touched.
        recognized_exit_statuses = {
            "STOP_LOSS_TOUCHED",
            "TP3_TOUCHED",
            "AMBIGUOUS_SAME_CANDLE",
        }
        if status == "REVIEW_REQUIRED" and evaluation not in recognized_exit_statuses:
            results.append({
                **base,
                "evaluation_status": "REVIEW_REQUIRED_NOT_EXITED",
                "reason": "QUARANTINED_POSITION_HAS_NO_RECORDED_MARKET_EXIT",
                "last_evaluated_candle_time": _timestamp(
                    trade.get("last_evaluated_candle_time")
                ),
            })
            continue
        timeframe = str(trade.get("timeframe") or "").lower()
        interval = intervals.get(timeframe)
        signal_time = _timestamp(trade.get("signal_candle_time"))
        entry, stop = trade.get("entry"), trade.get("stop_loss")
        targets = trade.get("take_profits")
        direction = trade.get("direction")
        if (interval is None or signal_time is None or not _finite(entry)
                or not _finite(stop) or not isinstance(targets, (list, tuple))
                or len(targets) != 3 or not all(_finite(v) for v in targets)
                or direction not in {"LONG", "SHORT"}):
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "MISSING_OR_INVALID_RECORDED_LEVELS"})
            continue
        entry, stop = float(entry), float(stop)
        targets = [float(v) for v in targets]
        if entry <= 0 or stop <= 0 or any(v <= 0 for v in targets):
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "NON_POSITIVE_RECORDED_LEVEL"})
            continue
        if direction == "LONG":
            geometry_ok = stop < entry < targets[0] < targets[1] < targets[2]
        else:
            geometry_ok = stop > entry > targets[0] > targets[1] > targets[2]
        if not geometry_ok:
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "INVALID_DIRECTIONAL_LEVEL_GEOMETRY"})
            continue
        if evaluation == "MANUALLY_CLOSED":
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "MANUAL_CLOSE_HAS_NO_MARKET_EXIT_PATH"})
            continue

        rows = [row for row in candles_by_key.get((trade.get("market"), timeframe), [])
                if isinstance(row, dict) and _valid_candle(row)]
        rows.sort(key=lambda row: _timestamp(row["time"]) or -1)
        future = [row for row in rows if (_timestamp(row["time"]) or 0) > signal_time]
        expected_first = signal_time + interval
        if not future:
            results.append({**base, "evaluation_status": "PENDING",
                            "reason": "NO_POST_SIGNAL_CLOSED_CANDLES"})
            continue
        actual_first = _timestamp(future[0]["time"])
        if actual_first != expected_first:
            results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                            "reason": "POST_SIGNAL_ARCHIVE_COVERAGE_GAP",
                            "expected_first_candle_time": expected_first,
                            "actual_first_candle_time": actual_first})
            continue

        cutoff_raw = trade.get("last_evaluated_candle_time")
        if status in {"CLOSED", "REVIEW_REQUIRED"}:
            cutoff = _timestamp(cutoff_raw)
            if cutoff is None:
                results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                                "reason": "MISSING_RECORDED_EXIT_CANDLE_BOUNDARY"})
                continue
            future = [row for row in future if (_timestamp(row["time"]) or 0) <= cutoff]
            if not future or _timestamp(future[-1]["time"]) != cutoff:
                results.append({**base, "evaluation_status": "NOT_EVALUABLE",
                                "reason": "RECORDED_EXIT_CANDLE_NOT_IN_ARCHIVE"})
                continue

        highest = 0
        terminal = None
        terminal_time = None
        for row in future:
            stamp = _timestamp(row["time"])
            high, low = float(row["high"]), float(row["low"])
            stop_hit = low <= stop if direction == "LONG" else high >= stop
            hit_targets = [
                i + 1 for i, target in enumerate(targets)
                if (high >= target if direction == "LONG" else low <= target)
            ]
            if stop_hit and hit_targets:
                terminal, terminal_time = "AMBIGUOUS_SAME_CANDLE", stamp
                break
            if stop_hit:
                terminal = "STOP_LOSS_AFTER_TARGET" if highest else "STOP_LOSS_FIRST"
                terminal_time = stamp
                break
            if hit_targets:
                highest = max(highest, max(hit_targets))
                if highest == 3:
                    terminal, terminal_time = "TP3_FIRST", stamp
                    break
        expected_exit = {
            "STOP_LOSS_TOUCHED": {"STOP_LOSS_FIRST", "STOP_LOSS_AFTER_TARGET"},
            "TP3_TOUCHED": {"TP3_FIRST"},
            "AMBIGUOUS_SAME_CANDLE": {"AMBIGUOUS_SAME_CANDLE"},
        }.get(evaluation)
        if terminal:
            if status in {"CLOSED", "REVIEW_REQUIRED"} and expected_exit is not None and terminal not in expected_exit:
                results.append({**base,
                                "evaluation_status": "RECORDED_EXIT_PATH_MISMATCH",
                                "replayed_path_status": terminal,
                                "recorded_exit_status": evaluation,
                                "highest_target_hit_replayed": highest,
                                "terminal_candle_time": terminal_time,
                                "reason": "ARCHIVED_OHLC_DOES_NOT_REPRODUCE_RECORDED_EXIT"})
            else:
                results.append({**base, "evaluation_status": terminal,
                                "highest_target_hit_replayed": highest,
                                "terminal_candle_time": terminal_time,
                                "observed_candles": len(future)})
        else:
            replay_status = "TARGETS_PARTIALLY_TOUCHED" if highest else "NO_LEVEL_TOUCHED"
            if status in {"CLOSED", "REVIEW_REQUIRED"}:
                results.append({**base,
                                "evaluation_status": "RECORDED_EXIT_PATH_MISMATCH",
                                "replayed_path_status": replay_status,
                                "recorded_exit_status": evaluation,
                                "highest_target_hit_replayed": highest,
                                "last_observed_candle_time": _timestamp(future[-1]["time"]),
                                "observed_candles": len(future),
                                "reason": "CLOSED_OR_REVIEW_REQUIRED_TRADE_HAS_NO_REPRODUCIBLE_EXIT_TOUCH"})
            else:
                results.append({**base,
                                "evaluation_status": replay_status,
                                "highest_target_hit_replayed": highest,
                                "last_observed_candle_time": _timestamp(future[-1]["time"]),
                                "observed_candles": len(future)})
    return results
