# PAPER Edge Quality Engine

`edge_quality_engine.py` adds read-only diagnostics over CLOSED PAPER trades.

## What it measures
- Net R only when risk budget, net PnL, historical funding inclusion, and UTC entry timestamp are valid.
- Aggregate expectancy, profit factor, win rate, and max drawdown in R.
- Separate segments by market, strategy, regime, and timeframe.
- Exclusion counts and the existing conservative `profitability_evidence` result.

## Safety boundaries
- Does not generate signals or place orders.
- Does not modify strategy weights, disable strategies, tune thresholds, or change risk.
- Small segments are marked `DESCRIPTIVE_ONLY`.
- Segmented statistics are descriptive and are not an independent statistical proof.
- Positive edge evidence remains subject to the existing minimum sample/time-cluster and confidence-interval gate; it is not a promise of future returns.

## Usage
```python
from edge_quality_engine import evaluate_edge_quality
report = evaluate_edge_quality(closed_paper_trades)
```
