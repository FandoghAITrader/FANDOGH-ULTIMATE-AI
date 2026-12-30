"""Exploratory EMA/ATR research on the verified, currently available Toobit archive.

Not the production signal engine and not a profitability claim. Uses only completed,
contiguous, same-venue archived candles. No synthetic filling or cross-venue data.
"""
import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

FEEDS = {
    ("BTC_USDT_PERPETUAL", "5m"): 300_000,
    ("BTC_USDT_PERPETUAL", "15m"): 900_000,
    ("XAU_USDT_PERPETUAL", "5m"): 300_000,
    ("XAU_USDT_PERPETUAL", "15m"): 900_000,
}
FIELDS = ("time", "open", "high", "low", "close", "volume")
MIN_CANDLES = 100
FAST_EMA = 20
SLOW_EMA = 50
ATR_PERIOD = 14
STOP_ATR = 1.5
TARGET_R = 2.0
COST_SENSITIVITY_R = (0.02, 0.05, 0.10)


def load_feed(root, market, interval, interval_ms):
    folder = Path(root) / market / interval
    rows = []
    for path in sorted(folder.glob("*.csv")) if folder.exists() else []:
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != FIELDS:
                raise ValueError(f"{market} {interval}: invalid header in {path.name}")
            for row in reader:
                timestamp = int(row["time"])
                values = [float(row[key]) for key in FIELDS[1:]]
                if not all(math.isfinite(value) for value in values):
                    raise ValueError(f"{market} {interval}: non-finite OHLCV")
                o, h, low, c, volume = values
                if (timestamp <= 0 or timestamp % interval_ms or min(o, h, low, c) <= 0
                    or volume < 0 or h < max(o, c, low) or low > min(o, c)):
                    raise ValueError(f"{market} {interval}: invalid OHLCV at {timestamp}")
                rows.append({"time": timestamp, "open": o, "high": h,
                             "low": low, "close": c, "volume": volume})
    rows.sort(key=lambda item: item["time"])
    if len({row["time"] for row in rows}) != len(rows):
        raise ValueError(f"{market} {interval}: duplicate timestamps")
    for previous, current in zip(rows, rows[1:]):
        if current["time"] - previous["time"] != interval_ms:
            raise ValueError(f"{market} {interval}: archive gap detected")
    return rows


def ema(values, period):
    alpha = 2.0 / (period + 1.0)
    result = []
    current = None
    for value in values:
        current = value if current is None else alpha * value + (1-alpha) * current
        result.append(current)
    return result


def atr(rows, period=ATR_PERIOD):
    true_ranges = []
    previous_close = None
    for row in rows:
        value = row["high"] - row["low"]
        if previous_close is not None:
            value = max(value, abs(row["high"]-previous_close),
                        abs(row["low"]-previous_close))
        true_ranges.append(value)
        previous_close = row["close"]
    result = [None] * len(rows)
    for index in range(period-1, len(rows)):
        result[index] = sum(true_ranges[index-period+1:index+1]) / period
    return result


def adx_regimes(rows, period=14):
    """Causal ADX-style regime labels using only candles up to each index.

    DX is derived from rolling period sums of directional movement and true range;
    ADX is a rolling mean of the latest period DX values. Labels are descriptive,
    not tuned entry filters: TREND >=25, RANGE <20, otherwise TRANSITION.
    """
    count = len(rows)
    tr = [0.0] * count
    plus_dm = [0.0] * count
    minus_dm = [0.0] * count
    for i in range(1, count):
        up = rows[i]["high"] - rows[i-1]["high"]
        down = rows[i-1]["low"] - rows[i]["low"]
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
        tr[i] = max(rows[i]["high"]-rows[i]["low"],
                    abs(rows[i]["high"]-rows[i-1]["close"]),
                    abs(rows[i]["low"]-rows[i-1]["close"]))
    dx = [None] * count
    for i in range(period, count):
        start = i-period+1
        tr_sum = sum(tr[start:i+1])
        if tr_sum <= 0:
            continue
        plus = sum(plus_dm[start:i+1]) / tr_sum * 100.0
        minus = sum(minus_dm[start:i+1]) / tr_sum * 100.0
        denominator = plus + minus
        dx[i] = abs(plus-minus)/denominator*100.0 if denominator > 0 else 0.0
    regimes = ["UNKNOWN"] * count
    for i in range((2*period)-2, count):
        window = [value for value in dx[i-period+1:i+1] if value is not None]
        if len(window) != period:
            continue
        adx = sum(window)/period
        regimes[i] = "TREND" if adx >= 25 else "RANGE" if adx < 20 else "TRANSITION"
    return regimes


def resolve_bar_exit(direction, bar, entry, stop, target, risk):
    """Resolve open gaps before intrabar touches; ambiguous touches are stop-first."""
    opening = bar["open"]
    if direction == "LONG":
        if opening <= stop:
            return opening, "GAP_STOP", (opening-entry)/risk
        if opening >= target:
            return opening, "GAP_TARGET", (opening-entry)/risk
        hit_stop, hit_target = bar["low"] <= stop, bar["high"] >= target
    else:
        if opening >= stop:
            return opening, "GAP_STOP", (entry-opening)/risk
        if opening <= target:
            return opening, "GAP_TARGET", (entry-opening)/risk
        hit_stop, hit_target = bar["high"] >= stop, bar["low"] <= target
    if hit_stop and hit_target:
        return stop, "AMBIGUOUS_STOP_FIRST", -1.0
    if hit_stop:
        return stop, "STOP", -1.0
    if hit_target:
        return target, "TARGET", TARGET_R
    return None


def _drawdown_r(values):
    equity = peak = max_drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak-equity)
    return round(max_drawdown, 6)


def _closed_metrics(trades):
    values = [trade["gross_r"] for trade in trades]
    winners = [value for value in values if value > 0]
    losers = [value for value in values if value < 0]
    gross_profit = sum(winners)
    gross_loss = abs(sum(losers))
    count = len(values)
    return {
        "trades": count,
        "wins": len(winners),
        "losses": len(losers),
        "breakeven": count-len(winners)-len(losers),
        "win_rate_percent": round(100*len(winners)/count, 2) if count else None,
        "gross_r_total": round(sum(values), 6),
        "expectancy_gross_r": round(sum(values)/count, 6) if count else None,
        "average_win_r": round(sum(winners)/len(winners), 6) if winners else None,
        "average_loss_r": round(sum(losers)/len(losers), 6) if losers else None,
        "profit_factor_gross": round(gross_profit/gross_loss, 6) if gross_loss else None,
        "max_drawdown_r": _drawdown_r(values),
    }


def summarize_trades(trades):
    closed = [trade for trade in trades if trade["exit_reason"] != "END_OF_ARCHIVE"]
    by_direction = {
        direction: _closed_metrics([trade for trade in closed if trade["direction"] == direction])
        for direction in ("LONG", "SHORT")
    }
    gross = _closed_metrics(closed)
    by_regime = {
        regime: _closed_metrics([trade for trade in closed if trade.get("regime") == regime])
        for regime in ("TREND", "RANGE", "TRANSITION", "UNKNOWN")
    }
    regime_direction_breakdown = {}
    for regime in ("TREND", "RANGE", "TRANSITION", "UNKNOWN"):
        for direction in ("LONG", "SHORT"):
            key = f"{regime}:{direction}"
            group = [trade for trade in closed
                     if trade.get("regime") == regime and trade["direction"] == direction]
            count = len(group)
            evidence = ("INSUFFICIENT_SAMPLE" if count < 10
                        else "EXPLORATORY_ONLY" if count < 30
                        else "ACTIONABLE_SAMPLE")
            regime_direction_breakdown[key] = {
                **_closed_metrics(group),
                "evidence_level": evidence,
                "minimum_sample_for_exploratory": 10,
                "minimum_sample_for_actionable": 30,
            }
    cost_sensitivity = []
    for cost_r in COST_SENSITIVITY_R:
        net_total = sum(trade["gross_r"]-cost_r for trade in closed)
        cost_sensitivity.append({
            "assumed_round_trip_cost_r_per_trade": cost_r,
            "net_r_sensitivity": round(net_total, 6),
            "net_expectancy_r_per_trade": round(net_total/len(closed), 6) if closed else None,
            "is_actual_fee_estimate": False,
        })
    return {
        "closed_trade_metrics": gross,
        "direction_breakdown": by_direction,
        "regime_breakdown": by_regime,
        "regime_direction_breakdown": regime_direction_breakdown,
        "cost_sensitivity_only_not_actual_costs": cost_sensitivity,
        "open_at_archive_end": sum(1 for trade in trades if trade["exit_reason"]=="END_OF_ARCHIVE"),
        "all_trade_gross_r_including_open_mark": round(sum(t["gross_r"] for t in trades), 6),
    }


def evaluate(rows, start_index=None, end_index=None):
    """Evaluate one chronological segment while retaining earlier indicator warmup.

    start_index is inclusive and end_index is exclusive. Indicator series are
    calculated causally across the supplied history; no signal before start_index
    is eligible, and no trade is allowed to inspect candles at/after end_index.
    """
    if len(rows) < MIN_CANDLES:
        return {"status": "INSUFFICIENT_SAMPLE", "candles": len(rows),
                "minimum_candles": MIN_CANDLES, "trades": []}
    segment_start = max(SLOW_EMA, ATR_PERIOD, start_index or 0)
    segment_end = min(len(rows), end_index if end_index is not None else len(rows))
    if segment_end - segment_start < 2:
        return {"status": "INSUFFICIENT_SEGMENT", "candles": len(rows),
                "segment_candles": max(0, segment_end-segment_start), "trades": []}
    closes = [row["close"] for row in rows]
    fast, slow, ranges = ema(closes, FAST_EMA), ema(closes, SLOW_EMA), atr(rows)
    regimes = adx_regimes(rows)
    trades = []
    index = segment_start
    while index < segment_end-1:
        prior = index-1
        direction = None
        if fast[prior] <= slow[prior] and fast[index] > slow[index]:
            direction = "LONG"
        elif fast[prior] >= slow[prior] and fast[index] < slow[index]:
            direction = "SHORT"
        if direction is None or ranges[index] is None or ranges[index] <= 0:
            index += 1
            continue
        entry_index = index+1
        entry = rows[entry_index]["open"]
        risk = ranges[index] * STOP_ATR
        stop = entry-risk if direction == "LONG" else entry+risk
        target = entry+risk*TARGET_R if direction == "LONG" else entry-risk*TARGET_R
        exit_record = None
        for cursor in range(entry_index, segment_end):
            bar = rows[cursor]
            exit_record = resolve_bar_exit(direction, bar, entry, stop, target, risk)
            if exit_record is not None:
                break
            reversed_signal = (
                fast[cursor-1] >= slow[cursor-1] and fast[cursor] < slow[cursor]
                if direction == "LONG" else
                fast[cursor-1] <= slow[cursor-1] and fast[cursor] > slow[cursor]
            )
            if reversed_signal:
                pnl_r = ((bar["close"]-entry)/risk if direction=="LONG"
                         else (entry-bar["close"])/risk)
                exit_record = (bar["close"], "OPPOSITE_CROSS", pnl_r)
                break
        if exit_record is None:
            cursor = segment_end-1
            close = rows[cursor]["close"]
            pnl_r = ((close-entry)/risk if direction=="LONG" else (entry-close)/risk)
            exit_record = (close, "END_OF_ARCHIVE", pnl_r)
        exit_price, reason, pnl_r = exit_record
        trades.append({
            "direction": direction,
            "regime": regimes[index],
            "signal_time_utc": datetime.fromtimestamp(rows[index]["time"]/1000, timezone.utc).isoformat(),
            "entry_time_utc": datetime.fromtimestamp(rows[entry_index]["time"]/1000, timezone.utc).isoformat(),
            "exit_time_utc": datetime.fromtimestamp(rows[cursor]["time"]/1000, timezone.utc).isoformat(),
            "entry": round(entry, 10), "stop": round(stop, 10),
            "target": round(target, 10), "exit": round(exit_price, 10),
            "exit_reason": reason, "gross_r": round(pnl_r, 6),
        })
        index = cursor+1
    summary = summarize_trades(trades)
    return {
        "status": "RESEARCH_ONLY",
        "candles": len(rows),
        "segment_start_index": segment_start,
        "segment_end_index_exclusive": segment_end,
        "first_candle_utc": datetime.fromtimestamp(rows[0]["time"]/1000, timezone.utc).isoformat(),
        "last_candle_utc": datetime.fromtimestamp(rows[-1]["time"]/1000, timezone.utc).isoformat(),
        "strategy": "EMA20/EMA50 crossover; ATR14 stop 1.5x; target 2R; opposite-cross exit",
        **summary,
        "trades": trades,
        "limitations": [
            "Exploratory baseline only; NOT the production FANDOGH signal engine.",
            "Gross R only; actual fees, spread, slippage and funding are unknown and not deducted.",
            "Cost sensitivity subtracts illustrative R amounts; it is not an exchange fee estimate.",
            "Open gaps are filled at the candle open; intrabar stop/target ambiguity is stop-first.",
            "ADX-style regime labels are descriptive (TREND >=25, RANGE <20); no regime filter is applied.",
            "Small samples are descriptive only and do not establish a durable trading edge.",
        ],
    }



def build_console_summary(reports):
    """Expose directional, regime and chronological holdout diagnostics in CI logs."""
    summary = {}
    for key, report in reports.items():
        validation = report.get("chronological_validation") or {}
        in_sample = validation.get("in_sample") or {}
        out_of_sample = validation.get("out_of_sample") or {}
        summary[key] = {
            "status": report.get("status"),
            "candles": report.get("candles"),
            "closed_trade_metrics": report.get("closed_trade_metrics"),
            "direction_breakdown": report.get("direction_breakdown"),
            "regime_direction_breakdown": report.get("regime_direction_breakdown"),
            "chronological_validation": {
                "method": validation.get("method"),
                "split_time_utc": validation.get("split_time_utc"),
                "in_sample": {
                    "status": in_sample.get("status"),
                    "closed_trade_metrics": in_sample.get("closed_trade_metrics"),
                    "direction_breakdown": in_sample.get("direction_breakdown"),
                    "regime_direction_breakdown": in_sample.get("regime_direction_breakdown"),
                },
                "out_of_sample": {
                    "status": out_of_sample.get("status"),
                    "closed_trade_metrics": out_of_sample.get("closed_trade_metrics"),
                    "direction_breakdown": out_of_sample.get("direction_breakdown"),
                    "regime_direction_breakdown": out_of_sample.get("regime_direction_breakdown"),
                },
            },
            "cost_sensitivity_only_not_actual_costs": report.get(
                "cost_sensitivity_only_not_actual_costs"
            ),
        }
    return {
        "mode": "PAPER_RESEARCH_ONLY",
        "production_signal_engine_used": False,
        "actual_exchange_costs_applied": False,
        "feeds": summary,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/market_history")
    parser.add_argument("--output", default="backtest_results/available_history_research.json")
    args = parser.parse_args()
    reports = {}
    for (market, interval), interval_ms in FEEDS.items():
        rows = load_feed(args.root, market, interval, interval_ms)
        report = evaluate(rows)
        split_index = int(len(rows) * 0.70)
        in_sample = evaluate(rows, end_index=split_index)
        out_of_sample = evaluate(rows, start_index=split_index)
        def validation_view(result):
            return {
                "status": result.get("status"),
                "segment_start_index": result.get("segment_start_index"),
                "segment_end_index_exclusive": result.get("segment_end_index_exclusive"),
                "closed_trade_metrics": result.get("closed_trade_metrics"),
                "direction_breakdown": result.get("direction_breakdown"),
                "regime_direction_breakdown": result.get("regime_direction_breakdown"),
                "open_at_archive_end": result.get("open_at_archive_end"),
            }
        report["chronological_validation"] = {
            "method": "70/30 chronological split; prior candles are indicator warmup only; no shuffling",
            "split_index": split_index,
            "split_time_utc": datetime.fromtimestamp(rows[split_index]["time"]/1000, timezone.utc).isoformat()
                if split_index < len(rows) else None,
            "in_sample": validation_view(in_sample),
            "out_of_sample": validation_view(out_of_sample),
            "limitations": [
                "One short chronological holdout is preliminary, not proof of durable edge.",
                "Open positions at each segment boundary are marked but excluded from closed-trade metrics.",
                "Gross R only; actual trading costs are not deducted.",
            ],
        }
        reports[f"{market}:{interval}"] = report
    payload = {
        "mode": "PAPER_RESEARCH_ONLY",
        "overall_status": "COMPLETED_WITH_DATA" if any(
            report["status"] == "RESEARCH_ONLY" for report in reports.values()
        ) else "NO_USABLE_DATA",
        "production_signal_engine_used": False,
        "synthetic_data_used": False,
        "cross_exchange_data_used": False,
        "feeds": reports,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    console_report = build_console_summary(reports)
    console_report["output"] = str(output)
    console_report["overall_status"] = payload["overall_status"]
    print(json.dumps(console_report, ensure_ascii=False, indent=2))
    if payload["overall_status"] == "NO_USABLE_DATA":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
