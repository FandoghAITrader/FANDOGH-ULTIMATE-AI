# PAPER Cost Model Configuration

FANDOGH reports gross PAPER results separately from net estimates. Net results are calculated only when a trade has both:
- a complete market-specific cost model; and
- valid position sizing metadata, including underlying quantity and estimated stop-loss risk.

Missing values are intentionally **not guessed**. Existing records are not rewritten when configuration changes.

## Configure GitHub Actions repository variables

Open **Settings → Secrets and variables → Actions → Variables** in this repository and add the following four repository variables:

| Variable | Meaning |
|---|---|
| `PAPER_BTC_FEE_RATE` | BTC fee rate per fill, as a decimal fraction |
| `PAPER_BTC_SLIPPAGE_BPS` | BTC assumed slippage per fill, in basis points |
| `PAPER_XAU_FEE_RATE` | XAU fee rate per fill, as a decimal fraction |
| `PAPER_XAU_SLIPPAGE_BPS` | XAU assumed slippage per fill, in basis points |

Both variables for a market are required. If either is absent, that market's new trades will have no cost model and will remain gross-only in the net-cost report.

### Units

- Fee rate is a decimal fraction: for example, `0.001` means 0.10% of notional **per fill**.
- Slippage is in basis points: for example, `10` means 0.10% assumed adverse price movement **per fill**.
- These examples explain units only; they are **not recommended or verified Toobit rates**. Use the actual fee tier and a defensible slippage assumption for the account and instrument being simulated.
- Do not enter a percentage such as `0.1` to mean 0.1%; enter `0.001`.

The model applies the fee rate to entry and exit notionals, and applies the slippage assumption adversely to entry and exit fills. The XAU quantity is normalized to underlying units before notional and PnL calculations.

## After configuration

1. Confirm all four repository variables are present and use the units above.
2. Run **FANDOGH ULTIMATE AI** normally. New PAPER records will snapshot the applicable cost model at registration.
3. Run **FANDOGH PAPER EDGE REVIEW** after enough newly configured trades have closed.
4. Check the report's **Net-cost coverage** section. Coverage should increase only for closed records with both valid sizing and a complete explicit cost model.

Changing variables does not backfill old trades. The six historical closed trades currently in the report have no complete cost model, and five also lack position-size metadata. Their net PnL must remain unavailable; do not estimate or retrofit it.

## Safety

This configuration affects PAPER accounting only. It does not submit orders, change risk limits, alter signal thresholds, or establish that a strategy is profitable. Gross and net PAPER estimates are not proof of live execution costs or profitability.

## Live PAPER perpetual funding reconciliation

For newly registered Toobit perpetual PAPER trades, the performance engine records the first eligible entry candle, the exit candle, the evaluation interval, and the candle time of each TP partial exit. After a trade closes, the live PAPER runner retrieves settled funding records and one-minute mark-price candles from Toobit and applies only settlements that fall within the recorded exposure window.

- Funding is calculated from the underlying quantity, settlement mark-price candle open, and the settled funding rate.
- The one-minute candle open is a minute-level proxy, not a tick-exact settlement execution price.
- A settlement inside an entry, partial-exit, or exit candle is treated as ambiguous; funding and final net PnL remain unavailable.
- Toobit history marks special-dividend funding records as `fundingType=1`. Because the public API reference does not specify their long/short cash-flow convention, any such settlement inside a trade is withheld rather than assigned a guessed sign.
- If historical funding pagination or the required settlement mark candle is incomplete, the system withholds funding and retries later. It does not infer a zero payment.
- Legacy trades without reliable candle timing and manual closes without a candle exit time are excluded from funding measurement.
- Futures net PnL is reported only when explicit fee/slippage assumptions and complete funding reconciliation are both present. Gross PnL and measured funding cash flow remain separate.

This process uses public read-only market-data endpoints. It does not access account positions, submit orders, change leverage, or modify risk limits.

## Futures-only lifecycle migration guard

When current BTC/XAU market data is verified as a Toobit USDT perpetual, an existing open PAPER position is evaluated only if its saved instrument type, data source, contract symbol (or legacy verified perpetual source), and contract multiplier match the current contract. A Spot position, missing instrument metadata, or changed contract multiplier is moved to `REVIEW_REQUIRED` before any candle evaluation. The original risk reservation is retained; no position is auto-closed or released during this migration.


## Live entry execution-cost telemetry

New PAPER signal records also capture an entry-only execution snapshot when a fresh Toobit perpetual best-bid/ask quote and validated contract sizing are available:

- LONG entries are compared with the current best ask; SHORT entries with the current best bid.
- The observed one-sided spread premium is measured against the quote midpoint and multiplied by validated underlying quantity.
- An entry fee estimate is added only when an explicit market-specific `PAPER_*_FEE_RATE` is configured. This is a one-fill estimate, not a confirmed maker/taker classification.
- The planned entry-to-quote adverse difference is stored separately from the midpoint spread premium.
- This is an entry-time observation only. It is not a forecast of exit spread, total round-trip cost, or final net PnL.

### Depth-based market impact is deliberately withheld

The public Toobit USDT-M depth response documents each level's price and quantity but does not state the quantity unit. The exchange specification separately defines order quantity in contracts and the contract multiplier used to convert contracts to underlying quantity. Until Toobit explicitly documents the depth-level quantity unit or it is otherwise verified from an authoritative contract-specific source, the bot does not walk the book, convert depth quantities, or estimate market impact. Telegram and PAPER records state this limitation explicitly.

This telemetry is read-only and descriptive. It does not modify signal direction, entry, stop loss, targets, position size, risk reservation, or trade lifecycle. It does not replace the explicit two-sided fee/slippage assumptions and full funding reconciliation required for net PAPER PnL.


## PAPER exit quote observations

When the lifecycle evaluator confirms a TP or stop touch on a newly closed candle, it records a separate Toobit top-of-book observation if the quote is fresh and close enough to that candle's close:

- LONG exits are observed against the best bid; SHORT exits against the best ask.
- The snapshot includes quote timestamp, quote age, delay from candle close, observed spread, the theoretical candle exit level, and the directional adverse difference.
- Partial TP observations use one-third of the validated underlying position quantity; a stop observation uses only the remaining quantity after previously recorded target hits.
- An exit fee estimate is calculated only from the fee rate snapshotted with that PAPER trade.
- Duplicate candle replays cannot append duplicate observations because the existing lifecycle candle guard remains in force.

**These are post-candle market observations, not executed fills.** The quote may be observed seconds after the candle close and cannot prove that the theoretical stop/target was filled at that price. The values are kept out of realized PnL and the net-cost evaluator. The weekly edge review reports quote-observation coverage, timing, spread, and configured fee estimates separately, including isolated coverage breakdowns by market (BTC/XAU) and timeframe so missing or stale quotes in one instrument cannot be hidden by another. Missing, stale, future, or non-contemporaneous quotes are explicitly marked unavailable.

No change is made to the signal, candle-based TP/SL logic, risk reservation, close decision, or real order execution (which remains disabled).


## Weekly round-trip spread coverage

The weekly PAPER edge review separately reports complete round-trip spread-observation coverage. A signal is counted as complete only when its persisted entry quote is valid and every recorded exit leg (partial targets and/or final stop) has a valid exit quote and spread estimate. It sums the entry spread estimate and all exit-leg spread estimates only for those complete signals. Configured fee estimates are summed separately and only when an explicit entry fee and every exit-leg fee estimate are present.

This diagnostic is not a fill reconstruction, realized cost, or net PnL. It does not infer missing legs, funding, depth impact, or actual execution prices. Incomplete signals remain excluded from complete round-trip totals and are counted in coverage gaps. No historical records are retrofitted.
