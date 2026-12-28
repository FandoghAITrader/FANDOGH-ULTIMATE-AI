# Toobit USDT perpetual order-book snapshot archive

Stores exchange-timestamped, read-only depth snapshots for the exact contracts:

- BTC/USD → `BTC-SWAP-USDT`
- XAU/USD → `XAU-SWAP-USDT`

The collector requests `GET /quote/v1/depth` with 20 levels every five
minutes. Daily UTC CSV partitions store top bid/ask, midpoint, spread basis
points, and raw bid/ask levels.

Limitations and safety:
- This is sampled observation data, not a continuous order-book tape or a fill.
- Public depth quantity units are not established for this project. Raw values
  are retained with `UNVERIFIED_BY_PUBLIC_SPEC`; no depth-impact estimate may
  use them until units are independently verified.
- Historical quote use must enforce a strict age/decision-time tolerance and
  fail closed when no contemporaneous snapshot exists.
- Spot symbols are rejected. No credentials or order endpoints are used.
