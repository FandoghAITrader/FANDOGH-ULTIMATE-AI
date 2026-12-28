# Paper trading cost model

The paper engine reports gross performance for legacy records and for any trade
that does not have an explicit, valid cost configuration.

Net paper PnL is calculated only when both repository variables below are set:

For each market, configure its own pair of repository variables:

- BTC USDT perpetual: `PAPER_BTC_FEE_RATE` and `PAPER_BTC_SLIPPAGE_BPS`.
- XAU USDT perpetual: `PAPER_XAU_FEE_RATE` and `PAPER_XAU_SLIPPAGE_BPS`.

The fee variable is the fee fraction per side (use the exact decimal rate from
the exchange schedule for that account and product). The slippage variable is
adverse execution slippage in basis points (1 basis point = 0.01%).

The workflow passes these GitHub Actions repository variables to the paper
analysis process. Configure them under **Settings → Secrets and variables →
Actions → Variables**.

Both values for a market are required. If either is missing, the engine
deliberately leaves net PnL unavailable for that market and continues to report
gross PnL only. It never substitutes a guessed exchange fee or slippage rate.
BTC and XAU costs are configured independently because spot and perpetual
products may have different fee schedules and execution characteristics.

Validation limits:
- Fee rate must be at least 0 and less than 0.05 (5%).
- Slippage must be between 0 and 1000 basis points.

The cost calculation uses the saved underlying position quantity, entry price,
partial TP/stop/manual exit prices, the configured fee on entry and exit
notional, and adverse slippage on both sides. Net R is normalized by the
position's estimated stop-loss amount.

Perpetual net PnL requires the exact Toobit contract symbol, contract quantity unit, multiplier, underlying-quantity reconciliation, explicit fee and slippage settings, and measured funding settlement for the full position. If any element is missing or invalid, only gross PnL is reported.

These are PAPER estimates, not fills or a guarantee of actual execution costs.
Use rates that match the actual Toobit product/account fee schedule. The two perpetual contracts may have different fee schedules; configure their
rates independently.
