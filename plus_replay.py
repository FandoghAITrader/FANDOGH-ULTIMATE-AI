"""Historical PAPER replay harness for FANDOGH PLUS.

Downloads only validated Toobit USDT perpetual candles. Produces a deterministic
research report; it never submits orders or changes production state.
"""
import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from plus_research import fetch_historical_research_snapshot, shadow_sweep_fvg


def _trade_metrics(trades):
    closed = [item for item in trades if item.get("status") == "CLOSED"]
    values = [float(item["net_r"]) for item in closed]
    wins = [value for value in values if value > 0]
    losses = [-value for value in values if value < 0]
    equity = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for value in values:
        equity += value
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, peak - equity)
    gross_profit = sum(wins)
    gross_loss = sum(losses)
    return {
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_percent": round(100.0 * len(wins) / len(values), 2) if values else None,
        "expectancy_net_r": round(sum(values) / len(values), 6) if values else None,
        "total_net_r": round(sum(values), 6) if values else None,
        "profit_factor": round(gross_profit / gross_loss, 6) if gross_loss else (None if not gross_profit else "INF"),
        "max_drawdown_r": round(max_drawdown, 6),
        "average_win_r": round(sum(wins) / len(wins), 6) if wins else None,
        "average_loss_r": round(-sum(losses) / len(losses), 6) if losses else None,
    }


def build_replay_report(snapshot, fee_rate, slippage_bps):
    if not isinstance(snapshot, dict) or snapshot.get("decision_effect") != "NONE":
        raise ValueError("isolated PAPER research snapshot is required")
    market = snapshot.get("market")
    interval = snapshot.get("timeframe")
    context = snapshot.get("market_context")
    candles = snapshot.get("candles")
    if market not in ("BTC/USD", "XAU/USD") or not isinstance(candles, pd.DataFrame):
        raise ValueError("unsupported or malformed research snapshot")
    result = shadow_sweep_fvg(
        candles, market=market, market_context=context,
        fee_rate=fee_rate, slippage_bps=slippage_bps,
    )
    trades = result["trades"]
    closed = [trade for trade in trades if trade["status"] == "CLOSED"]
    sides = {}
    for side in ("LONG", "SHORT"):
        sides[side] = _trade_metrics([trade for trade in closed if trade["side"] == side])
    serialized = candles[["time", "open", "high", "low", "close", "volume"]].to_json(
        orient="records", double_precision=15
    ).encode("utf-8")
    return {
        "schema_version": 1,
        "project": "FANDOGH ULTIMATE AI",
        "research_module": "FANDOGH PLUS",
        "market": market,
        "symbol": context["source_symbol"],
        "instrument_type": context["instrument_type"],
        "timeframe": interval,
        "coverage": {
            "start_time_ms": int(candles["time"].iloc[0]),
            "end_time_ms": int(candles["time"].iloc[-1]),
            "candle_count": len(candles),
            "completed_candles_only": True,
            "gap_validation": "PASSED_BY_CANONICAL_TOOBIT_DOWNLOADER",
            "sha256": hashlib.sha256(serialized).hexdigest(),
        },
        "cost_model": {
            "fee_rate_per_side": float(fee_rate),
            "slippage_bps_per_side": float(slippage_bps),
            "funding_included": False,
            "funding_status": "NOT_APPLIED",
        },
        "overall": _trade_metrics(trades),
        "by_side": sides,
        "open_at_end": sum(t["status"] == "OPEN_AT_END" for t in trades),
        "trades": trades,
        "assumptions": result["assumptions"],
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
        "orders_submitted": 0,
        "profitability_claim": False,
    }


def run_historical_replay(market, interval, start_time_ms, end_time_ms, fee_rate, slippage_bps):
    snapshot = fetch_historical_research_snapshot(
        market, interval, start_time_ms, end_time_ms
    )
    return build_replay_report(snapshot, fee_rate, slippage_bps)


def main():
    parser = argparse.ArgumentParser(description="FANDOGH PLUS historical PAPER replay")
    parser.add_argument("--market", choices=("BTC/USD", "XAU/USD"), required=True)
    parser.add_argument("--timeframe", choices=("5m", "15m", "1h", "4h", "1d"), default="1h")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--fee-rate", type=float, required=True, help="fee rate per side, e.g. 0.0006")
    parser.add_argument("--slippage-bps", type=float, required=True, help="slippage basis points per side")
    parser.add_argument("--output", default="artifacts/fandogh_plus_replay.json")
    args = parser.parse_args()
    if args.days < 2 or args.days > 3650:
        parser.error("--days must be between 2 and 3650")
    if not math.isfinite(args.fee_rate) or not 0 <= args.fee_rate < 0.05:
        parser.error("--fee-rate must be finite and in [0, 0.05)")
    if not math.isfinite(args.slippage_bps) or not 0 <= args.slippage_bps <= 500:
        parser.error("--slippage-bps must be finite and in [0, 500]")
    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = end_ms - args.days * 86_400_000
    report = run_historical_replay(
        args.market, args.timeframe, start_ms, end_ms,
        args.fee_rate, args.slippage_bps,
    )
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({
        "status": "OK",
        "output": str(destination),
        "market": report["market"],
        "timeframe": report["timeframe"],
        "candles": report["coverage"]["candle_count"],
        "closed_trades": report["overall"]["closed_trades"],
        "expectancy_net_r": report["overall"]["expectancy_net_r"],
        "max_drawdown_r": report["overall"]["max_drawdown_r"],
        "funding_status": report["cost_model"]["funding_status"],
        "mode": report["mode"],
        "orders_submitted": 0,
    }, indent=2))


if __name__ == "__main__":
    main()
