"""Run an offline PAPER walk-forward backtest against Toobit historical klines."""
import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from market_data import (
    fetch_historical_toobit,
    fetch_market_rules,
)
from production_signal_provider import ProductionSignalProvider
from walk_forward_backtest import WalkForwardBacktester
from paper_metrics import PaperMetrics


logger = logging.getLogger("FANDOGH_BACKTEST")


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
    for timeframe in ("1d", "4h", "15m", "5m"):
        auxiliary[timeframe] = fetch_historical_toobit(
            market, timeframe, start_ms, end_ms, limit=1000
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
        "available. Perpetual net PnL remains unavailable without historical "
        "funding data; net_pnl_before_funding is reported separately."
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
