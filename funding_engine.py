"""Historical Toobit funding settlement accounting for PAPER backtests.

Funding is applied only from settled historical records and a one-minute mark-price
candle whose timestamp matches the settlement minute. Its open is a minute-level
proxy, not a tick-level settlement quote. Ambiguous intrabar exposure changes
fail closed instead of inventing an execution order.
"""
import math


def _finite(value):
    if isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError, OverflowError):
        return False


def apply_historical_funding(
    trade,
    funding_records,
    mark_price_candles,
    history_complete,
    candle_interval_ms=3_600_000,
):
    """Return funding accounting for one closed perpetual trade.

    funding_pnl is signed cash flow: positive means received, negative means
    paid. Mark-price candles must contain an exact settlement timestamp;
    its open is used as a minute-level proxy, not a tick-level settlement quote.
    """
    base = {
        "funding_included": False,
        "funding_pnl": None,
        "net_pnl": None,
        "funding_payments": [],
        "funding_status": None,
        "funding_source": "TOOBIT_HISTORICAL_SETTLEMENTS_AND_1M_MARK_OPEN_PROXY",
    }
    if not isinstance(trade, dict) or trade.get("status") != "CLOSED":
        return {**base, "funding_status": "NOT_A_CLOSED_TRADE"}
    costs = trade.get("costs")
    if not isinstance(costs, dict) or not _finite(costs.get("net_pnl_before_funding")):
        return {**base, "funding_status": "BASE_COSTS_UNAVAILABLE"}
    if not history_complete:
        return {**base, "funding_status": "FUNDING_HISTORY_INCOMPLETE"}
    if trade.get("direction") not in ("LONG", "SHORT"):
        return {**base, "funding_status": "INVALID_DIRECTION"}
    entry_time = trade.get("entry_candle_time")
    exit_time = trade.get("exit_candle_time")
    interval = candle_interval_ms
    if (
        not isinstance(entry_time, int) or isinstance(entry_time, bool)
        or not isinstance(exit_time, int) or isinstance(exit_time, bool)
        or entry_time <= 0 or exit_time < entry_time
        or not isinstance(interval, int) or isinstance(interval, bool) or interval <= 0
    ):
        return {**base, "funding_status": "TRADE_TIMESTAMPS_UNAVAILABLE"}
    size = trade.get("position_size")
    if not isinstance(size, dict) or not _finite(size.get("underlying_quantity")):
        return {**base, "funding_status": "POSITION_SIZE_UNAVAILABLE"}
    quantity = float(size["underlying_quantity"])
    if quantity <= 0:
        return {**base, "funding_status": "POSITION_SIZE_UNAVAILABLE"}

    try:
        target_times = trade.get("target_hit_candle_times", [None, None, None])
        if not isinstance(target_times, (list, tuple)) or len(target_times) != 3:
            raise ValueError
        for value in target_times:
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool) or value <= 0
            ):
                raise ValueError
        records = list(funding_records or [])
        mark_map = {}
        for candle in mark_price_candles or []:
            timestamp = candle.get("time")
            price = candle.get("open")
            if (
                isinstance(timestamp, int) and not isinstance(timestamp, bool)
                and timestamp > 0 and _finite(price) and float(price) > 0
            ):
                mark_map[timestamp] = float(price)
    except (TypeError, ValueError, AttributeError):
        return {**base, "funding_status": "INVALID_FUNDING_OR_MARK_DATA"}

    payments = []
    total = 0.0
    for record in records:
        try:
            settle_time = record["settle_time"]
            rate = float(record["settle_rate"])
            record_id = str(record["id"])
            funding_type = record.get("funding_type", 0)
            if (
                isinstance(settle_time, bool) or not isinstance(settle_time, int)
                or settle_time <= 0 or not math.isfinite(rate)
                or isinstance(funding_type, bool) or funding_type not in (0, 1)
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            return {**base, "funding_status": "INVALID_FUNDING_RECORD"}

        # Position is open at entry candle open and closes sometime inside
        # the exit candle. Events outside this interval do not apply.
        if settle_time < entry_time or settle_time > exit_time + interval - 1:
            continue
        # Toobit labels type=1 as a special-dividend funding record. The public
        # API reference does not define its position-side cash-flow convention,
        # so do not treat it as ordinary funding or guess its sign.
        if funding_type == 1:
            return {**base, "funding_status": "SPECIAL_DIVIDEND_SETTLEMENT_UNSUPPORTED"}
        if settle_time == entry_time:
            return {**base, "funding_status": "AMBIGUOUS_ENTRY_SETTLEMENT"}
        if exit_time <= settle_time < exit_time + interval:
            return {**base, "funding_status": "AMBIGUOUS_EXIT_CANDLE_SETTLEMENT"}

        exposure_fraction = 1.0
        for target_time in target_times:
            if target_time is None:
                continue
            if target_time <= settle_time < target_time + interval:
                return {**base, "funding_status": "AMBIGUOUS_PARTIAL_EXIT_SETTLEMENT"}
            if target_time + interval <= settle_time:
                exposure_fraction -= 1.0 / 3.0
        exposure_fraction = max(0.0, exposure_fraction)
        if exposure_fraction <= 0:
            continue

        mark = mark_map.get(settle_time)
        if mark is None:
            return {**base, "funding_status": "SETTLEMENT_MARK_PRICE_MISSING"}

        notional = quantity * exposure_fraction * mark
        cash_flow = (
            -notional * rate
            if trade["direction"] == "LONG"
            else notional * rate
        )
        total += cash_flow
        payments.append({
            "record_id": record_id,
            "settle_time": settle_time,
            "settle_rate": rate,
            "mark_price": mark,
            "underlying_quantity": quantity * exposure_fraction,
            "funding_pnl": round(cash_flow, 10),
            "funding_type": funding_type,
        })

    final_net = float(costs["net_pnl_before_funding"]) + total
    return {
        "funding_included": True,
        "funding_pnl": round(total, 10),
        "funding_payments": payments,
        "funding_status": "FUNDING_APPLIED",
        "funding_source": "TOOBIT_HISTORICAL_SETTLEMENTS_AND_1M_MARK_OPEN_PROXY",
        "net_pnl": round(final_net, 8),
    }
