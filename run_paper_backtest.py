"""Run an offline PAPER walk-forward backtest against Toobit historical klines."""
import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from market_data import (
    INTERVALS,
    fetch_historical_toobit,
    fetch_historical_funding_rates,
    fetch_historical_mark_prices,
    fetch_market_rules,
)
from production_signal_provider import ProductionSignalProvider
from walk_forward_backtest import WalkForwardBacktester
from paper_metrics import PaperMetrics
from funding_engine import apply_historical_funding


logger = logging.getLogger("FANDOGH_BACKTEST")

# Auxiliary timeframe indicators need history before the first OOS 1h candle.
# 200 bars stabilizes EMA50 and satisfies the MTF analyzer's minimum history.
AUXILIARY_CONTEXT_CANDLES = 200


def auxiliary_history_start(start_ms, timeframe):
    if timeframe not in INTERVALS or timeframe == "1h":
        raise ValueError("Unsupported auxiliary timeframe")
    if isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms <= 0:
        raise ValueError("start_ms must be a positive integer")
    return max(
        1,
        start_ms - INTERVALS[timeframe] * AUXILIARY_CONTEXT_CANDLES,
    )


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
    parser.add_argument("--warmup", type=int, default=250)
    parser.add_argument("--test-window", type=int, default=250)
    parser.add_argument("--step", type=int, default=250)
    parser.add_argument("--balance", type=float, default=1000.0)
    parser.add_argument("--risk-percent", type=float, default=1.0)
    parser.add_argument("--output-dir", default="backtest_results")
    return parser.parse_args()


def run_market(market, args, start_ms, end_ms):
    logger.info("Starting PAPER backtest for %s", market)
    main = fetch_historical_toobit(
        market, "1h", start_ms, end_ms, limit=1000
    )
    auxiliary = {}
    for timeframe in ("1d", "4h"):
        auxiliary[timeframe] = fetch_historical_toobit(
            market, timeframe,
            auxiliary_history_start(start_ms, timeframe),
            end_ms, limit=1000
        )

    # Quantity/tick rules are a current public exchange snapshot, not a
    # claim that historical exchange rules were identical.
    rules = fetch_market_rules(market)
    tick_size = float(rules["tick_size"])
    cost_model = PaperMetrics.configured_cost_model(market)
    provider = ProductionSignalProvider(
        market=market,
        timeframe_candles=auxiliary,
        tick_size=tick_size,
        trading_rules=rules,
        data_source="TOOBIT_HISTORICAL_KLINES",
    )

    try:
        result = WalkForwardBacktester().run(
            candles=main,
            signal_provider=provider,
            market=market,
            timeframe="1h",
            warmup=args.warmup,
            test_window=args.test_window,
            step=args.step,
            account_balance=args.balance,
            risk_percent=args.risk_percent,
            tick_size=tick_size,
            data_source="TOOBIT_HISTORICAL_KLINES",
            trading_rules=rules,
            cost_model=cost_model,
        )
    finally:
        provider.close()

    if rules.get("instrument_type") == "USDT_PERPETUAL":
        # Historical settlement rates and 1-minute mark candles are fetched
        # independently. Funding is never inferred from the current rate.
        funding_error = None
        try:
            funding_history = fetch_historical_funding_rates(
                market, start_ms, end_ms, limit=1000
            )
            mark_history = fetch_historical_mark_prices(
                market, start_ms, end_ms, interval="1m", limit=2000
            )
        except Exception as error:
            # Keep gross and pre-funding results if the supplemental history
            # service is unavailable; final perpetual net PnL stays withheld.
            funding_error = f"{type(error).__name__}: {error}"
            funding_history = {
                "records": [],
                "pagination_complete": False,
                "source": "TOOBIT_HISTORICAL_FUNDING_RATE_UNAVAILABLE",
            }
            mark_history = {
                "candles": [],
                "source": "TOOBIT_HISTORICAL_MARK_PRICE_UNAVAILABLE",
            }
        # Diagnostic-only coarse-resolution probe. It does NOT replace the
        # 1m settlement proxy or enter final PnL; it checks whether Toobit
        # provides broader historical mark coverage at 1h resolution.
        mark_probe_1h = {
            "candles": [],
            "pages_requested": 0,
            "source": "TOOBIT_HISTORICAL_MARK_PRICE_UNAVAILABLE",
        }
        mark_probe_error = None
        try:
            mark_probe_1h = fetch_historical_mark_prices(
                market, start_ms, end_ms, interval="1h", limit=2000
            )
        except Exception as probe_error:
            mark_probe_error = f"{type(probe_error).__name__}: {probe_error}"

        probe_times = {
            candle.get("time")
            for candle in mark_probe_1h.get("candles", [])
            if isinstance(candle, dict) and isinstance(candle.get("time"), int)
        }
        probe_expected = max(
            0, ((end_ms - start_ms) // INTERVALS["1h"]) + 1
        )
        settlement_times = [
            record.get("settle_time")
            for record in funding_history.get("records", [])
            if isinstance(record, dict)
            and isinstance(record.get("settle_time"), int)
        ]
        probe_settlement_matches = sum(
            1 for settlement in settlement_times
            if settlement in probe_times
        )
        mark_price_1h_probe_report = {
            "source": mark_probe_1h.get("source"),
            "interval": "1h",
            "candles": len(probe_times),
            "pages_requested": mark_probe_1h.get("pages_requested", 0),
            "expected_candles": probe_expected,
            "coverage_percent": (
                round(len(probe_times) / probe_expected * 100.0, 4)
                if probe_expected else None
            ),
            "first_time": min(probe_times) if probe_times else None,
            "last_time": max(probe_times) if probe_times else None,
            "funding_settlement_records": len(settlement_times),
            "exact_settlement_timestamp_matches": probe_settlement_matches,
            "error": mark_probe_error,
            "policy": "DIAGNOSTIC_ONLY_NOT_USED_FOR_FUNDING_PNL",
        }

        for trade in result["trades"]:
            if trade.get("status") != "CLOSED":
                continue
            funding = apply_historical_funding(
                trade=trade,
                funding_records=funding_history["records"],
                mark_price_candles=mark_history["candles"],
                history_complete=funding_history["pagination_complete"],
                candle_interval_ms=INTERVALS["1h"],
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

        # Funding changes net PnL, so refresh both aggregate and fold summaries.
        result["summary"] = WalkForwardBacktester._summarize(result["trades"])
        result["summary_by_strategy"] = (
            WalkForwardBacktester._summarize_by_strategy(result["trades"])
        )
        for fold in result["folds"]:
            fold_trades = [
                trade for trade in result["trades"]
                if trade.get("fold") == fold["fold"]
            ]
            fold["trades"] = WalkForwardBacktester._summarize(fold_trades)
        result["net_pnl"] = result["summary"]["net_pnl"]
        result["net_pnl_before_funding"] = result["summary"]["net_pnl_before_funding"]
        mark_interval_ms = 60_000
        expected_mark_candles = max(
            0,
            (end_ms // mark_interval_ms) - ((start_ms + mark_interval_ms - 1) // mark_interval_ms) + 1,
        )
        mark_times = [
            candle.get("time")
            for candle in mark_history["candles"]
            if isinstance(candle, dict) and isinstance(candle.get("time"), int)
        ]
        funding_status_counts = {}
        for trade in result["trades"]:
            if trade.get("status") != "CLOSED":
                continue
            status = (trade.get("funding") or {}).get("funding_status", "UNKNOWN")
            funding_status_counts[status] = funding_status_counts.get(status, 0) + 1

        result["funding_data"] = {
            "funding_source": funding_history["source"],
            "funding_records": len(funding_history["records"]),
            "funding_history_complete": funding_history["pagination_complete"],
            "funding_history_start_covered": funding_history.get("reached_start", False),
            "funding_history_end_covered": funding_history.get("end_coverage_complete", False),
            "newest_settlement_time": funding_history.get("newest_settlement_time"),
            "latest_settlement_period_ms": funding_history.get("latest_period_ms"),
            "mark_price_source": mark_history["source"],
            "mark_price_interval": "1m",
            "mark_price_method": "CANDLE_OPEN_MINUTE_LEVEL_PROXY_NOT_TICK_EXACT",
            "mark_price_candles": len(mark_history["candles"]),
            "mark_price_pages_requested": mark_history.get("pages_requested", 0),
            "mark_price_expected_candles": expected_mark_candles,
            "mark_price_coverage_percent": (
                round(len(mark_history["candles"]) / expected_mark_candles * 100.0, 4)
                if expected_mark_candles else None
            ),
            "mark_price_first_time": min(mark_times) if mark_times else None,
            "mark_price_last_time": max(mark_times) if mark_times else None,
            "funding_trade_status_counts": funding_status_counts,
            "mark_price_1h_probe": mark_price_1h_probe_report,
            "error": funding_error,
            "policy": "SETTLEMENT_MINUTE_MARK_OPEN_PROXY_FAIL_CLOSED_ON_AMBIGUITY",
        }

    result["auxiliary_history_context"] = {
        "requested_warmup_candles_per_timeframe": AUXILIARY_CONTEXT_CANDLES,
        "timeframes": {
            timeframe: {
                "candles_downloaded": len(frame),
                "requested_start_time": auxiliary_history_start(start_ms, timeframe),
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
        "excluded_timeframes": ["15m", "5m"],
        "coverage_note": "Lower timeframes are excluded from this 90-day comparison because the configured historical provider does not supply complete requested coverage; MTF evaluation uses 1d, 4h, and the 1h primary series.",
    }
    result["strategy_attribution_scope"] = (
        "MODEL_LEVEL_ONLY; COMPONENT_STRATEGIES_ARE_NOT_ISOLATED_COUNTERFACTUALS"
    )

    result["exchange_rules"] = {
        "source": "TOOBIT_CURRENT_EXCHANGE_INFO_SNAPSHOT",
        "symbol": rules.get("symbol"),
        "instrument_type": rules.get("instrument_type"),
        "tick_size": tick_size,
    }
    result["historical_rules_limitation"] = (
        "Current exchange rules are used for historical simulation; "
        "historical rule snapshots are not available in this report."
    )
    result["fees_and_slippage_limitation"] = (
        "Explicit configured fee and slippage assumptions are applied when "
        "available. Perpetual net PnL is reported only when historical "
        "settlement records and settlement-minute mark-price proxy coverage is complete "
        "and funding exposure is unambiguous."
    )
    result["cost_model"] = cost_model
    return result


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    args = parse_args()
    if not 30 <= args.days <= 365:
        raise SystemExit("--days must be between 30 and 365")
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
            reports[market] = run_market(
                market, args, start_ms, end_ms
            )
            summary = reports[market]["summary"]
            logger.info(
                "%s complete: trades=%s expectancy_R=%s win_rate=%s "
                "profit_factor=%s ambiguous=%s unresolved=%s",
                market,
                summary["closed_trades"],
                summary["expectancy_gross_r"],
                summary["win_rate_percent"],
                summary["profit_factor"],
                summary["ambiguous_trades"],
                summary["unresolved_trades"],
            )
        except Exception as error:
            logger.exception("%s backtest failed", market)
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

    print(json.dumps({
        "output": output_path,
        "markets": {
            market: report.get("summary", report)
            for market, report in reports.items()
        },
    }, ensure_ascii=False, indent=2))

    if not any("summary" in report for report in reports.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
