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
