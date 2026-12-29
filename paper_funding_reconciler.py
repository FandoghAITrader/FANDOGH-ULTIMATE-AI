"""Read-only reconciliation of settled Toobit funding for closed PAPER futures trades."""
import copy
import time
from datetime import datetime, timezone

from funding_engine import apply_historical_funding
from market_data import (
    fetch_historical_funding_rates,
    fetch_historical_mark_prices,
)
from paper_metrics import PaperMetrics


RETRY_INTERVAL_MS = 15 * 60_000
FINAL_FUNDING_STATUSES = {
    "MANUAL_CLOSE_CANDLE_TIME_UNAVAILABLE",
    "FUNDING_TIMING_METADATA_UNAVAILABLE",
    "FUNDING_TARGET_TIMING_UNAVAILABLE",
    "AMBIGUOUS_ENTRY_SETTLEMENT",
    "AMBIGUOUS_PARTIAL_EXIT_SETTLEMENT",
    "AMBIGUOUS_EXIT_CANDLE_SETTLEMENT",
    "SETTLEMENT_MARK_PRICE_MISSING",
    "SPECIAL_DIVIDEND_SETTLEMENT_UNSUPPORTED",
    "FUTURES_INSTRUMENT_TYPE_UNVERIFIED",
}


def _timestamp_ms(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
        if number > 0:
            return int(number * 1000 if number < 100_000_000_000 else number)
    except (TypeError, ValueError, OverflowError):
        pass
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except (TypeError, ValueError, OverflowError):
        return None


def _store_status(performance, record, status, error=None):
    performance.update_funding_reconciliation(record["id"], {
        "funding_included": False,
        "funding_pnl": None,
        "funding_payments": [],
        "funding_status": status,
        "funding_source": "TOOBIT_HISTORICAL_FUNDING_AND_MARK_PRICE",
        "funding_base_costs_available": False,
        "net_pnl_after_funding": None,
        "funding_error": error,
    })


def reconcile_closed_futures(performance, now_ms=None):
    """Reconcile settled funding once for eligible closed PAPER perpetual positions.

    Fee/slippage net PnL remains unavailable until its explicit model is present.
    Funding cash flow can still be measured independently and is never guessed.
    """
    if performance is None or not hasattr(performance, "records_snapshot"):
        return {"eligible": 0, "updated": 0, "failed": 0}

    current_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    records = performance.records_snapshot()
    if not isinstance(records, (list, tuple)):
        return {"eligible": 0, "updated": 0, "failed": 0}

    groups = {}
    updated = 0
    failed = 0

    for record in records:
        if (
            not isinstance(record, dict)
            or record.get("mode") != "PAPER_ONLY"
            or record.get("status") != "CLOSED"
        ):
            continue
        position = record.get("position_size")
        if not isinstance(position, dict):
            continue
        if position.get("instrument_type") != "USDT_PERPETUAL":
            if record.get("market") in ("BTC/USD", "XAU/USD"):
                _store_status(
                    performance, record, "FUTURES_INSTRUMENT_TYPE_UNVERIFIED"
                )
                failed += 1
            continue
        if record.get("funding_included") is True:
            continue

        status = str(record.get("funding_status") or "PENDING")
        if status in FINAL_FUNDING_STATUSES:
            continue
        checked_at = _timestamp_ms(record.get("funding_checked_at"))
        if checked_at is not None and current_ms - checked_at < RETRY_INTERVAL_MS:
            continue

        if record.get("funding_timing_version") != 1:
            _store_status(
                performance, record, "FUNDING_TIMING_METADATA_UNAVAILABLE"
            )
            failed += 1
            continue

        entry_time = record.get("entry_candle_time")
        exit_time = record.get("exit_candle_time")
        interval_ms = record.get("candle_interval_ms")
        highest = record.get("highest_target_hit", 0)
        target_times = record.get("target_hit_candle_times")
        if (
            isinstance(entry_time, bool) or not isinstance(entry_time, int) or entry_time <= 0
            or isinstance(exit_time, bool) or not isinstance(exit_time, int) or exit_time < entry_time
            or isinstance(interval_ms, bool) or not isinstance(interval_ms, int) or interval_ms <= 0
            or isinstance(highest, bool) or not isinstance(highest, int) or not 0 <= highest <= 3
            or not isinstance(target_times, list) or len(target_times) != 3
            or any(target_times[index] is None for index in range(highest))
        ):
            _store_status(
                performance, record, "FUNDING_TARGET_TIMING_UNAVAILABLE"
            )
            failed += 1
            continue

        market = record.get("market")
        groups.setdefault(market, []).append(copy.deepcopy(record))

    eligible = sum(len(items) for items in groups.values())

    for market, trades in groups.items():
        start_ms = min(item["entry_candle_time"] for item in trades)
        end_ms = max(
            item["exit_candle_time"] + item["candle_interval_ms"] - 1
            for item in trades
        )
        try:
            funding_history = fetch_historical_funding_rates(
                market, start_ms, end_ms
            )
            mark_history = fetch_historical_mark_prices(
                market, start_ms, end_ms, interval="1m"
            )
            funding_records = funding_history.get("records")
            mark_candles = mark_history.get("candles")
            history_complete = funding_history.get("pagination_complete") is True
            if not isinstance(funding_records, list) or not isinstance(mark_candles, list):
                raise ValueError("Malformed historical funding or mark-price response")
        except Exception as error:
            for trade in trades:
                _store_status(
                    performance, trade, "FUNDING_DATA_FETCH_FAILED",
                    error=f"{type(error).__name__}: {error}",
                )
                failed += 1
            continue

        for trade in trades:
            base_costs = PaperMetrics.trade_net_metrics(
                trade, require_funding=False
            )
            base_net = base_costs["net_pnl"] if base_costs is not None else 0.0
            funding_trade = copy.deepcopy(trade)
            funding_trade["costs"] = {
                "net_pnl_before_funding": base_net,
            }
            result = apply_historical_funding(
                trade=funding_trade,
                funding_records=funding_records,
                mark_price_candles=mark_candles,
                history_complete=history_complete,
                candle_interval_ms=trade["candle_interval_ms"],
            )
            result["funding_history_source"] = funding_history.get("source")
            result["funding_mark_source"] = mark_history.get("source")
            result["funding_base_costs_available"] = base_costs is not None
            result["net_pnl_after_funding"] = (
                result.get("net_pnl")
                if result.get("funding_included") and base_costs is not None
                else None
            )
            # The edge-quality pipeline consumes a single, explicit costs
            # object. Do not publish a funding-only result as net PnL when
            # the fee/slippage model or contract metadata is unavailable.
            result["costs"] = None
            if (
                result.get("funding_included") is True
                and base_costs is not None
                and result.get("net_pnl_after_funding") is not None
            ):
                result["costs"] = {
                    "gross_pnl": base_costs.get("gross_pnl"),
                    "fees": base_costs.get("fees"),
                    "slippage_bps": base_costs.get("slippage_bps"),
                    "slippage_cost": base_costs.get("slippage_cost"),
                    "net_pnl_before_funding": base_costs.get("net_pnl_before_funding"),
                    "funding_pnl": result.get("funding_pnl"),
                    "funding_included": True,
                    "net_pnl": result.get("net_pnl_after_funding"),
                    "cost_model_source": base_costs.get("cost_model_source"),
                    "funding_source": result.get("funding_source"),
                }
            if performance.update_funding_reconciliation(trade["id"], result):
                updated += 1
            else:
                failed += 1

    return {
        "eligible": eligible,
        "updated": updated,
        "failed": failed,
    }
