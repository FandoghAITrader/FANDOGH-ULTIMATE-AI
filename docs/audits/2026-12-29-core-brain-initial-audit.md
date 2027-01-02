# FANDOGH Core Brain Audit — Initial Findings

Date: 2026-12-29
Scope: read-only inspection of `strategy_engine.py`, `signal_engine.py`, `decision_engine.py`, `risk_engine.py`, `position_sizing.py`, `signal_validator.py`, `indicators.py`, and the Toobit market-data path on `main`.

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
5. Position sizing is implemented separately: it validates the exact Toobit USDT perpetual contract, contract multiplier, quantity unit and lot step; floors size to permitted increments; and rejects estimated stop loss above the risk budget.
6. Active PAPER portfolio records are checked for position sizing metadata and reserved risk before portfolio budget is calculated.
7. Historical candle retrieval is designed to return completed candles; market records retain Toobit perpetual source and exact contract symbol.

## Findings requiring deeper validation

### F-01 — Position sizing needs end-to-end property tests (high priority; not a confirmed defect)
The separation between `RiskEngine.calculate()` and `position_sizing.calculate_position_size()` is intentional in the current architecture. The sizing function computes contracts from stop distance and contract multiplier, rounds down to the common permitted step, and checks `estimated_loss <= risk_amount`. The remaining task is to verify this invariant across edge cases, both supported contracts, tick rounding, min/max quantity boundaries, and all PAPER lifecycle paths.

Acceptance tests:
- For LONG and SHORT, modeled stop-loss loss including contract multiplier must be <= risk_amount.
- Invalid/missing multiplier, wrong contract, or invalid quantity increments must fail closed.
- Minimum/maximum quantity boundaries must never force sizing above the risk budget.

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
1. Add property-style sizing tests and verify all PAPER lifecycle paths (F-01).
2. Audit multi-timeframe source/freshness enforcement (F-04).
3. Add regime-aware breakout/volume evaluation (F-03).
4. Continue strategy ablation and confidence calibration research (F-02).

## Status
This is an initial source-level audit, not a profitability claim and not a complete sign-off. The review found robust existing controls; the remaining items are validation and research tasks, not proven production defects. No production code was changed in this audit artifact.