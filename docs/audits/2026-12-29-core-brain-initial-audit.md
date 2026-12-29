# FANDOGH Core Brain Audit — Initial Findings

Date: 2026-12-29
Scope: read-only inspection of `strategy_engine.py`, `signal_engine.py`, `decision_engine.py`, `risk_engine.py`, `signal_validator.py`, `indicators.py`, and the Toobit market-data path on `main`.

## Safety invariants
- PAPER only; no real orders or exchange execution.
- Toobit USDT perpetual/futures data only; Spot is not an acceptable fallback.
- No changes to `main`; all remediation must be isolated in a reviewed branch/PR.
- Confidence is a weighted confirmation score, not a probability of profit.

## Confirmed strengths
1. The strategy layer uses five named approaches and validates OHLCV input before analysis.
2. The signal-integrity layer checks the exact strategy set, duplicate names, per-strategy directions, score totals, and vote totals.
3. The decision layer independently gates strategy direction, opposing votes, market regime, ADX, EMA distance, overextension, and multi-timeframe evidence.
4. The risk layer validates inputs, requires three ascending reward/risk targets, rounds levels to exchange tick size, and caps per-trade risk configuration at 1%.
5. The market-data fetch path explicitly labels Toobit perpetual source and validates contract rules; historical candle retrieval is designed to return completed candles.

## Findings requiring remediation or call-site tracing

### F-01 — Risk budget is not position sizing (high priority; integration trace required)
`RiskEngine.calculate()` reports `risk_amount` and `risk_percent`, and calculates entry/stop/targets, but this class does not calculate quantity/contracts from stop distance and contract multiplier. The 1% cap therefore proves only the configured risk budget, not that a proposed PAPER position's modeled loss is capped at that amount. Trace every caller and the PAPER ledger's quantity/contract-multiplier calculation before claiming end-to-end risk enforcement.

Acceptance tests:
- For LONG and SHORT, modeled stop-loss loss including contract multiplier must be <= risk_amount (within explicit rounding tolerance).
- Invalid/missing multiplier or quantity must fail closed.
- Tick rounding must not silently increase modeled risk beyond the cap.

### F-02 — Strategy evidence can be correlated (quality concern)
Trend, momentum, VWAP/EMA and oscillator signals share price-derived inputs. Counting several aligned indicators as separate votes can overstate independent confirmation. Keep the existing score explicitly labelled as a quality score; evaluate incremental value through out-of-sample ablation by market regime and timeframe before changing weights.

Acceptance tests:
- Ablation report must use time-ordered, leakage-free data.
- No confidence/probability claim without calibration evidence.
- Require minimum sample counts and uncertainty intervals before changing production thresholds.

### F-03 — Breakout confirmation is close-based, volume is a separate strategy (quality concern)
The breakout strategy compares the latest close against the preceding 20-candle high/low; volume confirmation is computed as a separate strategy vote. This can permit a breakout direction to receive a score without volume expansion. Do not hardwire a universal volume requirement until tested; measure false-breakout rate and expectancy with/without volume confirmation.

Acceptance tests:
- Compare breakout outcomes with and without volume expansion across BTC and XAU perpetual feeds.
- Separate trend, range, and high-volatility regimes.
- Include fees, funding, spread and conservative slippage in PAPER evaluation.

### F-04 — Cross-market / timeframe evidence needs freshness and completeness audit
The decision layer requires multi-timeframe evidence. Confirm that each timeframe is sourced from the approved perpetual contract, uses completed candles, has independent age/gap checks, and cannot silently substitute a missing timeframe with stale or Spot data.

Acceptance tests:
- Stale, incomplete, duplicate, or wrong-contract timeframe must result in WAIT.
- Missing required timeframe must fail closed.
- Add explicit source/symbol/timeframe provenance to every decision record.

## Remediation order
1. Trace position sizing and prove the 1% stop-loss budget end-to-end (F-01).
2. Audit multi-timeframe source/freshness enforcement (F-04).
3. Add regime-aware breakout/volume evaluation (F-03).
4. Continue strategy ablation and confidence calibration research (F-02).

## Status
This is an initial source-level audit, not a profitability claim and not a complete sign-off. No production code was changed in this audit artifact. Remediation remains pending focused tests and review.