# Toobit USDT perpetual order-book snapshot archive

Stores exchange-timestamped, read-only depth snapshots for the exact contracts:

- BTC/USD → `BTC-SWAP-USDT`
- XAU/USD → `XAU-SWAP-USDT`

The collector requests `GET /quote/v1/depth` with 20 levels in three rounds
per scheduled run, with 60 seconds between rounds. Each round samples both
contracts, targeting three exchange-timestamped observations per market per
five-minute schedule cycle. GitHub scheduling and network latency can still
cause gaps; the audit remains authoritative and does not assume this target
was achieved. Daily UTC CSV partitions store top bid/ask, midpoint, spread basis
points, and raw bid/ask levels.

Limitations and safety:
- This is sampled observation data, not a continuous order-book tape or a fill.
- Public depth quantity units are not established for this project. Raw values
  are retained with `UNVERIFIED_BY_PUBLIC_SPEC`; no depth-impact estimate may
  use them until units are independently verified.
- Historical quote use must enforce a strict age/decision-time tolerance and
  fail closed when no contemporaneous snapshot exists.
- Spot symbols are rejected. No credentials or order endpoints are used.
