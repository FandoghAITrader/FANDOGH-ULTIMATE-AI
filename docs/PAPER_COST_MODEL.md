# Paper trading cost model

The historical comparison uses explicit Toobit VIP0 USDT-perpetual taker fees and a three-case slippage sensitivity test.

- Fee rate: `0.0008` (0.08%) per side, applied to entry and exit notional for BTC and XAU.
- Slippage scenarios: 2, 5, and 10 basis points adverse per fill.
- Slippage values are hypothetical sensitivity assumptions, not empirically measured fills.
- The report records each scenario's assumptions and keeps the markets separate.

The 0.08% taker rate is based on Toobit's published VIP0 futures schedule effective November 24, 2026. A user's actual rate depends on VIP tier and execution classification. A limit order may still incur taker fees if it immediately matches; maker/taker status is determined by actual execution. Check the live fee page/account tier before relying on a fee assumption.

The backtest is PAPER ONLY. It does not submit orders or use trading API credentials. Fees and adverse slippage are applied to both entry and exit fills. For USDT perpetuals, final net PnL is withheld unless historical funding settlements and settlement-minute mark-price proxy coverage are complete and unambiguous. Net PnL before funding is reported separately when possible.

These estimates are not actual fills, and the historical data does not reproduce queue position, latency, market impact, or tick-level settlement execution.
