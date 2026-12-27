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


## Connected read-only research pipeline

`research_pipeline.py` restores no state itself; its scheduled/manual workflow first restores the encrypted `paper-state` branch, then reads `opportunities.json`, `performance.json`, and the verified Toobit 15m archive. It aggregates only complete 15m buckets into 1h/4h candles, rejects archive gaps, labels market regime using candles at or before each signal, and evaluates outcomes using strictly later candles. Approved opportunities are normalized by their actual registered PAPER stop distance. Rejected/legacy candidates may use an explicitly labelled 1.5x ATR proxy only when ATR was recorded; older records without price/ATR remain not evaluable. The pipeline emits a JSON artifact and does not send Telegram messages or change production signal policy.

Net strategy comparisons remain unavailable where explicit cost inputs are missing; perpetual positions are excluded from net-R claims until funding is included. Entry slippage is not claimed without both expected and actual entry prices. Promotion remains blocked until genuine out-of-sample fold summaries are supplied; the gate never auto-promotes.


Strategy attribution is grouped independently by market, timeframe, strategy, and regime. Gross R metrics are reported separately from net R. Net metrics are withheld unless every closed trade in that group has a valid net R; small samples are explicitly flagged. This prevents a gross-only result or one market's trades from being mistaken for another market/timeframe's net performance.


For legacy rejected opportunities whose stored audit context predates ATR capture, the pipeline reconstructs ATR14 from verified archived candles strictly up to and including the signal candle, using the same Wilder-style EWM formula as the project's indicator module. If the stored signal price is absent, it uses that signal candle's close and labels it as a proxy. Opportunities without an exact archived signal candle or sufficient ATR history remain not evaluable. This reconstruction is research normalization only; it does not revise the live signal or its historical stop.


The report now groups rejected-candidate forward excursions by market, timeframe, rejection category, and horizon. Complete-window MFE/MAE is kept separate from partial-window observations; partial-only groups are explicitly labelled preliminary and are not promoted into completed performance statistics.
