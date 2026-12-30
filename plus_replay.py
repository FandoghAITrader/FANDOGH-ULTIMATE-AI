"""Historical PAPER replay harness for FANDOGH PLUS.

Downloads only validated Toobit USDT perpetual data. Funding-adjusted metrics
are emitted only when complete funding and exact 1m mark-price history exist.
This module never submits orders or changes production state.
"""
import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from plus_research import (
    fetch_historical_research_snapshot,
    shadow_sweep_fvg,
    apply_funding_to_trade,
)


def _trade_metrics(trades, value_key="net_r"):
    closed = [item for item in trades if item.get("status") == "CLOSED"]
    values = [float(item[value_key]) for item in closed]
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


def _validate_contract_quantity(quantity_contracts, rules):
    try:
        quantity = Decimal(str(quantity_contracts))
        multiplier = Decimal(str(rules["contract_multiplier"]))
        step = Decimal(str(rules["step_size"]))
        min_qty = Decimal(str(rules["min_qty"]))
        max_qty = Decimal(str(rules["max_qty"]))
    except (KeyError, InvalidOperation, TypeError, ValueError) as error:
        raise ValueError("valid quantity and complete Toobit contract rules are required") from error
    if (
        not all(value.is_finite() for value in (quantity, multiplier, step, min_qty, max_qty))
        or quantity <= 0 or multiplier <= 0 or step <= 0
        or min_qty <= 0 or max_qty < min_qty
    ):
        raise ValueError("invalid contract quantity/rule values")
    underlying = quantity * multiplier
    steps = underlying / step
    if steps != steps.to_integral_value() or underlying < min_qty or underlying > max_qty:
        raise ValueError("quantity violates Toobit contract LOT_SIZE rules")
    return float(quantity)


def build_replay_report(
    snapshot, fee_rate, slippage_bps, funding_history=None,
    mark_price_history=None, quantity_contracts=None,
):
    if not isinstance(snapshot, dict) or snapshot.get("decision_effect") != "NONE":
        raise ValueError("isolated PAPER research snapshot is required")
    market = snapshot.get("market")
    interval = snapshot.get("timeframe")
    context = snapshot.get("market_context")
    candles = snapshot.get("candles")
    rules = snapshot.get("trading_rules")
    if market not in ("BTC/USD", "XAU/USD") or not isinstance(candles, pd.DataFrame):
        raise ValueError("unsupported or malformed research snapshot")
    result = shadow_sweep_fvg(
        candles, market=market, market_context=context,
        fee_rate=fee_rate, slippage_bps=slippage_bps,
    )
    trades = result["trades"]
    closed = [trade for trade in trades if trade["status"] == "CLOSED"]
    funding_requested = (
        funding_history is not None
        or mark_price_history is not None
        or quantity_contracts is not None
    )
    funding_windows = []
    for trade in closed:
        try:
            entry_index = int(trade["entry_index"])
            exit_index = int(trade["exit_index"])
            entry_time = int(candles["time"].iloc[entry_index])
            exit_time = int(candles["time"].iloc[exit_index])
        except (KeyError, IndexError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("closed trade has invalid candle indices/timestamps") from error
        if entry_index < 0 or exit_index < entry_index:
            raise ValueError("closed trade has invalid holding indices")
        trade["entry_time_ms"] = entry_time
        trade["exit_time_ms"] = exit_time
        if exit_time < entry_time:
            raise ValueError("closed trade exit timestamp precedes entry")
        if exit_time == entry_time:
            # Funding settles only after entry; a zero-duration trade cannot
            # cross a settlement and must not trigger a pointless API request.
            trade["funding"] = {
                "status": "NOT_REQUIRED_NO_SETTLEMENTS",
                "funding_event_count": 0,
                "funding_cost_quote": 0.0,
                "funding_r": 0.0,
                "decision_effect": "NONE",
                "mode": "PAPER_RESEARCH_ONLY",
            }
            trade["net_r_after_funding"] = float(trade["net_r"])
        else:
            funding_windows.append((trade, entry_time, exit_time))

    if funding_requested and not funding_windows:
        raise ValueError("funding adjustment is not applicable: no positive-duration closed trades")
    funding_applied = False
    funding_events = 0
    if funding_requested:
        if not closed or not isinstance(funding_history, dict) or not isinstance(mark_price_history, dict):
            raise ValueError("complete funding and mark-price histories are required for funding adjustment")
        quantity = _validate_contract_quantity(quantity_contracts, rules)
        for trade, entry_time, exit_time in funding_windows:
            adjusted = apply_funding_to_trade(
                trade, funding_history, mark_price_history,
                entry_time, exit_time, quantity, rules,
            )
            trade["funding"] = adjusted
            trade["net_r_after_funding"] = adjusted["net_r_after_funding"]
            funding_events += adjusted["funding_event_count"]
        funding_applied = True
    else:
        quantity = None

    sides = {}
    sides_after_funding = {}
    for side in ("LONG", "SHORT"):
        side_trades = [trade for trade in closed if trade["side"] == side]
        sides[side] = _trade_metrics(side_trades)
        if funding_applied:
            sides_after_funding[side] = _trade_metrics(side_trades, "net_r_after_funding")

    serialized = candles[["time", "open", "high", "low", "close", "volume"]].to_json(
        orient="records", double_precision=15
    ).encode("utf-8")
    assumptions = dict(result.get("assumptions") or {})
    assumptions["raw_shadow_replay_funding_included"] = False
    assumptions["funding_adjustment_applied"] = funding_applied
    assumptions["funding_adjustment_scope"] = (
        "CLOSED_TRADES_WITH_POSITIVE_HOLDING_DURATION" if funding_applied else "NONE"
    )

    report = {
        "schema_version": 2,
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
            "funding_included": funding_applied,
            "funding_status": (
                "APPLIED" if funding_applied
                else "NOT_REQUIRED_NO_SETTLEMENTS" if closed and not funding_windows
                else "NOT_APPLIED"
            ),
            "funding_event_count": funding_events,
            "quantity_contracts": quantity,
        },
        "overall": _trade_metrics(trades),
        "by_side": sides,
        "open_at_end": sum(t["status"] == "OPEN_AT_END" for t in trades),
        "trades": trades,
        "assumptions": assumptions,
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
        "orders_submitted": 0,
        "profitability_claim": False,
    }
    if funding_applied:
        report["overall_after_funding"] = _trade_metrics(trades, "net_r_after_funding")
        report["by_side_after_funding"] = sides_after_funding
    return report


def run_historical_replay(
    market, interval, start_time_ms, end_time_ms, fee_rate,
    slippage_bps, quantity_contracts=None,
):
    snapshot = fetch_historical_research_snapshot(
        market, interval, start_time_ms, end_time_ms
    )
    # First determine holding windows from the raw shadow replay.
    preliminary = shadow_sweep_fvg(
        snapshot["candles"], market=market,
        market_context=snapshot["market_context"],
        fee_rate=fee_rate, slippage_bps=slippage_bps,
    )
    closed = [trade for trade in preliminary["trades"] if trade["status"] == "CLOSED"]
    funding_windows = []
    for trade in closed:
        entry_time = int(snapshot["candles"]["time"].iloc[trade["entry_index"]])
        exit_time = int(snapshot["candles"]["time"].iloc[trade["exit_index"]])
        if exit_time < entry_time:
            raise ValueError("closed trade exit timestamp precedes entry")
        if exit_time > entry_time:
            funding_windows.append((entry_time, exit_time))
    if not funding_windows:
        # No positive holding duration means no funding settlement can apply.
        return build_replay_report(snapshot, fee_rate, slippage_bps)
    if quantity_contracts is None:
        raise ValueError("--quantity-contracts is required when the replay contains funding-eligible closed trades")
    _validate_contract_quantity(quantity_contracts, snapshot["trading_rules"])

    from market_data import fetch_historical_funding_rates, fetch_historical_mark_prices

    funding_start = min(window[0] for window in funding_windows)
    history_end = max(window[1] for window in funding_windows)
    # Exact settlement marks are required; the downloader records empty pages,
    # and the adjustment layer rejects any such incomplete range.
    funding = fetch_historical_funding_rates(market, funding_start, history_end)
    marks = fetch_historical_mark_prices(
        market, funding_start, history_end, interval="1m",
    )
    return build_replay_report(
        snapshot, fee_rate, slippage_bps,
        funding_history=funding, mark_price_history=marks,
        quantity_contracts=quantity_contracts,
    )


def main():
    parser = argparse.ArgumentParser(description="FANDOGH PLUS historical PAPER replay")
    parser.add_argument("--market", choices=("BTC/USD", "XAU/USD"), required=True)
    parser.add_argument("--timeframe", choices=("5m", "15m", "1h", "4h", "1d"), default="1h")
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--fee-rate", type=float, required=True, help="fee rate per side, e.g. 0.0006")
    parser.add_argument("--slippage-bps", type=float, required=True, help="slippage basis points per side")
    parser.add_argument("--quantity-contracts", type=float, help="explicit PAPER quantity in Toobit contracts")
    parser.add_argument("--output", default="artifacts/fandogh_plus_replay.json")
    args = parser.parse_args()
    if args.days < 2 or args.days > 3650:
        parser.error("--days must be between 2 and 3650")
    if not math.isfinite(args.fee_rate) or not 0 <= args.fee_rate < 0.05:
        parser.error("--fee-rate must be finite and in [0, 0.05)")
    if not math.isfinite(args.slippage_bps) or not 0 <= args.slippage_bps <= 500:
        parser.error("--slippage-bps must be finite and in [0, 500]")
    if args.quantity_contracts is not None and (
        not math.isfinite(args.quantity_contracts) or args.quantity_contracts <= 0
    ):
        parser.error("--quantity-contracts must be finite and positive")
    end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    start_ms = end_ms - args.days * 86_400_000
    report = run_historical_replay(
        args.market, args.timeframe, start_ms, end_ms,
        args.fee_rate, args.slippage_bps, args.quantity_contracts,
    )
    destination = Path(args.output)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    summary = {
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
    }
    if report["cost_model"]["funding_included"]:
        summary["expectancy_after_funding_r"] = report["overall_after_funding"]["expectancy_net_r"]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
