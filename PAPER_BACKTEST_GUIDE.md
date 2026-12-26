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
- The auxiliary 1d/4h feeds include 200 completed candles of pre-test context. The 15m/5m feeds are excluded from this 90-day comparison because the configured historical provider does not currently supply complete coverage for that window; MTF results therefore use 1d, 4h, and the 1h primary series.
- Strategy attribution is at the production signal-model label. The current production pipeline combines five component strategies into one multi-factor decision; this report does **not** claim isolated counterfactual performance for each component strategy.
- BTC and XAU are evaluated using Toobit USDT-M perpetual contract data, so both LONG and SHORT candidates can be evaluated. Funding and contract sizing limitations are still recorded explicitly.
- The current exchange tick/quantity rules are recorded as a current snapshot; they are not represented as historical rule snapshots.

## Higher-timeframe entry confirmation

- When historical 15m candles are unavailable, the pipeline may confirm a continuation entry using the completed 4h context instead of rejecting every candidate solely because 15m data is absent.
- A 4h pullback is still rejected unless the required lower-timeframe 15m/5m trigger is available; the fallback does not weaken pullback confirmation.
- Signal timestamps use the 4h candle timestamp only when no 15m entry timestamp exists.
- These rules are covered by the entry-confirmation test suite and are included in this branch's walk-forward evaluation.

## Explicit fee and slippage assumptions

The comparison uses Toobit's published VIP0 USDT-perpetual **taker fee of 0.08% per side** (decimal `0.0008`) for both BTC and XAU. The fee is applied to entry and exit notional. This is a conservative immediate-execution assumption; actual fees depend on the account's VIP tier and whether each fill is maker or taker. Confirm the account's current rate before using the results.

Each workflow run executes three sequential sensitivity scenarios for adverse slippage: **2, 5, and 10 basis points per fill**. These are hypothetical stress-test assumptions, not measured historical slippage. Each scenario produces a separately named artifact so the results can be compared without mixing assumptions.

For every scenario, the report records the configured fee and slippage assumptions. Perpetual final net PnL remains withheld if historical funding or settlement-minute mark-price coverage is incomplete or ambiguous; in that case, the report may show net PnL before funding separately.

For both BTC and XAU perpetuals, historical funding payments are modeled from settled historical funding records retrieved from Toobit and 1-minute historical mark-price candles. Each settlement is applied only when its timestamp matches a 1-minute mark candle; that candle's open is used as a minute-level proxy, not a tick-level settlement quote. Position exposure at the settlement must also be unambiguous. Positive funding rates are a payment by longs and a receipt by shorts; negative rates reverse the cash flow. Partial TP exits reduce the remaining funding exposure after the target candle has fully elapsed.

The report **withholds final net PnL for perpetual trades** if funding history pagination is incomplete, the settlement-minute mark candle is missing, or a settlement falls inside an entry, partial-exit, or exit candle whose intrabar ordering cannot be established from the 1-hour simulation. In those cases, gross PnL and PnL after fees/slippage but before funding remain separately available.

## Interpreting results

The report includes trade count, win rate, gross expectancy in R, profit factor, maximum drawdown in R, ambiguous trades, unresolved trades, rejected entries, fold-level results, and—when explicit cost inputs exist—fee and slippage estimates.

**Important:** A green software test does not establish trading profitability. Evaluate BTC and XAU separately and require sufficient out-of-sample trades before drawing conclusions. Current exchange rules are used for historical position sizing; historical rule snapshots are not available in this report. Historical funding is included only when funding-history pagination and settlement-minute mark-price proxy coverage checks pass.
