"""Run 1h and 4h offline PAPER walk-forward backtests on Toobit candles."""
import argparse
import json
import logging
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from market_data import (
    INTERVALS,
    fetch_historical_toobit,
    fetch_historical_funding_rates,
    fetch_historical_mark_prices,
    load_archived_mark_price_history,
    fetch_market_rules,
)
from production_signal_provider import ProductionSignalProvider
from walk_forward_backtest import WalkForwardBacktester
from paper_metrics import PaperMetrics
from funding_engine import apply_historical_funding
from historical_orderbook_telemetry import (
    observe_historical_entry_quote,
    summarize_historical_entry_quotes,
)


logger = logging.getLogger("FANDOGH_BACKTEST")

SIGNAL_TIMEFRAMES = ("4h", "1h")
ALL_TIMEFRAMES = ("1d", "4h", "1h", "15m", "5m")
AUXILIARY_CONTEXT_CANDLES = 200
LOW_TIMEFRAME_CONTEXT_CANDLES = 60


def auxiliary_history_start(
    start_ms, timeframe, main_timeframe="1h", warmup_candles=250
):
    """Choose auxiliary history start without demanding unavailable warmup data.

    Higher timeframes retain 200 pre-test context candles. Lower timeframes are
    needed only after the main signal warmup; include 60 completed auxiliary
    candles before the first eligible signal so MTF/trigger indicators are valid.
    """
    if timeframe not in INTERVALS or timeframe == main_timeframe:
        raise ValueError("Unsupported auxiliary timeframe")
    if isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms <= 0:
        raise ValueError("start_ms must be a positive integer")
    if main_timeframe not in SIGNAL_TIMEFRAMES:
        raise ValueError("main_timeframe must be 1h or 4h")
    if (
        isinstance(warmup_candles, bool)
        or not isinstance(warmup_candles, int)
        or warmup_candles < 250
    ):
        raise ValueError("warmup_candles must be an integer >= 250")

    if timeframe in ("15m", "5m"):
        first_eligible_close = (
            start_ms + (warmup_candles + 1) * INTERVALS[main_timeframe]
        )
        return max(
            1,
            first_eligible_close
            - INTERVALS[timeframe] * LOW_TIMEFRAME_CONTEXT_CANDLES,
        )

    return max(
        1,
        start_ms - INTERVALS[timeframe] * AUXILIARY_CONTEXT_CANDLES,
    )


ARCHIVE_MARKET_KEYS = {
    "BTC/USD": "BTC_USDT_PERPETUAL",
    "XAU/USD": "XAU_USDT_PERPETUAL",
}
LOW_TIMEFRAME_ARCHIVE_ROOT = Path("data/market_history")
OHLCV_COLUMNS = ["time", "open", "high", "low", "close", "volume"]


def load_archived_low_timeframe_candles(
    market, interval, start_ms, end_ms, archive_root=None
):
    """Load Toobit candles committed by the read-only hourly archive."""
    if market not in ARCHIVE_MARKET_KEYS:
        raise ValueError(f"Unsupported market for local archive: {market}")
    if interval not in ("5m", "15m"):
        raise ValueError("Local archive supports only 5m and 15m candles")
    if end_ms < start_ms:
        raise ValueError("Archive query end must not precede start")

    root = Path(archive_root) if archive_root is not None else LOW_TIMEFRAME_ARCHIVE_ROOT
    folder = root / ARCHIVE_MARKET_KEYS[market] / interval
    if not folder.exists():
        return pd.DataFrame(columns=OHLCV_COLUMNS)

    first_day = datetime.fromtimestamp(start_ms / 1000, timezone.utc).date()
    last_day = datetime.fromtimestamp(end_ms / 1000, timezone.utc).date()
    frames = []
    for path in sorted(folder.glob("*.csv")):
        try:
            file_day = datetime.strptime(path.stem, "%Y-%m-%d").date()
        except ValueError as error:
            raise ValueError(f"Invalid archive partition name: {path.name}") from error
        if first_day <= file_day <= last_day:
            frame = pd.read_csv(path)
            missing = [column for column in OHLCV_COLUMNS if column not in frame]
            if missing:
                raise ValueError(
                    f"Archive file {path} is missing columns: {', '.join(missing)}"
                )
            frames.append(frame[OHLCV_COLUMNS])

    if not frames:
        return pd.DataFrame(columns=OHLCV_COLUMNS)

    combined = pd.concat(frames, ignore_index=True)
    for column in OHLCV_COLUMNS:
        combined[column] = pd.to_numeric(combined[column], errors="coerce")
    if combined[OHLCV_COLUMNS].isna().any().any():
        raise ValueError(f"{market} {interval}: malformed local archive values")
    combined["time"] = combined["time"].astype("int64")
    combined = combined[
        (combined["time"] >= start_ms) & (combined["time"] <= end_ms)
    ]
    return (
        combined.sort_values("time", kind="stable")
        .drop_duplicates("time", keep="last")
        .reset_index(drop=True)
    )


def merge_low_timeframe_history(
    market, interval, start_ms, end_ms, api_candles, archived_candles
):
    """Merge same-venue API/archive rows and fail closed on any coverage gap."""
    if interval not in ("5m", "15m"):
        raise ValueError("Coverage merge supports only 5m and 15m candles")
    interval_ms = INTERVALS[interval]
    expected_start = ((start_ms + interval_ms - 1) // interval_ms) * interval_ms
    expected_end = (end_ms // interval_ms) * interval_ms - interval_ms
    if expected_end < expected_start:
        raise ValueError(f"{market} {interval}: requested range has no completed candles")

    frames = []
    for frame in (archived_candles, api_candles):
        if frame is None or len(frame) == 0:
            continue
        missing = [column for column in OHLCV_COLUMNS if column not in frame]
        if missing:
            raise ValueError(
                f"{market} {interval}: candle source missing columns: {', '.join(missing)}"
            )
        selected = frame[OHLCV_COLUMNS].copy()
        for column in OHLCV_COLUMNS:
            selected[column] = pd.to_numeric(selected[column], errors="coerce")
        if selected[OHLCV_COLUMNS].isna().any().any():
            raise ValueError(f"{market} {interval}: malformed candle source values")
        selected["time"] = selected["time"].astype("int64")
        selected = selected[
            (selected["time"] >= expected_start)
            & (selected["time"] <= expected_end)
        ]
        frames.append(selected)

    if frames:
        combined = pd.concat(frames, ignore_index=True)
        combined = (
            combined.sort_values("time", kind="stable")
            .drop_duplicates("time", keep="last")
            .reset_index(drop=True)
        )
    else:
        combined = pd.DataFrame(columns=OHLCV_COLUMNS)

    actual_times = set(combined["time"].astype("int64").tolist())
    expected_count = ((expected_end - expected_start) // interval_ms) + 1
    missing_times = [
        timestamp for timestamp in range(
            expected_start, expected_end + interval_ms, interval_ms
        )
        if timestamp not in actual_times
    ]
    if missing_times:
        first_missing = datetime.fromtimestamp(
            missing_times[0] / 1000, timezone.utc
        ).isoformat()
        raise ValueError(
            f"{market} {interval}: ARCHIVE_COVERAGE_INCOMPLETE; "
            f"missing {len(missing_times)} of {expected_count} completed candles; "
            f"first_missing_utc={first_missing}. "
            "A complete same-venue 5m/15m history is required; no synthetic "
            "or cross-exchange candles are permitted."
        )
    return combined.reset_index(drop=True)


def parse_args():
    parser = argparse.ArgumentParser(
        description="FANDOGH ULTIMATE AI - PAPER walk-forward backtest"
    )
    parser.add_argument(
        "--market",
        choices=("BTC/USD", "XAU/USD", "ALL"),
        default="ALL",
    )
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument(
        "--timeframe",
        choices=("ALL", "1h", "4h"),
        default="ALL",
        help="ALL requires the full long-history window; 1h and 4h can be validated separately.",
    )
    parser.add_argument("--warmup", type=int, default=250)
    parser.add_argument("--test-window", type=int, default=250)
    parser.add_argument("--step", type=int, default=250)
    parser.add_argument("--balance", type=float, default=1000.0)
    parser.add_argument("--risk-percent", type=float, default=1.0)
    parser.add_argument("--output-dir", default="backtest_results")
    return parser.parse_args()


def _load_funding_history(market, rules, start_ms, end_ms):
    if rules.get("instrument_type") != "USDT_PERPETUAL":
        return None, None, None
    try:
        funding = fetch_historical_funding_rates(
            market, start_ms, end_ms, limit=1000
        )
        interval_histories = {}
        interval_errors = {}
        for mark_interval in ("1m", "15m"):
            try:
                interval_histories[mark_interval] = fetch_historical_mark_prices(
                    market, start_ms, end_ms,
                    interval=mark_interval, limit=2000,
                )
            except Exception as mark_error:
                interval_errors[mark_interval] = (
                    f"{type(mark_error).__name__}: {mark_error}"
                )

        archive_history = load_archived_mark_price_history(
            market, start_ms, end_ms, interval="15m"
        )
        archive_1m_history = load_archived_mark_price_history(
            market, start_ms, end_ms, interval="1m"
        )
        if not interval_histories and not archive_history["candles"] and not archive_1m_history["candles"]:
            raise RuntimeError(
                "No Toobit mark-price history is available from API or archive: "
                + "; ".join(
                    f"{key}={value}" for key, value in interval_errors.items()
                )
            )

        # Merge archived 15m, API 15m, then API 1m. Every candidate is keyed
        # by its exact candle-open timestamp. API 1m has highest priority;
        # 15m is usable only when its timestamp exactly equals settlement.
        source_priority = {
            "archive_15m": 3,
            "15m": 2,
            "archive_1m": 1,
            "1m": 0,
        }
        marks_by_time = {}
        conflicting_times = set()
        interval_probes = {}
        histories = [
            ("archive_15m", archive_history),
            ("15m", interval_histories.get("15m")),
            ("archive_1m", archive_1m_history),
            ("1m", interval_histories.get("1m")),
        ]
        for source_interval, history in histories:
            candles = history["candles"] if history else []
            if source_interval.startswith("archive_"):
                interval_probes[source_interval] = {
                    "candles": len(candles),
                    "empty_pages": None,
                    "coverage_start_time": archive_history.get("coverage_start_time"),
                    "coverage_end_time": archive_history.get("coverage_end_time"),
                    "gap_count": archive_history.get("gap_count", 0),
                    "error": None,
                }
            else:
                interval_probes[source_interval] = {
                    "candles": len(candles),
                    "empty_pages": (
                        history.get("empty_page_count", 0) if history else None
                    ),
                    "coverage_start_time": (
                        candles[0]["time"] if candles else None
                    ),
                    "coverage_end_time": (
                        candles[-1]["time"] if candles else None
                    ),
                    "error": interval_errors.get(source_interval),
                }

            for candle in candles:
                timestamp = candle["time"]
                if timestamp in conflicting_times:
                    continue
                candidate = {
                    **candle,
                    "interval": "1m" if source_interval.endswith("_1m") else "15m"
                    if source_interval == "archive_15m" else source_interval,
                    "source": source_interval,
                }
                existing = marks_by_time.get(timestamp)
                if existing is not None and not math.isclose(
                    float(existing["open"]), float(candidate["open"]),
                    rel_tol=1e-12, abs_tol=1e-12,
                ):
                    # Conflicting providers for the same mark candle are not
                    # silently resolved. Withhold this timestamp from funding.
                    del marks_by_time[timestamp]
                    conflicting_times.add(timestamp)
                    continue
                if (
                    existing is None
                    or source_priority[source_interval]
                    < source_priority[existing["source"]]
                ):
                    marks_by_time[timestamp] = candidate

        merged_candles = [
            marks_by_time[timestamp] for timestamp in sorted(marks_by_time)
        ]
        if not merged_candles:
            raise RuntimeError("No conflict-free Toobit mark-price candles available")

        api_empty_ranges = {
            key: history.get("empty_page_ranges", [])
            for key, history in interval_histories.items()
        }
        marks = {
            "candles": merged_candles,
            "source": "TOOBIT_PERPETUAL_MARK_PRICE_API_AND_ARCHIVE",
            "empty_page_count": sum(
                history.get("empty_page_count", 0)
                for history in interval_histories.values()
            ),
            "empty_page_ranges": api_empty_ranges,
            "coverage_start_time": merged_candles[0]["time"],
            "coverage_end_time": merged_candles[-1]["time"],
            "interval_probes": interval_probes,
            "interval_counts": {
                key: value["candles"]
                for key, value in interval_probes.items()
            },
            "interval_errors": interval_errors,
            "archive_coverage_start_time": archive_history.get(
                "coverage_start_time"
            ),
            "archive_coverage_end_time": archive_history.get(
                "coverage_end_time"
            ),
            "archive_gap_count": archive_history.get("gap_count", 0),
            "archive_conflict_count": len(conflicting_times),
        }
        logger.info(
            "%s mark-price coverage: API_1m=%s API_15m=%s "
            "ARCHIVE_1m=%s ARCHIVE_15m=%s merged=%s conflicts=%s errors=%s",
            market,
            interval_probes["1m"]["candles"],
            interval_probes["15m"]["candles"],
            interval_probes["archive_1m"]["candles"],
            interval_probes["archive_15m"]["candles"],
            len(merged_candles),
            len(conflicting_times),
            interval_errors,
        )
        return funding, marks, None
    except Exception as error:
        logger.exception("%s historical funding data unavailable", market)
        funding = {
            "records": [],
            "pagination_complete": False,
            "reached_start": False,
            "end_coverage_complete": False,
            "source": None,
        }
        marks = {
            "candles": [],
            "source": None,
            "empty_page_count": 0,
            "empty_page_ranges": {},
            "coverage_start_time": None,
            "coverage_end_time": None,
            "interval_probes": {},
            "interval_counts": {},
            "interval_errors": {},
            "archive_coverage_start_time": None,
            "archive_coverage_end_time": None,
            "archive_1m_coverage_start_time": None,
            "archive_1m_coverage_end_time": None,
            "archive_gap_count": 0,
            "archive_conflict_count": 0,
        }
        return funding, marks, f"{type(error).__name__}: {error}"

def _cost_configuration(market, cost_model, environ=None):
    source = os.environ if environ is None else environ
    suffix = {"BTC/USD": "BTC", "XAU/USD": "XAU"}.get(market)
    if suffix is None:
        raise ValueError(f"Unsupported market for cost configuration: {market}")
    required = [
        f"PAPER_{suffix}_FEE_RATE",
        f"PAPER_{suffix}_SLIPPAGE_BPS",
    ]
    missing = [key for key in required if source.get(key) in (None, "")]
    return {
        "status": "CONFIGURED" if cost_model is not None and not missing else "MISSING_EXPLICIT_ASSUMPTIONS",
        "configured": cost_model is not None and not missing,
        "required_variables": required,
        "missing_variables": missing,
        "source": cost_model.get("source") if isinstance(cost_model, dict) else None,
        "net_pnl_policy": "DO_NOT_REPORT_NET_PNL_WHEN_FEES_OR_SLIPPAGE_ARE_MISSING",
    }



EXPECTED_TOOBIT_PERPETUAL_SYMBOLS = {
    "BTC/USD": "BTC-SWAP-USDT",
    "XAU/USD": "XAU-SWAP-USDT",
}


def validate_toobit_perpetual_rules(market, rules):
    """Fail closed unless exchange metadata identifies the exact Toobit USDT perpetual."""
    expected_symbol = EXPECTED_TOOBIT_PERPETUAL_SYMBOLS.get(market)
    if expected_symbol is None:
        raise ValueError(f"Unsupported market for Toobit perpetual backtest: {market}")
    if not isinstance(rules, dict):
        raise ValueError("Toobit perpetual contract rules are unavailable")
    if (
        rules.get("market") != market
        or rules.get("symbol") != expected_symbol
        or rules.get("instrument_type") != "USDT_PERPETUAL"
        or rules.get("quantity_unit") != "CONTRACTS"
        or rules.get("lot_size_unit") != "BASE_ASSET"
    ):
        raise ValueError(
            f"{market}: exchange rules do not match the required Toobit USDT perpetual "
            f"contract {expected_symbol}"
        )

    positive_fields = (
        "tick_size", "contract_multiplier", "min_qty", "max_qty",
        "step_size", "underlying_step_size", "min_trade_precision",
    )
    parsed = {}
    for field in positive_fields:
        value = rules.get(field)
        if isinstance(value, bool):
            raise ValueError(f"{market}: invalid futures rule {field}")
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"{market}: invalid futures rule {field}") from error
        if not math.isfinite(number) or number <= 0:
            raise ValueError(f"{market}: invalid futures rule {field}")
        parsed[field] = number
    if parsed["min_qty"] > parsed["max_qty"]:
        raise ValueError(f"{market}: futures minimum quantity exceeds maximum")
    return {
        **rules,
        "validated_instrument": "TOOBIT_USDT_PERPETUAL",
        "validated_contract_symbol": expected_symbol,
        "contract_multiplier": parsed["contract_multiplier"],
    }


def run_market(market, args, start_ms, end_ms):
    logger.info("Starting PAPER backtests for %s", market)
    rules = validate_toobit_perpetual_rules(
        market, fetch_market_rules(market)
    )
    tick_size = float(rules["tick_size"])
    cost_model = PaperMetrics.configured_cost_model(market)
    cost_configuration = _cost_configuration(market, cost_model)
    if not cost_configuration["configured"]:
        logger.warning(
            "%s net PnL will be withheld; missing explicit assumptions: %s",
            market, ", ".join(cost_configuration["missing_variables"]),
        )
    funding_history, mark_history, funding_error = _load_funding_history(
        market, rules, start_ms, end_ms
    )

    reports = {}
    for signal_timeframe in selected_signal_timeframes(args):
        try:
            main = fetch_historical_toobit(
                market, signal_timeframe, start_ms, end_ms, limit=1000
            )
            auxiliary = {}
            for timeframe in ALL_TIMEFRAMES:
                if timeframe == signal_timeframe:
                    continue
                if timeframe == "5m" and signal_timeframe == "4h":
                    auxiliary[timeframe] = pd.DataFrame(columns=OHLCV_COLUMNS)
                    continue
                history_start = auxiliary_history_start(
                    start_ms, timeframe, signal_timeframe, args.warmup
                )
                if timeframe in ("15m", "5m"):
                    api_candles = pd.DataFrame(columns=OHLCV_COLUMNS)
                    try:
                        api_candles = fetch_historical_toobit(
                            market, timeframe, history_start, end_ms, limit=1000
                        )
                    except Exception as error:
                        logger.warning(
                            "%s %s API history unavailable; checking committed "
                            "Toobit archive: %s: %s",
                            market, timeframe, type(error).__name__, error,
                        )
                    archived_candles = load_archived_low_timeframe_candles(
                        market, timeframe, history_start, end_ms
                    )
                    auxiliary[timeframe] = merge_low_timeframe_history(
                        market, timeframe, history_start, end_ms,
                        api_candles, archived_candles,
                    )
                    logger.info(
                        "%s %s lower-timeframe coverage complete: api=%s "
                        "archive=%s merged=%s",
                        market, timeframe, len(api_candles),
                        len(archived_candles), len(auxiliary[timeframe]),
                    )
                else:
                    auxiliary[timeframe] = fetch_historical_toobit(
                        market, timeframe, history_start, end_ms, limit=1000
                    )

            provider = ProductionSignalProvider(
                market=market,
                timeframe_candles=auxiliary,
                tick_size=tick_size,
                trading_rules=rules,
                data_source="TOOBIT_HISTORICAL_KLINES",
                signal_timeframe=signal_timeframe,
            )
            try:
                result = WalkForwardBacktester().run(
                    candles=main,
                    signal_provider=provider,
                    market=market,
                    timeframe=signal_timeframe,
                    warmup=args.warmup,
                    test_window=args.test_window,
                    step=args.step,
                    account_balance=args.balance,
                    risk_percent=args.risk_percent,
                    tick_size=tick_size,
                    data_source="TOOBIT_HISTORICAL_KLINES",
                    trading_rules=rules,
                    cost_model=cost_model,
                    orderbook_archive_root=Path("data/order_book_history"),
                )
            finally:
                provider.close()

            # Attach only a contemporaneous archived quote at or before the
            # simulated entry-candle timestamp. These are observations, never
            # fills; they do not alter entry prices, PnL, or signal approval.
            for trade in result["trades"]:
                trade["entry_quote_observation"] = observe_historical_entry_quote(
                    trade=trade,
                    market=market,
                    trading_rules=rules,
                    cost_model=cost_model,
                    archive_root="data/order_book_history",
                    max_age_seconds=120.0,
                )
            result["orderbook_entry_telemetry"] = (
                summarize_historical_entry_quotes(result["trades"])
            )

            if rules.get("instrument_type") == "USDT_PERPETUAL":
                for trade in result["trades"]:
                    if trade.get("status") != "CLOSED":
                        continue
                    funding = apply_historical_funding(
                        trade=trade,
                        funding_records=funding_history["records"],
                        mark_price_candles=mark_history["candles"],
                        history_complete=funding_history["pagination_complete"],
                        candle_interval_ms=INTERVALS[signal_timeframe],
                    )
                    trade["funding"] = funding
                    if isinstance(trade.get("costs"), dict):
                        trade["costs"]["funding_included"] = funding["funding_included"]
                        trade["costs"]["funding_pnl"] = funding["funding_pnl"]
                        trade["costs"]["funding_status"] = funding["funding_status"]
                        if funding["funding_included"]:
                            trade["costs"]["net_pnl"] = funding["net_pnl"]
                            trade["costs"]["net_pnl_status"] = "FUNDING_APPLIED"
                        else:
                            trade["costs"]["net_pnl"] = None
                            trade["costs"]["net_pnl_status"] = funding["funding_status"]

                result["summary"] = WalkForwardBacktester._summarize(
                    result["trades"]
                )
                result["summary_by_strategy"] = (
                    WalkForwardBacktester._summarize_by_strategy(
                        result["trades"]
                    )
                )
                for fold in result["folds"]:
                    fold_trades = [
                        trade for trade in result["trades"]
                        if trade.get("fold") == fold["fold"]
                    ]
                    fold["trades"] = WalkForwardBacktester._summarize(
                        fold_trades
                    )
                result["net_pnl"] = result["summary"]["net_pnl"]
                result["net_pnl_before_funding"] = (
                    result["summary"]["net_pnl_before_funding"]
                )
                result["funding_data"] = {
                    "funding_source": funding_history["source"],
                    "funding_records": len(funding_history["records"]),
                    "funding_history_complete": funding_history["pagination_complete"],
                    "funding_history_start_covered": funding_history.get("reached_start", False),
                    "funding_history_end_covered": funding_history.get("end_coverage_complete", False),
                    "newest_settlement_time": funding_history.get("newest_settlement_time"),
                    "latest_settlement_period_ms": funding_history.get("latest_period_ms"),
                    "mark_price_source": mark_history["source"],
                    "mark_price_interval": "1m_PREFERRED_15m_API_OR_ARCHIVE_EXACT_BOUNDARY_FALLBACK",
                    "mark_price_method": (
                        "PREFER_1M_OPEN_FALLBACK_15M_OPEN_ONLY_AT_EXACT_"
                        "SETTLEMENT_TIMESTAMP_NOT_TICK_EXACT"
                    ),
                    "mark_price_candles": len(mark_history["candles"]),
                    "mark_price_interval_counts": mark_history.get("interval_counts", {}),
                    "mark_price_empty_pages": mark_history.get("empty_page_count", 0),
                    "mark_price_empty_page_ranges": mark_history.get("empty_page_ranges", {}),
                    "mark_price_coverage_start_time": mark_history.get("coverage_start_time"),
                    "mark_price_coverage_end_time": mark_history.get("coverage_end_time"),
                    "mark_price_interval_probes": mark_history.get("interval_probes", {}),
                    "mark_price_interval_errors": mark_history.get("interval_errors", {}),
                    "mark_price_archive_coverage_start_time": mark_history.get("archive_coverage_start_time"),
                    "mark_price_archive_coverage_end_time": mark_history.get("archive_coverage_end_time"),
                    "mark_price_archive_gap_count": mark_history.get("archive_gap_count", 0),
                    "mark_price_archive_conflict_count": mark_history.get("archive_conflict_count", 0),
                    "error": funding_error,
                    "policy": "SETTLEMENT_MINUTE_MARK_OPEN_PROXY_FAIL_CLOSED_ON_AMBIGUITY",
                }

            result["auxiliary_history_context"] = {
                "signal_timeframe": signal_timeframe,
                "requested_pre_test_context_candles_by_timeframe": {
                    timeframe: (
                        LOW_TIMEFRAME_CONTEXT_CANDLES
                        if timeframe in ("15m", "5m") and not (
                            timeframe == "5m" and signal_timeframe == "4h"
                        )
                        else 0 if timeframe == "5m"
                        else AUXILIARY_CONTEXT_CANDLES
                    )
                    for timeframe in auxiliary
                },
                "timeframes": {
                    timeframe: {
                        "candles_downloaded": len(frame),
                        "requested_start_time": (
                            None if timeframe == "5m" and signal_timeframe == "4h"
                            else auxiliary_history_start(
                                start_ms, timeframe, signal_timeframe, args.warmup
                            )
                        ),
                        "first_candle_time": (
                            int(frame["time"].iloc[0])
                            if hasattr(frame, "iloc") and len(frame)
                            else int(frame[0]["time"]) if len(frame) else None
                        ),
                        "last_candle_time": (
                            int(frame["time"].iloc[-1])
                            if hasattr(frame, "iloc") and len(frame)
                            else int(frame[-1]["time"]) if len(frame) else None
                        ),
                    }
                    for timeframe, frame in auxiliary.items()
                },
                "purpose": "PRE_TEST_CONTEXT_FOR_COMPLETED_MULTI_TIMEFRAME_INDICATORS",
            }
            result["strategy_attribution_scope"] = (
                "MODEL_LEVEL_ONLY; COMPONENT_STRATEGIES_ARE_NOT_ISOLATED_COUNTERFACTUALS"
            )
            result["exchange_rules"] = {
                "source": "TOOBIT_CURRENT_EXCHANGE_INFO_SNAPSHOT",
                "symbol": rules.get("symbol"),
                "instrument_type": rules.get("instrument_type"),
                "quantity_unit": rules.get("quantity_unit"),
                "contract_multiplier": rules.get("contract_multiplier"),
                "tick_size": tick_size,
                "validation": rules.get("validated_instrument"),
            }
            result["historical_rules_limitation"] = (
                "Current exchange rules are used for historical simulation; "
                "historical rule snapshots are not available in this report."
            )
            result["fees_and_slippage_limitation"] = (
                "Explicit configured fee and slippage assumptions are applied when "
                "available. Perpetual net PnL is reported only when historical "
                "settlement records and settlement-minute mark-price proxy coverage "
                "is complete and funding exposure is unambiguous."
            )
            result["cost_model"] = cost_model
            result["cost_configuration"] = cost_configuration
            reports[signal_timeframe] = result
            summary = result["summary"]
            logger.info(
                "%s %s complete: trades=%s expectancy_R=%s win_rate=%s "
                "profit_factor=%s ambiguous=%s unresolved=%s",
                market,
                signal_timeframe,
                summary["closed_trades"],
                summary["expectancy_gross_r"],
                summary["win_rate_percent"],
                summary["profit_factor"],
                summary["ambiguous_trades"],
                summary["unresolved_trades"],
            )
        except Exception as error:
            logger.exception(
                "%s %s PAPER backtest failed", market, signal_timeframe
            )
            reports[signal_timeframe] = {
                "mode": "PAPER_BACKTEST_ONLY",
                "status": "ERROR",
                "market": market,
                "timeframe": signal_timeframe,
                "error": f"{type(error).__name__}: {error}",
            }

    return {
        "mode": "PAPER_BACKTEST_ONLY",
        "market": market,
        "signal_timeframes": list(selected_signal_timeframes(args)),
        "timeframes": reports,
    }


def selected_signal_timeframes(args):
    """Resolve the requested production signal horizons."""
    selected = getattr(args, "timeframe", "ALL")
    if selected == "ALL":
        return SIGNAL_TIMEFRAMES
    if selected in SIGNAL_TIMEFRAMES:
        return (selected,)
    raise ValueError(f"Unsupported signal timeframe selection: {selected}")


def all_requested_backtests_succeeded(reports, requested_markets, required_timeframes=SIGNAL_TIMEFRAMES):
    """Return true only when every requested market/timeframe has a valid summary."""
    if not isinstance(reports, dict) or not requested_markets or not required_timeframes:
        return False
    for market in requested_markets:
        market_report = reports.get(market)
        if not isinstance(market_report, dict) or market_report.get("status") == "ERROR":
            return False
        timeframes = market_report.get("timeframes")
        if not isinstance(timeframes, dict):
            return False
        for timeframe in required_timeframes:
            result = timeframes.get(timeframe)
            if (
                not isinstance(result, dict)
                or result.get("mode") != "PAPER_BACKTEST_ONLY"
                or not isinstance(result.get("summary"), dict)
                or result.get("test_window_complete") is not True
                or result.get("test_window_status") != "COMPLETE"
            ):
                return False
    return True

def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    args = parse_args()
    minimum_days = {"1h": 16, "4h": 60, "ALL": 90}[args.timeframe]
    if not minimum_days <= args.days <= 365:
        raise SystemExit(
            f"--days must be between {minimum_days} and 365 "
            f"for timeframe={args.timeframe}"
        )
    if args.warmup < 250:
        raise SystemExit("--warmup must be at least 250 for the production indicators")
    if args.step < args.test_window:
        raise SystemExit("--step must be >= --test-window")
    if not 0 < args.risk_percent <= 1:
        raise SystemExit("--risk-percent must be between 0 and 1")

    end = datetime.now(timezone.utc)
    start = end - timedelta(days=args.days)
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    markets = (
        ("BTC/USD", "XAU/USD")
        if args.market == "ALL"
        else (args.market,)
    )

    os.makedirs(args.output_dir, exist_ok=True)
    reports = {}
    for market in markets:
        try:
            reports[market] = run_market(market, args, start_ms, end_ms)
        except Exception as error:
            logger.exception("%s market backtest failed", market)
            reports[market] = {
                "mode": "PAPER_BACKTEST_ONLY",
                "status": "ERROR",
                "market": market,
                "error": f"{type(error).__name__}: {error}",
            }

    stamp = end.strftime("%Y%m%dT%H%M%SZ")
    output_path = os.path.join(
        args.output_dir,
        f"fandogh_walk_forward_{stamp}.json",
    )
    with open(output_path, "w", encoding="utf-8") as output:
        json.dump(reports, output, ensure_ascii=False, indent=2)

    summary_output = {}
    for market, market_report in reports.items():
        timeframes = market_report.get("timeframes", {})
        summary_output[market] = {}
        for timeframe, report in timeframes.items():
            summary_output[market][timeframe] = report.get(
                "summary", report
            )

    successful = all_requested_backtests_succeeded(
        reports, markets, selected_signal_timeframes(args)
    )
    print(json.dumps({
        "output": output_path,
        "overall_status": "SUCCESS" if successful else "FAILED_OR_PARTIAL",
        "markets": summary_output,
    }, ensure_ascii=False, indent=2))

    if not successful:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
