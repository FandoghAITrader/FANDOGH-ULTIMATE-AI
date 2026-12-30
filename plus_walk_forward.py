"""Chronological out-of-sample evaluation for FANDOGH PLUS.

This is a fixed-rule walk-forward replay, not parameter training or optimization.
Each fold uses only candles available up to its end; the strategy is allowed to
scan signals only from the fold's test start. Positions are closed at fold
boundaries for accounting purposes: unresolved positions remain OPEN_AT_END
and are excluded from closed-trade metrics.
"""
import hashlib
import math

import pandas as pd

from plus_replay import _trade_metrics
from plus_research import shadow_sweep_fvg


def walk_forward_replay(
    candles,
    market,
    market_context,
    fee_rate,
    slippage_bps,
    folds=5,
    warmup_rows=30,
):
    if not isinstance(candles, pd.DataFrame):
        raise ValueError("candles must be a pandas DataFrame")
    if isinstance(folds, bool) or not isinstance(folds, int) or not 2 <= folds <= 20:
        raise ValueError("folds must be an integer between 2 and 20")
    if (
        isinstance(warmup_rows, bool)
        or not isinstance(warmup_rows, int)
        or warmup_rows < 30
    ):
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

    fingerprint_frame = candles[required_ohlcv].copy()
    fingerprint_payload = fingerprint_frame.to_json(
        orient="split", date_format="iso", double_precision=15,
    )
    data_sha256 = hashlib.sha256(fingerprint_payload.encode("utf-8")).hexdigest()

    fold_reports = []
    all_trades = []
    for fold_index in range(folds):
        test_start = warmup_rows + (available * fold_index // folds)
        test_end = warmup_rows + (available * (fold_index + 1) // folds)
        if test_end - test_start < 1:
            raise ValueError("each walk-forward fold must contain test candles")

        # Expanding historical context, but signal scanning starts exactly at
        # test_start. No warm-up trade can consume the strategy's position slot.
        prefix = candles.iloc[:test_end].copy().reset_index(drop=True)
        result = shadow_sweep_fvg(
            prefix,
            market=market,
            market_context=market_context,
            fee_rate=fee_rate,
            slippage_bps=slippage_bps,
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
        fold_reports.append({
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
        })
        all_trades.extend(fold_trades)

    closed_trades = [trade for trade in all_trades if trade.get("status") == "CLOSED"]
    total_test_candles = sum(fold["test_candles"] for fold in fold_reports)
    return {
        "schema_version": 1,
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
        "cost_model": "ROUND_TRIP_FEE_AND_SLIPPAGE_ESTIMATE; FUNDING_EXCLUDED",
        "fold_count": folds,
        "warmup_rows": warmup_rows,
        "test_candles": total_test_candles,
        "folds": fold_reports,
        "overall_oos": _trade_metrics(all_trades),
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
            "Funding is not included; use the verified funding adjustment workflow separately.",
            "Results are historical diagnostics and do not establish future profitability.",
        ],
    }
