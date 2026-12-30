"""CLI runner for verified Toobit-perpetual FANDOGH PLUS walk-forward research.

PAPER research only: this module never submits orders or changes production state.
"""
import argparse
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from plus_research import fetch_historical_research_snapshot
from plus_walk_forward import walk_forward_replay


def run_historical_walk_forward(
    market,
    interval,
    start_time_ms,
    end_time_ms,
    fee_rate,
    slippage_bps,
    folds=5,
    warmup_rows=250,
):
    snapshot = fetch_historical_research_snapshot(
        market, interval, start_time_ms, end_time_ms
    )
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("market") != market
        or snapshot.get("timeframe") != interval
        or snapshot.get("mode") != "PAPER_RESEARCH_ONLY"
        or snapshot.get("decision_effect") != "NONE"
    ):
        raise ValueError("verified PAPER research snapshot is required")
    report = walk_forward_replay(
        snapshot["candles"],
        market,
        snapshot["market_context"],
        fee_rate,
        slippage_bps,
        folds=folds,
        warmup_rows=warmup_rows,
    )
    report["requested_coverage"] = {
        "start_time_ms": int(start_time_ms),
        "end_time_ms": int(end_time_ms),
        "verified_snapshot_start_time_ms": snapshot["requested_start_time"],
        "verified_snapshot_end_time_ms": snapshot["requested_end_time"],
    }
    report["trading_rules_verified"] = True
    report["mode"] = "PAPER_RESEARCH_ONLY"
    report["decision_effect"] = "NONE"
    report["orders_submitted"] = 0
    return report


def _write_json_atomic(destination, payload):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(payload, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    return destination


def main():
    parser = argparse.ArgumentParser(
        description="FANDOGH PLUS verified Toobit perpetual walk-forward PAPER replay"
    )
    parser.add_argument("--market", choices=("BTC/USD", "XAU/USD"), required=True)
    parser.add_argument("--timeframe", choices=("5m", "15m", "1h", "4h", "1d"), default="1h")
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--fee-rate", type=float, required=True, help="fee rate per side")
    parser.add_argument("--slippage-bps", type=float, required=True, help="slippage basis points per side")
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--warmup-rows", type=int, default=250)
    parser.add_argument("--output", default="artifacts/fandogh_plus_walk_forward.json")
    args = parser.parse_args()

    if args.days < 2 or args.days > 3650:
        parser.error("--days must be between 2 and 3650")
    if not math.isfinite(args.fee_rate) or not 0 <= args.fee_rate < 0.05:
        parser.error("--fee-rate must be finite and in [0, 0.05)")
    if not math.isfinite(args.slippage_bps) or not 0 <= args.slippage_bps <= 500:
        parser.error("--slippage-bps must be finite and in [0, 500]")
    if not 2 <= args.folds <= 20:
        parser.error("--folds must be between 2 and 20")
    if args.warmup_rows < 30:
        parser.error("--warmup-rows must be at least 30")

    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = end_ms - args.days * 86_400_000
    report = run_historical_walk_forward(
        args.market,
        args.timeframe,
        start_ms,
        end_ms,
        args.fee_rate,
        args.slippage_bps,
        folds=args.folds,
        warmup_rows=args.warmup_rows,
    )
    destination = _write_json_atomic(args.output, report)
    print(json.dumps({
        "status": "OK",
        "output": str(destination),
        "market": report["market"],
        "timeframe": report["timeframe"],
        "folds": report["fold_count"],
        "oos_candles": report["test_candles"],
        "closed_trades": report["closed_trade_count"],
        "expectancy_net_r": report["overall_oos"]["expectancy_net_r"],
        "open_at_fold_boundaries": report["open_at_fold_boundaries"],
        "mode": report["mode"],
        "orders_submitted": 0,
        "profitability_claim": False,
    }, indent=2))


if __name__ == "__main__":
    main()
