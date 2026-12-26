# FANDOGH ULTIMATE AI — PAPER Walk-Forward Backtest

This workflow evaluates the existing production analysis pipeline on historical Toobit candles. It is an offline PAPER simulation only. It does not submit orders or use trading API credentials.

## Run from GitHub Actions

1. Open **Actions** in this repository.
2. Select **FANDOGH PAPER WALK-FORWARD BACKTEST**.
3. Select a market: `ALL`, `BTC/USD`, or `XAU/USD`.
4. Choose a historical window from 30 to 365 days.
5. Press **Run workflow**.
6. When the run finishes, download the artifact named `fandogh-paper-backtest-<run-id>`.

Default settings are 90 days of history, 250 warm-up candles, 250-candle test folds, a $1,000 simulated balance, and 1% risk budget per trade.

## Method and safeguards

- The production FANDOGH analysis stack evaluates each signal using only completed candles available at that historical point.
- Entry is simulated at the next 1-hour candle open.
- An entry is rejected if the next open differs from the production reference entry by more than 1 ATR.
- Stop/target touches in the same candle are marked ambiguous and excluded from measured results.
- Stop gaps are filled at the worse candle open when that is worse than the stop level.
- Positions still open at the end of a test fold are unresolved, not counted as wins.
- Test folds do not overlap; the strategy is not optimized on the test data.
- The current exchange tick/quantity rules are recorded as a current snapshot; they are not represented as historical rule snapshots.

## Interpreting results

The report includes trade count, win rate, gross expectancy in R, profit factor, maximum drawdown in R, ambiguous trades, unresolved trades, rejected entries, and fold-level results.

**Important:** Results are gross, not net. Fees, slippage, funding, and contract-specific execution effects are not included unless a future version explicitly models and validates them. A green software test does not establish trading profitability. Evaluate BTC and XAU separately and require sufficient out-of-sample trades before drawing conclusions.
