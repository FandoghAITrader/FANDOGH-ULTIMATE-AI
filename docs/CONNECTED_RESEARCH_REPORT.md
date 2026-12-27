# Connected offline research report

`research_runner.py` joins the decrypted, encrypted-branch PAPER audit and performance state with the verified Toobit 15m archive. The scheduled/manual workflow is read-only and publishes a downloadable JSON artifact; it does not write state, call Telegram, access exchange accounts, place orders, or change production signal policy.

## Method and limitations

- The archive loader rejects malformed OHLCV, duplicate timestamps, and any gap in the 15m series. It does not silently bridge missing candles.
- Outcome horizons are 24, 48, and 96 archived 15m candles (6h, 12h, and 24h). For 15m/1h/4h signals, the evaluation begins only after the signal candle has closed. The signal timestamp is treated as candle-open time.
- When a PAPER performance record matches an opportunity, its actual entry-to-stop distance is used. Otherwise, a stored ATR is used as an explicitly labelled ATR proxy. ATR-normalized excursion is not a realized trade R multiple.
- Older opportunity records without ATR and without a matching paper trade remain NOT_EVALUABLE. No risk distance is fabricated.
- Closed-trade gross exit R is descriptive only. Net performance is intentionally not calculated because the persisted trade records do not yet provide complete realized fee, slippage, funding, and position-size accounting for every trade.
- This is not a full walk-forward backtest and cannot authorize promotion. The report always keeps automatic promotion disabled.
- The report currently uses the 15m archive as the common observation grid. It does not claim a 90-day history until the verified archive actually contains it.

Run locally after restoring state: `python research_runner.py`.
