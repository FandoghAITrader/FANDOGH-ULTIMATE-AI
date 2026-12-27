# FANDOGH ULTIMATE AI — PAPER Walk-Forward Backtest

This workflow evaluates the existing production analysis pipeline separately for the supported signal horizons: **4h and 1h**. Each horizon has its own sequential out-of-sample folds and trade statistics. You can run one horizon on a shorter verified-data window or select `ALL` for the full 90-day request. This is an offline PAPER simulation only; it does not submit orders or use trading API credentials.

## Run from GitHub Actions

1. Open **Actions** in this repository.
2. Select **FANDOGH PAPER WALK-FORWARD BACKTEST**.
3. Select a market: `ALL`, `BTC/USD`, or `XAU/USD`.
4. Select the signal horizon: `1h`, `4h`, or `ALL`.
5. Choose the lookback window: at least 16 days for `1h`, 60 days for `4h`, or 90 days for `ALL`.
6. Press **Run workflow**.
7. When the run finishes, download the artifact named `fandogh-paper-backtest-<run-id>`.

Default settings are 90 days of history, 250 warm-up candles, 250-candle test folds, a $1,000 simulated balance, and 1% risk budget per trade. Results are reported only for the selected horizons.

## Method and safeguards

- The production FANDOGH analysis stack evaluates each signal using only completed candles available at that historical point.
- The 4h evaluation enters at the next 4h candle open; the 1h evaluation enters at the next 1h candle open.
- The provider explicitly passes the selected signal timeframe into the production analyzer; a 1h backtest cannot silently run the default 15m analysis logic.
- Every auxiliary feed is truncated to candles fully closed at or before the selected signal candle's close.
- An entry is rejected if the next open differs from the production reference entry by more than 1 ATR.
- Stop/target touches in the same candle are marked ambiguous and excluded from measured results.
- Stop gaps are filled at the worse candle open when that is worse than the stop level.
- Positions still open at the end of a test fold are unresolved, not counted as wins.
- Test folds do not overlap; the strategy is not optimized on the test data.
- Auxiliary 1d/4h/1h feeds include 200 completed candles of pre-test context. Lower-timeframe feeds are requested only after the main timeframe's 250-candle warmup, with 60 completed auxiliary candles retained for indicator context before the first eligible signal. The 1h path requires 15m entry and 5m trigger data; the 4h path requires 1h entry and 15m trigger data and does not request 5m. Lower feeds are assembled from Toobit's public API plus the committed same-venue archive, with API rows taking precedence on duplicate timestamps. Every expected completed candle in the required range must be present; any gap causes `ARCHIVE_COVERAGE_INCOMPLETE`. The verified archive currently holds about six days of 5m and 28 days of 15m history. Consequently, short-window 1h and 4h production replays are possible with their respective lookbacks, but a full 90-day replay of both horizons remains unavailable until the archive accumulates the complete lower-timeframe range. The report records requested context and coverage per feed.
- Strategy attribution is at the production signal-model label. The current production pipeline combines five component strategies into one multi-factor decision; this report does **not** claim isolated counterfactual performance for each component strategy.
- Spot instruments cannot be shorted in reality. BTC SHORT candidates from the configured spot feed are evaluated only as explicitly synthetic PAPER positions. This is not a claim that spot supports borrowing/short execution and it is never sent as an order. Synthetic-short sizing uses the risk budget, not spot order rules.
- Final net PnL for synthetic BTC shorts is withheld because borrow/financing costs are not modeled; the report marks `SYNTHETIC_SHORT_BORROW_COST_EXCLUDED`.
- Historical candle pagination continues after short pages and fails closed if the requested start/end coverage or candle continuity is incomplete. Partial history must never be reported as a complete 90-day test.
- The current exchange tick/quantity rules are recorded as a current snapshot; they are not represented as historical rule snapshots.

## Explicit fee and slippage assumptions

The workflow uses the same optional GitHub Actions repository variables as the live PAPER runner. Configure them once under **Settings → Secrets and variables → Actions → Variables → New repository variable**:

- `PAPER_BTC_FEE_RATE`: decimal fee rate applied to both entry and exit notionals (for example, enter the rate supplied by your venue; do not copy an illustrative value).
- `PAPER_BTC_SLIPPAGE_BPS`: explicit assumed slippage in basis points per fill.
- `PAPER_XAU_FEE_RATE`: decimal fee rate applied to both entry and exit notionals.
- `PAPER_XAU_SLIPPAGE_BPS`: explicit assumed slippage in basis points per fill.

A market's fee model is used only when both of its values are present and valid. If either is missing, costs for that market remain unavailable; the runner does not substitute a guessed rate. The report records the cost-model source.

For BTC spot, the report can calculate net PnL under the configured fee and slippage assumptions. For XAU perpetual, historical funding payments are modeled from settled historical funding records retrieved from Toobit and 1-minute historical mark-price candles. Each settlement is applied only when its timestamp matches a 1-minute mark candle; that candle's open is used as a minute-level proxy, not a tick-level settlement quote. Position exposure at the settlement must also be unambiguous. Positive funding rates are a payment by longs and a receipt for shorts; negative rates reverse the cash flow. Partial TP exits reduce the remaining funding exposure after the target candle has fully elapsed.

The report **withholds final net PnL for perpetual trades** if funding history pagination is incomplete, the settlement-minute mark candle is missing, or a settlement falls inside an entry, partial-exit, or exit candle whose intrabar ordering cannot be established from the signal-timeframe simulation. In those cases, gross PnL and PnL after fees/slippage but before funding remain separately available.

## Interpreting results

The report includes trade count, win rate, gross expectancy in R, profit factor, maximum drawdown in R, ambiguous trades, unresolved trades, rejected entries, fold-level results, and—when explicit cost inputs exist—fee and slippage estimates.

**Important:** A green software test does not establish trading profitability. Evaluate BTC and XAU separately and require sufficient out-of-sample trades before drawing conclusions. Current exchange rules are used for historical position sizing; historical rule snapshots are not available in this report. Historical funding is included only when funding-history pagination and settlement-minute mark-price proxy coverage checks pass.
