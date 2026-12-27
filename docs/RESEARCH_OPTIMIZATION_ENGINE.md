# Research optimization engine

This package adds five offline research capabilities:

1. Opportunity outcome evaluation for accepted and rejected candidates, using only candles strictly after the signal candle and reporting MFE/MAE in R.
2. Market-regime classification (trending/ranging) with a separate high/normal volatility overlay.
3. Execution diagnostics for expected-versus-actual entry slippage and explicit fee/slippage coverage.
4. Strategy comparison by strategy and regime, with sample-size warnings and net expectancy/profit factor only when all net-R values exist.
5. An out-of-sample promotion gate requiring multiple folds, adequate closed-trade count, complete costs, fold consistency, and no lookahead flag.

## Safety boundary

The research engine is offline and side-effect free. It does not submit orders, call Telegram, access exchange accounts, change signal thresholds, or auto-promote a candidate. It consumes normalized records. Opportunity outcomes require a signal timestamp, reference price, direction, and positive stop-distance (risk_distance); incomplete records are marked NOT_EVALUABLE rather than assigned invented results.

The verified Toobit archive currently covers 5m/15m and has not yet accumulated 90 days. Reports must state actual coverage and must not claim a 90-day backtest before sufficient verified history exists. For perpetual instruments, net performance is ineligible unless fees, slippage, funding, and sizing are represented.

Run tests: python -m unittest tests.test_research_optimization_engine
