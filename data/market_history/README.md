# Toobit low-timeframe archive

The archive_toobit_history.py collector stores completed public Toobit candles
for BTC-SWAP-USDT and XAU-SWAP-USDT perpetual contracts in UTC-day CSV partitions:

- data/market_history/BTC_USDT_PERPETUAL/5m/
- data/market_history/BTC_USDT_PERPETUAL/15m/
- data/market_history/XAU_USDT_PERPETUAL/5m/
- data/market_history/XAU_USDT_PERPETUAL/15m/

Both feeds are USDT-settled Toobit perpetual instruments. No spot symbols or
spot candles are used by the live analysis or this archive.

The same scheduled workflow also runs the read-only
`scripts/archive_toobit_mark_prices.py` collector. It stores 15-minute mark
price OHLC separately from traded-contract OHLCV under
`data/mark_price_history/{BTC_USDT_PERPETUAL,XAU_USDT_PERPETUAL}/15m/`.
The mark-price archive bootstraps a conservative 15-day window and then
appends only completed 15-minute candles. It is the settlement-time fallback
for historical PAPER funding, not a Spot feed and not a substitute for
contract OHLCV.

The scheduled GitHub Actions workflow runs every 15 minutes and can also be
started manually. This cadence is intentionally more frequent than the 5m and
15m candle intervals to reduce the chance that a temporary Actions delay or
collector outage approaches Toobit's observed historical-data retention
window. GitHub scheduled runs are best-effort and may be delayed; this is not
a real-time process.

The collector incrementally requests candles after the latest archived
timestamp, deduplicates by candle open time, validates OHLCV, and commits only
new rows. Before any batch is persisted, it checks the complete expected
timestamp sequence, including the first and last requested candles; incomplete,
shifted, or internally discontinuous API responses fail closed with
`ARCHIVE_COVERAGE_INCOMPLETE` and are not written. It uses public market-data
endpoints only: no API keys, account access, or order permissions are involved.

The initial bootstrap intentionally stays within conservative observed
availability windows (6 days for 5m, 28 days for 15m). These are not claims
about guaranteed Toobit retention. If collection is interrupted beyond the
available API window, the collector reports an unrecoverable gap rather than
fabricating or silently filling candles.

## Target-specific backtest coverage

The integrity audit does not incorrectly demand 90 days of every lower-timeframe feed for every test. It calculates the auxiliary archive requirement from the production pipeline's 250-candle main-timeframe warmup and 60-candle lower-timeframe context:

- 1h / 16 days: approximately 5.75 days of 5m and 6.17 days of 15m candles.
- 4h / 60 days: approximately 18.79 days of 15m candles.
- 1h / 90 days: approximately 79.75 days of 5m and 80.17 days of 15m candles.
- 4h / 90 days: approximately 48.79 days of 15m candles.

The audit also checks freshness (maximum 12 intervals since the last completed candle), not just historical continuity. It reports auxiliary-archive readiness only; the production backtest separately verifies the main-timeframe Toobit API history, exchange contract metadata, costs, and funding coverage. A target is not declared fully validated until the production walk-forward itself completes.

Important: this archive starts collecting now; it cannot recreate candles
that Toobit no longer serves. A genuine 90-day backtest still requires verified
historical lower-timeframe coverage. Do not treat a shorter archive as a
90-day dataset, and do not mix another exchange's prices into Toobit results
without a separately labelled data-source methodology.


## Legacy Spot partitions

A legacy `BTC_USDT_SPOT` directory may remain in repository history or older
checkouts. It is not part of the verified Toobit Futures archive and must not be
consumed by current FANDOGH signal analysis, research, or backtests. The only
eligible archive partitions for BTC and XAU are the two `*_USDT_PERPETUAL`
directories listed above.
