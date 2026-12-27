"""Run 1h and 4h offline PAPER walk-forward backtests on Toobit candles."""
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

SIGNAL_TIMEFRAMES = ("4h", "1h")
ALL_TIMEFRAMES = ("1d", "4h", "1h", "15m", "5m")
AUXILIARY_CONTEXT_CANDLES = 200


def auxiliary_history_start(start_ms, timeframe, main_timeframe="1h"):
    """Choose a safe history boundary for each auxiliary timeframe.

    Toobit does not reliably return 5m/15m candles when the query starts
    beyond its available lower-timeframe history. Those feeds need no
    additional pre-test padding: the 250-candle 1h/4h backtest warmup already
    provides ample completed 5m/15m context before the first scored candle.
    Higher timeframes retain their explicit 200-candle pre-test warmup.
    """
    if timeframe not in INTERVALS or timeframe == main_timeframe:
        raise ValueError("Unsupported auxiliary timeframe")
    if isinstance(start_ms, bool) or not isinstance(start_ms, int) or start_ms <= 0:
        raise ValueError("start_ms must be a positive integer")
    if main_timeframe not in SIGNAL_TIMEFRAMES:
        raise ValueError("main_timeframe must be 1h or 4h")
    context_candles = (
        0 if timeframe in ("15m", "5m") else AUXILIARY_CONTEXT_CANDLES
    )
    return max(
        1,
        start_ms - INTERVALS[timeframe] * context_candles,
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


def _load_funding_history(market, rules, start_ms, end_ms):
    if rules.get("instrument_type") != "USDT_PERPETUAL":
        return None, None, None
    try:
        funding = fetch_historical_funding_rates(
            market, start_ms, end_ms, limit=1000
        )
        marks = fetch_historical_mark_prices(
            market, start_ms, end_ms, interval="1m", limit=2000
        )
        return funding, marks, None
    except Exception as error:
        logger.exception("%s historical funding data unavailable", market)
        funding = {
            "records": [],
            "pagination_complete": False,
            "source": "TOOBIT_HISTORICAL_FUNDING_RATE_UNAVAILABLE",
        }
        marks = {
            "candles": [],
            "source": "TOOBIT_HISTORICAL_MARK_PRICE_UNAVAILABLE",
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


def run_market(market, args, start_ms, end_ms):
    logger.info("Starting PAPER backtests for %s", market)
    rules = fetch_market_rules(market)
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
    for signal_timeframe in SIGNAL_TIMEFRAMES:
        try:
            main = fetch_historical_toobit(
                market, signal_timeframe, start_ms, end_ms, limit=1000
            )
            auxiliary = {}
            for timeframe in ALL_TIMEFRAMES:
                if timeframe == signal_timeframe:
                    continue
                auxiliary[timeframe] = fetch_historical_toobit(
                    market,
                    timeframe,
                    auxiliary_history_start(
                        start_ms, timeframe, signal_timeframe
                    ),
                    end_ms,
                    limit=1000,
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
                )
            finally:
                provider.close()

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
                    "mark_price_interval": "1m",
                    "mark_price_method": "CANDLE_OPEN_MINUTE_LEVEL_PROXY_NOT_TICK_EXACT",
                    "mark_price_candles": len(mark_history["candles"]),
                    "error": funding_error,
                    "policy": "SETTLEMENT_MINUTE_MARK_OPEN_PROXY_FAIL_CLOSED_ON_AMBIGUITY",
                }

            result["auxiliary_history_context"] = {
                "signal_timeframe": signal_timeframe,
                "requested_pre_test_context_candles_by_timeframe": {
                    timeframe: (
                        0 if timeframe in ("15m", "5m")
                        else AUXILIARY_CONTEXT_CANDLES
                    )
                    for timeframe in auxiliary
                },
                "timeframes": {
                    timeframe: {
                        "candles_downloaded": len(frame),
                        "requested_start_time": auxiliary_history_start(
                            start_ms, timeframe, signal_timeframe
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
                "tick_size": tick_size,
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
        "signal_timeframes": list(SIGNAL_TIMEFRAMES),
        "timeframes": reports,
    }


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
    successful = False
    for market, market_report in reports.items():
        timeframes = market_report.get("timeframes", {})
        summary_output[market] = {}
        for timeframe, report in timeframes.items():
            summary_output[market][timeframe] = report.get(
                "summary", report
            )
            if "summary" in report:
                successful = True

    print(json.dumps({
        "output": output_path,
        "markets": summary_output,
    }, ensure_ascii=False, indent=2))

    if not successful:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
