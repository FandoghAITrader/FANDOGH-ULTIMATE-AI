"""Strict, no-lookahead loader for archived Toobit perpetual order-book quotes.

Only a validated snapshot at or before the historical decision timestamp may be
returned. There is no forward-fill, interpolation, or nearest-future fallback.
"""
import csv
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path


MARKETS = {
    "BTC/USD": ("BTC_USDT_PERPETUAL", "BTC-SWAP-USDT"),
    "XAU/USD": ("XAU_USDT_PERPETUAL", "XAU-SWAP-USDT"),
}
REQUIRED_FIELDS = {
    "timestamp_ms", "timestamp_utc", "market", "symbol",
    "best_bid", "best_ask", "mid_price", "spread_bps", "quantity_unit",
}
EXPECTED_QUANTITY_UNIT = "UNVERIFIED_BY_PUBLIC_SPEC"
SOURCE = "TOOBIT_PERPETUAL_ORDER_BOOK_ARCHIVE"


def _finite_positive(value, field):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Invalid {field}")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError(f"Invalid {field}") from error
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"Invalid {field}")
    return number


def _validate_row(row, market, symbol, partition_day):
    if not REQUIRED_FIELDS.issubset(row):
        raise ValueError("Order-book archive row is missing required fields")
    if row.get("market") != market or row.get("symbol") != symbol:
        raise ValueError("Order-book archive instrument mismatch")
    if row.get("quantity_unit") != EXPECTED_QUANTITY_UNIT:
        raise ValueError("Unexpected order-book quantity-unit provenance")
    try:
        timestamp_ms = int(row["timestamp_ms"])
        timestamp_utc = datetime.fromisoformat(
            row["timestamp_utc"].replace("Z", "+00:00")
        )
    except (TypeError, ValueError, OverflowError, AttributeError) as error:
        raise ValueError("Invalid order-book archive timestamp") from error
    if timestamp_ms <= 0 or timestamp_utc.tzinfo is None:
        raise ValueError("Invalid order-book archive timestamp")
    timestamp_utc = timestamp_utc.astimezone(timezone.utc)
    if timestamp_utc.strftime("%Y-%m-%d") != partition_day:
        raise ValueError("Order-book row does not match its UTC daily partition")
    if abs(timestamp_utc.timestamp() * 1000 - timestamp_ms) > 1:
        raise ValueError("Order-book timestamp fields disagree")

    bid = _finite_positive(row["best_bid"], "best bid")
    ask = _finite_positive(row["best_ask"], "best ask")
    mid = _finite_positive(row["mid_price"], "mid price")
    spread = _finite_positive(row["spread_bps"], "spread bps")
    if ask <= bid:
        raise ValueError("Crossed or locked order-book snapshot")
    expected_mid = (bid + ask) / 2.0
    expected_spread = (ask - bid) / expected_mid * 10_000.0
    if not math.isclose(mid, expected_mid, rel_tol=1e-8, abs_tol=1e-10):
        raise ValueError("Order-book midpoint is inconsistent")
    if not math.isclose(spread, expected_spread, rel_tol=1e-7, abs_tol=1e-9):
        raise ValueError("Order-book spread is inconsistent")
    return {
        "timestamp_ms": timestamp_ms,
        "best_bid": bid,
        "best_ask": ask,
        "mid_price": mid,
        "spread_bps": spread,
    }


def load_orderbook_snapshot(
    archive_root,
    market,
    decision_time_ms,
    max_age_seconds=120.0,
):
    """Return the latest prior quote within tolerance, or an explicit unavailable result."""
    if market not in MARKETS:
        raise ValueError(f"Unsupported market: {market}")
    if isinstance(decision_time_ms, bool):
        raise ValueError("Invalid decision timestamp")
    try:
        decision_ms = int(decision_time_ms)
        max_age = float(max_age_seconds)
    except (TypeError, ValueError, OverflowError) as error:
        raise ValueError("Invalid order-book lookup parameters") from error
    if decision_ms <= 0 or not math.isfinite(max_age) or max_age < 0:
        raise ValueError("Invalid order-book lookup parameters")

    market_key, symbol = MARKETS[market]
    decision_dt = datetime.fromtimestamp(decision_ms / 1000.0, tz=timezone.utc)
    root = Path(archive_root)
    candidates = []
    # Only current and previous UTC day can contain a snapshot within a short
    # age tolerance. A future timestamp is never considered.
    for offset in (0, 1):
        day = (decision_dt.date() - timedelta(days=offset)).isoformat()
        path = root / market_key / "5m" / f"{day}.csv"
        if not path.exists():
            continue
        with path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or not REQUIRED_FIELDS.issubset(reader.fieldnames):
                raise ValueError(f"Invalid order-book archive header: {path}")
            for row in reader:
                validated = _validate_row(row, market, symbol, day)
                timestamp = validated["timestamp_ms"]
                if timestamp <= decision_ms:
                    age = (decision_ms - timestamp) / 1000.0
                    if age <= max_age:
                        candidates.append((timestamp, age, validated))

    if not candidates:
        return {
            "status": "UNAVAILABLE",
            "reason": "NO_PRIOR_SNAPSHOT_WITHIN_TOLERANCE",
            "market": market,
            "contract_symbol": symbol,
            "decision_time_ms": decision_ms,
            "max_age_seconds": max_age,
            "book_time": None,
            "book_age_seconds": None,
        }

    timestamp, age, snapshot = max(candidates, key=lambda item: item[0])
    return {
        "status": "OK",
        "reason": None,
        "market": market,
        "data_source": "TOOBIT_PERPETUAL",
        "instrument_type": "USDT_PERPETUAL",
        "contract_symbol": symbol,
        "book_source": SOURCE,
        "best_bid": snapshot["best_bid"],
        "best_ask": snapshot["best_ask"],
        "book_mid_price": snapshot["mid_price"],
        "spread_bps": snapshot["spread_bps"],
        "book_time": timestamp,
        "book_age_seconds": age,
        "quantity_unit": EXPECTED_QUANTITY_UNIT,
        "quantity_unit_verified": False,
        "depth_impact_estimation_allowed": False,
        "decision_time_ms": decision_ms,
        "max_age_seconds": max_age,
    }
