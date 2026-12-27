"""Exploratory EMA/ATR research on the verified, currently available Toobit archive.

This is NOT the production signal engine and does not estimate net profitability.
It uses only archived, completed same-venue candles; no synthetic filling.
"""
import argparse
import csv
import json
import math
from datetime import datetime, timezone
from pathlib import Path

FEEDS = {
    ("BTC_USDT_SPOT", "5m"): 300_000,
    ("BTC_USDT_SPOT", "15m"): 900_000,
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
                if (timestamp <= 0 or timestamp % interval_ms or min(o,h,low,c) <= 0
                    or volume < 0 or h < max(o,c,low) or low > min(o,c)):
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
    tr = []
    previous_close = None
    for row in rows:
        value = row["high"] - row["low"]
        if previous_close is not None:
            value = max(value, abs(row["high"]-previous_close),
                        abs(row["low"]-previous_close))
        tr.append(value)
        previous_close = row["close"]
    result = [None] * len(rows)
    for index in range(period-1, len(rows)):
        result[index] = sum(tr[index-period+1:index+1]) / period
    return result


def evaluate(rows):
    if len(rows) < MIN_CANDLES:
        return {"status": "INSUFFICIENT_SAMPLE", "candles": len(rows),
                "minimum_candles": MIN_CANDLES, "trades": []}
    closes = [row["close"] for row in rows]
    fast, slow, ranges = ema(closes, FAST_EMA), ema(closes, SLOW_EMA), atr(rows)
    trades = []
    index = max(SLOW_EMA, ATR_PERIOD)
    while index < len(rows)-1:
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
        for cursor in range(entry_index, len(rows)):
            bar = rows[cursor]
            hit_stop = bar["low"] <= stop if direction == "LONG" else bar["high"] >= stop
            hit_target = bar["high"] >= target if direction == "LONG" else bar["low"] <= target
            if hit_stop and hit_target:
                exit_record = (cursor, stop, "AMBIGUOUS_STOP_FIRST", -1.0)
                break
            if hit_stop:
                exit_record = (cursor, stop, "STOP", -1.0)
                break
            if hit_target:
                exit_record = (cursor, target, "TARGET", TARGET_R)
                break
            # A crossover in the opposite direction closes at this candle close.
            reversed_signal = (
                fast[cursor-1] >= slow[cursor-1] and fast[cursor] < slow[cursor]
                if direction == "LONG" else
                fast[cursor-1] <= slow[cursor-1] and fast[cursor] > slow[cursor]
            )
            if reversed_signal:
                pnl_r = ((bar["close"]-entry)/risk if direction=="LONG"
                         else (entry-bar["close"])/risk)
                exit_record = (cursor, bar["close"], "OPPOSITE_CROSS", pnl_r)
                break
        if exit_record is None:
            cursor = len(rows)-1
            close = rows[cursor]["close"]
            pnl_r = ((close-entry)/risk if direction=="LONG" else (entry-close)/risk)
            exit_record = (cursor, close, "END_OF_ARCHIVE", pnl_r)
        exit_index, exit_price, reason, pnl_r = exit_record
        trades.append({
            "direction": direction,
            "signal_time_utc": datetime.fromtimestamp(rows[index]["time"]/1000, timezone.utc).isoformat(),
            "entry_time_utc": datetime.fromtimestamp(rows[entry_index]["time"]/1000, timezone.utc).isoformat(),
            "exit_time_utc": datetime.fromtimestamp(rows[exit_index]["time"]/1000, timezone.utc).isoformat(),
            "entry": round(entry, 10), "stop": round(stop, 10),
            "target": round(target, 10), "exit": round(exit_price, 10),
            "exit_reason": reason, "gross_r": round(pnl_r, 6),
        })
        index = exit_index+1
    closed = [trade for trade in trades if trade["exit_reason"] != "END_OF_ARCHIVE"]
    wins = sum(1 for trade in closed if trade["gross_r"] > 0)
    losses = sum(1 for trade in closed if trade["gross_r"] < 0)
    gross_r = sum(trade["gross_r"] for trade in trades)
    return {
        "status": "RESEARCH_ONLY",
        "candles": len(rows),
        "first_candle_utc": datetime.fromtimestamp(rows[0]["time"]/1000, timezone.utc).isoformat(),
        "last_candle_utc": datetime.fromtimestamp(rows[-1]["time"]/1000, timezone.utc).isoformat(),
        "strategy": "EMA20/EMA50 crossover; ATR14 stop 1.5x; target 2R; opposite-cross exit",
        "closed_trades": len(closed),
        "wins": wins, "losses": losses,
        "win_rate_percent": round(100*wins/len(closed), 2) if closed else None,
        "gross_r_total_including_open_mark": round(gross_r, 6),
        "average_gross_r_per_trade": round(gross_r/len(trades), 6) if trades else None,
        "open_at_archive_end": sum(1 for trade in trades if trade["exit_reason"]=="END_OF_ARCHIVE"),
        "trades": trades,
        "limitations": [
            "Exploratory baseline only; NOT the production FANDOGH signal engine.",
            "Gross R only: fees, slippage, spread and funding are not deducted.",
            "Conservative stop-first handling when stop and target touch in one candle.",
            "Small samples are descriptive only and do not establish an edge.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default="data/market_history")
    parser.add_argument("--output", default="backtest_results/available_history_research.json")
    args = parser.parse_args()
    reports = {}
    for (market, interval), interval_ms in FEEDS.items():
        rows = load_feed(args.root, market, interval, interval_ms)
        reports[f"{market}:{interval}"] = evaluate(rows)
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
    print(json.dumps({
        "output": str(output), "overall_status": payload["overall_status"],
        "feeds": {key: {k: value.get(k) for k in
            ("status","candles","closed_trades","wins","losses","win_rate_percent","gross_r_total_including_open_mark")}
            for key, value in reports.items()},
    }, ensure_ascii=False, indent=2))
    if payload["overall_status"] == "NO_USABLE_DATA":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
