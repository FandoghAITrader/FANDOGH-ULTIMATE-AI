"""Chronological out-of-sample evaluation for FANDOGH PLUS.

Fixed-rule walk-forward replay only; no parameter training or optimization.
Optional funding adjustment uses verified Toobit USDT perpetual funding and
exact 1m mark-price history. This module never affects production decisions.
"""
import hashlib
import math

import pandas as pd

from plus_replay import _trade_metrics, _validate_contract_quantity
from plus_research import apply_funding_to_trade, shadow_sweep_fvg


def walk_forward_replay(
    candles,
    market,
    market_context,
    fee_rate,
    slippage_bps,
    folds=5,
    warmup_rows=30,
    funding_history=None,
    mark_price_history=None,
    quantity_contracts=None,
    trading_rules=None,
):
    if not isinstance(candles, pd.DataFrame):
        raise ValueError("candles must be a pandas DataFrame")
    if isinstance(folds, bool) or not isinstance(folds, int) or not 2 <= folds <= 20:
        raise ValueError("folds must be an integer between 2 and 20")
    if isinstance(warmup_rows, bool) or not isinstance(warmup_rows, int) or warmup_rows < 30:
        raise ValueError("warmup_rows must be an integer of at least 30")
    if market not in ("BTC/USD", "XAU/USD"):
        raise ValueError("unsupported research market")
    if not isinstance(market_context, dict):
        raise ValueError("verified perpetual market context is required")
    expected_symbol = {"BTC/USD": "BTC-SWAP-USDT", "XAU/USD": "XAU-SWAP-USDT"}[market]
    if (
        market_context.get("status") != "OK"
        or market_context.get("data_source") != "TOOBIT_PERPETUAL"
        or market_context.get("source_symbol") != expected_symbol
        or market_context.get("instrument_type") != "USDT_PERPETUAL"
    ):
        raise ValueError("walk-forward requires the matching Toobit USDT perpetual context")
    if isinstance(fee_rate, bool) or not isinstance(fee_rate, (int, float)) or not math.isfinite(fee_rate) or not 0 <= fee_rate < 0.05:
        raise ValueError("fee_rate must be finite and in [0, 0.05)")
    if isinstance(slippage_bps, bool) or not isinstance(slippage_bps, (int, float)) or not math.isfinite(slippage_bps) or not 0 <= slippage_bps <= 500:
        raise ValueError("slippage_bps must be finite and in [0, 500]")
    required_ohlcv = ["time", "open", "high", "low", "close", "volume"]
    if any(column not in candles.columns for column in required_ohlcv):
        raise ValueError("walk-forward replay requires complete OHLCV columns")
    numeric = candles[required_ohlcv].apply(pd.to_numeric, errors="coerce")
    prices = numeric[["open", "high", "low", "close"]]
    if (
        numeric.isna().any().any()
        or not prices.apply(lambda column: column.map(math.isfinite)).all().all()
        or not numeric["volume"].map(math.isfinite).all()
        or (prices <= 0).any().any()
        or (numeric["volume"] < 0).any()
        or (numeric["high"] < numeric[["open", "close", "low"]].max(axis=1)).any()
        or (numeric["low"] > numeric[["open", "close", "high"]].min(axis=1)).any()
    ):
        raise ValueError("OHLCV values must be finite and internally consistent")
    times = pd.to_numeric(candles["time"], errors="coerce")
    if (
        times.isna().any()
        or not times.map(math.isfinite).all()
        or (times % 1 != 0).any()
        or times.duplicated().any()
        or not times.is_monotonic_increasing
    ):
        raise ValueError("walk-forward timestamps must be finite integer milliseconds, unique, and ascending")
    available = len(candles) - warmup_rows
    if available < folds:
        raise ValueError("not enough out-of-sample candles for the requested fold count")

    funding_requested = any(value is not None for value in (
        funding_history, mark_price_history, quantity_contracts, trading_rules,
    ))
    if funding_requested:
        if (
            not isinstance(funding_history, dict)
            or not isinstance(mark_price_history, dict)
            or not isinstance(trading_rules, dict)
            or quantity_contracts is None
        ):
            raise ValueError("complete funding, mark-price, quantity, and contract rules are required together")
        quantity = _validate_contract_quantity(quantity_contracts, trading_rules)
    else:
        quantity = None

    fingerprint_payload = candles[required_ohlcv].to_json(
        orient="split", date_format="iso", double_precision=15,
    )
    data_sha256 = hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()

    fold_reports = []
    all_trades = []
    funding_event_count = 0
    positive_duration_count = 0
    for fold_index in range(folds):
        test_start = warmup_rows + (available * fold_index // folds)
        test_end = warmup_rows + (available * (fold_index + 1) // folds)
        if test_end - test_start < 1:
            raise ValueError("each walk-forward fold must contain test candles")

        prefix = candles.iloc[:test_end].copy().reset_index(drop=True)
        result = shadow_sweep_fvg(
            prefix, market=market, market_context=market_context,
            fee_rate=fee_rate, slippage_bps=slippage_bps,
            start_index=test_start,
        )
        fold_trades = result["trades"]
        if any(
            trade.get("signal_index", -1) < test_start
            or trade.get("signal_index", -1) >= test_end
            for trade in fold_trades
        ):
            raise ValueError("strategy returned a trade outside its out-of-sample fold")
        closed = [trade for trade in fold_trades if trade.get("status") == "CLOSED"]
        fold_funding_events = 0
        if funding_requested:
            for trade in closed:
                try:
                    entry_index = int(trade["entry_index"])
                    exit_index = int(trade["exit_index"])
                    entry_time = int(times.iloc[entry_index])
                    exit_time = int(times.iloc[exit_index])
                except (KeyError, IndexError, TypeError, ValueError, OverflowError) as error:
                    raise ValueError("closed trade has invalid candle indices/timestamps") from error
                if entry_index < test_start or exit_index >= test_end or exit_index < entry_index:
                    raise ValueError("closed trade holding window escapes its out-of-sample fold")
                trade["entry_time_ms"] = entry_time
                trade["exit_time_ms"] = exit_time
                if exit_time == entry_time:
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
                    positive_duration_count += 1
                    adjusted = apply_funding_to_trade(
                        trade, funding_history, mark_price_history,
                        entry_time, exit_time, quantity, trading_rules,
                    )
                    trade["funding"] = adjusted
                    trade["net_r_after_funding"] = adjusted["net_r_after_funding"]
                    fold_funding_events += adjusted["funding_event_count"]
        funding_event_count += fold_funding_events
        fold_report = {
            "fold": fold_index + 1,
            "train_context_candles": test_start,
            "test_start_index": test_start,
            "test_end_index_exclusive": test_end,
            "test_start_time": int(times.iloc[test_start]),
            "test_end_time": int(times.iloc[test_end - 1]),
            "test_candles": test_end - test_start,
            "metrics": _trade_metrics(fold_trades),
            "open_at_fold_end": sum(t.get("status") == "OPEN_AT_END" for t in fold_trades),
            "closed_trades": len(closed),
        }
        if funding_requested:
            fold_report["metrics_after_funding"] = _trade_metrics(
                fold_trades, "net_r_after_funding"
            )
            fold_report["funding_event_count"] = fold_funding_events
        fold_reports.append(fold_report)
        all_trades.extend(fold_trades)

    if funding_requested and positive_duration_count == 0:
        raise ValueError("funding adjustment is not applicable: no positive-duration closed trades")
    closed_trades = [trade for trade in all_trades if trade.get("status") == "CLOSED"]
    total_test_candles = sum(fold["test_candles"] for fold in fold_reports)
    report = {
        "schema_version": 2 if funding_requested else 1,
        "project": "FANDOGH ULTIMATE AI",
        "research_module": "FANDOGH PLUS",
        "market": market,
        "symbol": market_context["source_symbol"],
        "instrument_type": market_context["instrument_type"],
        "data_source": market_context["data_source"],
        "timeframe": market_context.get("timeframe"),
        "data_sha256": data_sha256,
        "coverage_start_time": int(times.iloc[0]),
        "coverage_end_time": int(times.iloc[-1]),
        "fee_rate_per_side": float(fee_rate),
        "slippage_bps_per_side": float(slippage_bps),
        "cost_model": {
            "fee_and_slippage": "ROUND_TRIP_ESTIMATE",
            "funding_included": funding_requested,
            "funding_status": "APPLIED" if funding_requested else "NOT_APPLIED",
            "funding_event_count": funding_event_count,
            "quantity_contracts": quantity,
        },
        "fold_count": folds,
        "warmup_rows": warmup_rows,
        "test_candles": total_test_candles,
        "folds": fold_reports,
        "overall_oos": _trade_metrics(all_trades),
        "trades": all_trades,
        "closed_trade_count": len(closed_trades),
        "open_at_fold_boundaries": sum(fold["open_at_fold_end"] for fold in fold_reports),
        "training_mode": "HISTORICAL_CONTEXT_ONLY_NO_PARAMETER_FITTING",
        "positions_reset_at_fold_boundaries": True,
        "mode": "PAPER_RESEARCH_ONLY",
        "decision_effect": "NONE",
        "orders_submitted": 0,
        "profitability_claim": False,
        "limitations": [
            "No parameter fitting or optimization is performed.",
            "Unresolved positions are not carried into the next fold.",
            "Funding is applied only to closed trades using complete Toobit history and exact 1m mark prices." if funding_requested else "Funding is not included; use the verified funding adjustment workflow separately.",
            "Results are historical diagnostics and do not establish future profitability.",
        ],
    }
    if funding_requested:
        report["overall_after_funding"] = _trade_metrics(all_trades, "net_r_after_funding")
        report["by_side_after_funding"] = {
            side: _trade_metrics(
                [trade for trade in closed_trades if trade.get("side") == side],
                "net_r_after_funding",
            )
            for side in ("LONG", "SHORT")
        }
    return report
