# Toobit perpetual mark-price archive

This directory contains completed 15-minute mark-price candles for the exact
USDT perpetual contracts used by FANDOGH ULTIMATE AI:

- `BTC_USDT_PERPETUAL/15m/` — `BTC-SWAP-USDT`
- `XAU_USDT_PERPETUAL/15m/` — `XAU-SWAP-USDT`

The collector is `scripts/archive_toobit_mark_prices.py`. It uses the public
`/quote/v1/markPrice/klines` endpoint with the required `from`/`to`
pagination fields. CSV rows contain mark-price OHLC only; no Spot or traded
contract candles are mixed into this dataset.

The initial bootstrap is 15 days, within the verified public endpoint window.
After bootstrap, the scheduled archive appends only closed 15-minute candles.
Every batch is checked for complete timestamp coverage before it is written.
If the archive falls behind the conservative API retention window, it reports
an unrecoverable gap rather than filling missing marks with estimates.

PAPER funding may use a 15-minute mark candle only when its timestamp exactly
matches the historical funding settlement timestamp. The 1-minute mark candle
remains preferred where available. No nearest-bar lookup or interpolation is
allowed. This archive is read-only and never places or manages orders.
