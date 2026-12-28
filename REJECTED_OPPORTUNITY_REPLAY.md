# Rejected Opportunity Forward Replay

This is a PAPER-only counterfactual research tool for setups rejected by FANDOGH's
market-stress, macro, or crisis guards. It requires an explicitly recorded setup
(entry, stop, targets, decision timestamp) and subsequent completed OHLC candles
from the same Toobit USDT perpetual contract.

## Safety and interpretation
- Only BTC/USD and XAU/USD with `TOOBIT_PERPETUAL` provenance and a perpetual
  instrument type are accepted. Spot data is rejected.
- Every replay candle must be strictly later than the decision timestamp.
- If stop and the next target are both touched in one candle, the result is
  `AMBIGUOUS`; it is excluded from measured terminal outcomes.
- The replay uses recorded levels; it does not submit orders, model fills, fees,
  slippage, funding, partial exits, or prove that a rejected signal would have
  been executable.
- `UNRESOLVED` means the available forward window did not reach a stop or all
  targets. It is not counted as a win or loss.
- Results are descriptive diagnostics only. They must not automatically relax
  crisis thresholds or change risk settings.

## Integration contract
Persist each rejected setup with `opportunity_id`, `market`, `direction`,
`data_source`, `instrument_type`, `decision_time`, `entry`, `stop_loss`,
and ordered `take_profits`. Append only completed future candles from the
matching Toobit perpetual symbol. Run `replay_rejected_opportunity` after the
configured observation window, then aggregate with `summarize_replays`.
