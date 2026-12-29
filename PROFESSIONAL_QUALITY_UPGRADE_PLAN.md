# FANDOGH ULTIMATE AI — Seven-Pillar Professional Upgrade

## Operating contract

This programme is PAPER-only. The only approved market instruments are Toobit USDT perpetual contracts. No live orders, exchange order endpoints, automatic source patching, automatic merge, or automatic rollback may be introduced by this work.

The audit is read-only. It reports evidence and unresolved gates; it does not convert missing evidence into a pass.

## Seven workstreams and exit criteria

1. **Statistical edge and profitability evidence**
   - Evaluate only closed, independently timestamped out-of-sample PAPER trades.
   - Report sample count, independent UTC-day coverage, expectancy, drawdown, uncertainty intervals, and per-market/per-regime slices.
   - Keep conclusions withheld when the sample or independent time-cluster threshold is not met.
   - Exit: reproducible report with at least 30 closed trades across at least 10 independent UTC days, plus a longer holdout and sensitivity review. These are minimum interpretation gates, not a guarantee of future performance.

2. **Execution costs and fill realism**
   - Separate observed spread, configured fees, slippage assumptions, funding, and depth impact. A joint 3×3 fee/slippage stress grid now evaluates harsher assumptions for closed PAPER trades without changing signals or risk.
   - Preserve explicit unknowns. Never infer the unit of Toobit depth quantities without authoritative contract documentation and validation.
   - Distinguish theoretical candle outcomes from observed quotes and simulated fills.
   - Exit: reconciled fee tier, funding history, quantity unit/contract multiplier, conservative fill model, and tests for partial exits, gaps, stale books, and adverse fills.

3. **Sentinel diagnosis and guarded repair**
   - Prove the synthetic failure path from bounded/redacted evidence through diagnosis, candidate proposal and the independent human-review gate. A synthetic E2E test now covers the evidence-to-gate path; live workflow_run artifact upload/download and post-merge telemetry remain separate integration gates.
   - Missing, malformed, oversized, stale, or untrusted evidence must block the repair path.
   - Exit: repeatable failure-path E2E evidence. No automatic patch application, merge, or rollback.
   - A manual-only producer workflow is configured to upload a bounded synthetic failure artifact and intentionally finish red, so the real GitHub workflow_run consumer can be checked after an explicit operator dispatch on main. This is not a production incident and is not dispatched automatically.

4. **Historical data and walk-forward validation**
   - Verify source, instrument, timestamps, candle closure, gaps, duplicates, timezone, mark/last-price semantics, and funding coverage.
   - Use chronological train/validation/test partitions and a final untouched holdout. Prevent look-ahead and parameter leakage.
   - A target-aware preflight now blocks PAPER backtests unless the selected market/timeframe has fresh, contiguous auxiliary history. A weekly 60-day 4h run is scheduled; the existing 16-day 1h evidence run remains scheduled separately.
   - Exit: documented 90-day-or-longer coverage where available, multi-regime evaluation, data-quality report, and reproducible artifacts. Insufficient source history must remain an explicit limitation.
   - The Full Project Test Suite now generates the Futures candle-integrity and order-book cadence reports before the seven-pillar audit; the combined artifact records actual coverage, freshness, gaps, and readiness rather than relying only on source-code presence.

5. **Strategy independence and signal quality**
   - Emit leave-one-strategy-out score ablation after raw strategy analysis and again after regime weighting; this is diagnostic metadata only and never changes signal approval. Add feature-family correlation, historical replay and performance attribution as the next evidence layer.
   - Avoid counting correlated EMA, RSI, MACD, stochastic, and trend features as independent confirmations.
- Run pairwise-complete Pearson and Spearman diagnostics on aligned feature series (minimum sample gate, missing-value handling, constant-feature withholding, and a high-correlation review threshold); never auto-adjust signal weights from correlation alone.
   - Report results by market regime and strategy, including rejected/WAIT signals.
   - Exit: documented ablation results and stable out-of-sample performance after removing redundant inputs.

6. **Futures-only market-data isolation**
   - Trace every historical-data reader and producer. The low-timeframe backtest loader now has regression tests proving it ignores Spot directories and reads only the explicit Futures allowlist. Legacy Spot files remain unused inventory pending a separate retention decision.
   - Enforce exact Toobit USDT perpetual symbol/source metadata at ingestion, storage, replay, and reporting boundaries.
   - Do not delete historical files until their usage is proven absent and retention is approved.
   - Exit: automated negative tests proving Spot fixtures cannot enter production signal, sizing, performance, or backtest paths.

7. **GitHub Actions and dependency supply-chain security**
   - Use least-privilege workflow/job permissions, immutable action references or a supported dependency lockfile, pinned Python dependencies, and automated dependency/security checks.
   - Treat workflow_run artifacts as untrusted input; never check out and execute untrusted PR code in a privileged workflow.
   - Exit: every workflow audited, all action references immutable or explicitly risk-accepted, and security findings reviewed.

## Initial repository observations

The read-only audit currently records the existence of several mature building blocks: dependence-aware statistics, a PAPER walk-forward evaluator, explicit fee/slippage modelling, exact Toobit perpetual configuration guards, and a fail-closed Sentinel lifecycle.

Latest main-branch Toobit archive audit (2026-12-29): all four BTC/XAU 5m/15m feeds were fresh and integrity-clean, with zero gaps or duplicate candles. Auxiliary coverage is ready for the 1h/16d and 4h/60d research targets. The 1h/90d and 4h/90d targets remain unready; their projected dates assume uninterrupted collection and are not guarantees.

It also deliberately keeps the following open:
- Code and test coverage do not prove a profitable statistical edge.
- Historical funding is integrated through exact settlement-time mark-price checks and fail-closed ambiguity handling. Net PnL is reported only when the funding history and every required settlement mark are complete; the remaining execution-cost gap is depth impact and validation of fee/slippage assumptions against real fills.
- The public order-book depth quantity unit is not verified, so depth-impact estimates must remain withheld.
- A controlled Sentinel failure-path E2E run remains required.
- Legacy Spot history files exist in the repository and must be traced before deletion.
- Strategy ablation/independence evidence is required.
- The initial inventory found 105 mutable action references across 44 workflows; this branch pins those references to verified full-length SHAs. The audit now checks for regressions. Job-level permission scopes and transitive dependencies still require review.

## CI artifact

`professional_quality_audit.py` produces deterministic JSON with seven pillar statuses, evidence, gaps, legacy Spot inventory, action-reference inventory, and explicit safety invariants. Its overall status is intentionally not a production-readiness certification.
