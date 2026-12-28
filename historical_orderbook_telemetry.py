"""Historical PAPER entry-quote observations from the Toobit order-book archive.

Quotes are observations only, never simulated fills. The lookup is strictly
backward-looking and fails closed when no fresh prior snapshot exists.
"""
from collections import Counter
import math

from execution_cost_engine import ExecutionCostEngine
from orderbook_archive_loader import load_orderbook_snapshot


def observe_historical_entry_quote(
    trade,
    market,
    trading_rules,
    cost_model=None,
    archive_root="data/order_book_history",
    max_age_seconds=120.0,
):
    base = {
        "status": "UNAVAILABLE",
        "observation_type": "HISTORICAL_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
        "quote_is_execution_fill": False,
        "reason": None,
        "decision_time_ms": None,
        "book_time": None,
        "book_age_seconds": None,
        "entry_quote_status": "UNAVAILABLE",
        "execution_cost_status": "UNAVAILABLE",
        "entry_quote_side": None,
        "entry_quote_price": None,
        "entry_quote_mid": None,
        "entry_quote_spread_bps": None,
        "entry_spread_cost_usdt": None,
        "entry_quote_adverse_cost_usdt": None,
        "entry_fee_estimate_usdt": None,
        "entry_fee_status": "NOT_CONFIGURED",
        "depth_impact_status": "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT",
        "depth_impact_estimate_usdt": None,
    }
    if not isinstance(trade, dict):
        base["reason"] = "INVALID_TRADE_RECORD"
        return base
    position = trade.get("position_size")
    if not isinstance(position, dict):
        base["reason"] = "POSITION_SIZE_UNAVAILABLE"
        return base
    entry_time = trade.get("entry_candle_time")
    if isinstance(entry_time, bool):
        base["reason"] = "ENTRY_TIMESTAMP_UNAVAILABLE"
        return base
    try:
        decision_ms = int(entry_time)
    except (TypeError, ValueError, OverflowError):
        base["reason"] = "ENTRY_TIMESTAMP_UNAVAILABLE"
        return base
    if decision_ms <= 0:
        base["reason"] = "ENTRY_TIMESTAMP_UNAVAILABLE"
        return base
    if not isinstance(trading_rules, dict):
        base["reason"] = "PERPETUAL_RULES_UNAVAILABLE"
        return base

    try:
        snapshot = load_orderbook_snapshot(
            archive_root=archive_root,
            market=market,
            decision_time_ms=decision_ms,
            max_age_seconds=max_age_seconds,
        )
    except (OSError, ValueError, TypeError) as error:
        base["reason"] = "ORDERBOOK_ARCHIVE_INVALID"
        base["archive_error"] = f"{type(error).__name__}: {error}"
        return base
    if snapshot.get("status") != "OK":
        base["reason"] = snapshot.get("reason", "ORDERBOOK_UNAVAILABLE")
        base["decision_time_ms"] = decision_ms
        base["max_age_seconds"] = max_age_seconds
        return base

    context = {
        "data_source": snapshot["data_source"],
        "instrument_type": snapshot["instrument_type"],
        "contract_symbol": snapshot["contract_symbol"],
        "contract_multiplier": trading_rules.get("contract_multiplier"),
        "best_bid": snapshot["best_bid"],
        "best_ask": snapshot["best_ask"],
        "book_mid_price": snapshot["book_mid_price"],
        "book_time": snapshot["book_time"],
        "book_age_seconds": snapshot["book_age_seconds"],
        "depth_source": snapshot["book_source"],
        "depth_quantity_unit": snapshot["quantity_unit"],
    }
    fee_rate = (
        cost_model.get("fee_rate")
        if isinstance(cost_model, dict) else None
    )
    fee_source = (
        cost_model.get("source")
        if isinstance(cost_model, dict) else None
    )
    observation = ExecutionCostEngine.estimate_entry(
        market=market,
        direction=trade.get("direction"),
        planned_entry=trade.get("entry"),
        position_size=position,
        market_context=context,
        fee_rate=fee_rate,
        fee_source=fee_source,
        now_ms=decision_ms,
    )
    observation.update({
        "status": (
            "QUOTE_OBSERVED"
            if observation.get("entry_quote_status") == "OK"
            else "UNAVAILABLE"
        ),
        "observation_type": "HISTORICAL_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
        "quote_is_execution_fill": False,
        "reason": (
            None if observation.get("entry_quote_status") == "OK"
            else observation.get("entry_quote_status")
        ),
        "decision_time_ms": decision_ms,
        "book_time": snapshot["book_time"],
        "book_age_seconds": snapshot["book_age_seconds"],
        "contract_symbol": snapshot["contract_symbol"],
        "book_source": snapshot["book_source"],
        "quantity_unit": snapshot["quantity_unit"],
        "max_age_seconds": max_age_seconds,
    })
    return observation


def summarize_historical_entry_quotes(trades):
    records = [
        trade.get("entry_quote_observation")
        for trade in trades
        if isinstance(trade, dict)
        and isinstance(trade.get("entry_quote_observation"), dict)
    ]
    observed = [
        item for item in records if item.get("status") == "QUOTE_OBSERVED"
    ]
    reasons = Counter(
        item.get("reason") or "UNSPECIFIED"
        for item in records if item.get("status") != "QUOTE_OBSERVED"
    )
    spreads = [
        float(item["entry_quote_spread_bps"])
        for item in observed
        if isinstance(item.get("entry_quote_spread_bps"), (int, float))
        and math.isfinite(float(item["entry_quote_spread_bps"]))
        and float(item["entry_quote_spread_bps"]) >= 0
    ]
    return {
        "source": "TOOBIT_USDT_PERPETUAL_ORDER_BOOK_ARCHIVE",
        "observation_type": "HISTORICAL_TOP_OF_BOOK_OBSERVATION_NOT_EXECUTION",
        "quote_is_execution_fill": False,
        "max_quote_age_seconds": 120.0,
        "trades_with_observation_attempt": len(records),
        "quotes_observed": len(observed),
        "quotes_unavailable": len(records) - len(observed),
        "unavailable_reasons": dict(sorted(reasons.items())),
        "mean_observed_spread_bps": (
            round(sum(spreads) / len(spreads), 8) if spreads else None
        ),
        "max_observed_spread_bps": max(spreads) if spreads else None,
        "depth_impact_status": "WITHHELD_UNVERIFIED_DEPTH_QUANTITY_UNIT",
        "pnl_or_fill_model_changed": False,
    }
