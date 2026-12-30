"""CLI runner for verified Toobit-perpetual FANDOGH PLUS walk-forward research.

PAPER research only: this module never submits orders or changes production state.
"""
import argparse
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path

from plus_replay import _validate_contract_quantity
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
    quantity_contracts=None,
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
    # Validate any supplied contract quantity against the verified Toobit
    # LOT_SIZE rules even when this particular sample has no closed trades.
    # Otherwise an invalid PAPER quantity could silently pass on a quiet sample.
    validated_quantity = None
    if quantity_contracts is not None:
        validated_quantity = _validate_contract_quantity(
            quantity_contracts, snapshot.get("trading_rules")
        )

    replay_args = {
        "folds": folds,
        "warmup_rows": warmup_rows,
    }
    preliminary = walk_forward_replay(
        snapshot["candles"], market, snapshot["market_context"],
        fee_rate, slippage_bps, **replay_args,
    )
    funding_windows = []
    for trade in preliminary.get("trades", []):
        if trade.get("status") != "CLOSED":
            continue
        try:
            entry_index = int(trade["entry_index"])
            exit_index = int(trade["exit_index"])
            entry_time = int(snapshot["candles"]["time"].iloc[entry_index])
            exit_time = int(snapshot["candles"]["time"].iloc[exit_index])
        except (KeyError, IndexError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("closed walk-forward trade has invalid candle indices/timestamps") from error
        if entry_index < 0 or exit_index < entry_index or exit_time < entry_time:
            raise ValueError("closed walk-forward trade has invalid holding window")
        if exit_time > entry_time:
            funding_windows.append((entry_time, exit_time))

    report = preliminary
    if funding_windows:
        if quantity_contracts is None:
            raise ValueError(
                "--quantity-contracts is required when walk-forward contains "
                "funding-eligible closed trades"
            )
        rules = snapshot.get("trading_rules")
        quantity = validated_quantity
        from market_data import fetch_historical_funding_rates, fetch_historical_mark_prices
        funding_start = min(window[0] for window in funding_windows)
        funding_end = max(window[1] for window in funding_windows)
        funding = fetch_historical_funding_rates(market, funding_start, funding_end)
        marks = fetch_historical_mark_prices(
            market, funding_start, funding_end, interval="1m",
        )
        report = walk_forward_replay(
            snapshot["candles"], market, snapshot["market_context"],
            fee_rate, slippage_bps,
            funding_history=funding,
            mark_price_history=marks,
            quantity_contracts=quantity,
            trading_rules=rules,
            **replay_args,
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
    parser.add_argument("--quantity-contracts", type=float, help="explicit PAPER quantity in Toobit contracts")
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
    if args.quantity_contracts is not None and (
        not math.isfinite(args.quantity_contracts) or args.quantity_contracts <= 0
    ):
        parser.error("--quantity-contracts must be finite and positive")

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
        quantity_contracts=args.quantity_contracts,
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
        "funding_status": report["cost_model"]["funding_status"],
        "mode": report["mode"],
        "orders_submitted": 0,
        "profitability_claim": False,
    }, indent=2))


if __name__ == "__main__":
    main()
