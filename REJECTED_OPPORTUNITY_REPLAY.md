# Rejected Opportunity Forward Replay

This is an integrated PAPER-only counterfactual diagnostic for directional setups
blocked by market-stress, macro, crisis, decision, or risk gates. The production
cycle stores a replay plan only when the direction, closed signal candle, entry
confirmation context, exchange tick size, and risk-engine levels are available.

## Automatic collection
- `UltimateAI.record_opportunity` builds the hypothetical levels using
  the same entry-price guard and ATR-based `RiskEngine` used by the PAPER
  signal path. It does not create a position or reserve risk.
- A market-stress `HALT` still blocks the candidate. FANDOGH completes
  read-only directional analysis first so the blocked setup can be recorded;
  no signal registration or order execution occurs.
- Every scheduled cycle appends completed future candles for matching 1h/4h
  records. The workflow's encrypted `paper-state` branch persists the
  replay plans and bounded candle paths between runs.
- Collection is limited to 96 future candles per opportunity. A replay is
  finalized when SL/TP is reached, an ambiguous candle is encountered, or the
  observation window is full.

## Data integrity and safety
- Only BTC/USD and XAU/USD with `TOOBIT_PERPETUAL` provenance,
  the exact configured Toobit contract symbol, and `USDT_PERPETUAL`
  instrument type are eligible. Spot data is rejected.
- Only 1h and 4h signal horizons are collected. Candles must be valid OHLC rows
  and strictly later than the recorded signal candle timestamp.
- Duplicate timestamps are ignored. Invalid OHLC rows are discarded.
- If stop and the next target are both touched in one candle, the result is
  `AMBIGUOUS`; it is not counted as a win or loss.
- Results are descriptive OHLC observations, not executable fills, net PnL,
  funding-adjusted returns, or proof that a rejected signal would have filled.
- `UNRESOLVED` means no terminal level was touched in the available
  window. It is not counted as a win or loss.
- Replay results never automatically relax crisis thresholds or change risk.

## Reporting
The manually dispatched opportunity audit report includes aggregate replay
outcomes and per-opportunity replay status, without exposing entry/stop/target
prices. Detailed replay records remain inside the encrypted PAPER state.
