# FANDOGH ULTIMATE AI

Educational market-data analysis and paper-monitoring project for BTC and gold-related instruments.

> **Paper / educational use only.** This repository is not connected to an order-execution service and must not be used as a source of personalized financial advice. Paper results are simulations and do not represent real fills, costs, or future performance.

## What the project does

The scheduled workflow runs a controlled analysis cycle, validates incoming market data, computes technical features, evaluates the configured analysis components, records paper-monitoring events, sends approved paper signals and lifecycle notifications, and sends live monitoring updates for currently open or review-required paper positions in the configured Telegram chat. Historical performance details are not repeated in routine live reports; a compact monthly summary is generated separately for the previous UTC month.

The project does not place real orders. Spot market metadata, Spot sizing, Spot cost assumptions, and synthetic Spot-short simulations are rejected by the supported instrument and backtest boundaries.

## Instruments and data labels

Both configured data sources and every supported paper-sizing/backtest path are restricted to Toobit USDT-settled perpetual contracts. Spot instruments and synthetic Spot shorts are not supported:

- **BTC/USDT:** BTC-SWAP-USDT perpetual-contract market data, settled in USDT.
- **Gold-related instrument:** XAU-SWAP-USDT perpetual-contract market data, settled in USDT.

Reports must retain the exact contract symbols and identify both prices as perpetual-contract prices.

## Main execution path

The canonical GitHub Actions entry point is:

- `run_cycle.py` — scheduled paper-analysis cycle.

The older `main.py` and `run_bot.py` launchers are deprecated. They intentionally exit with a message directing maintainers to the GitHub Actions workflow and `run_cycle.py`; they must not be used as independent runners.

## Telegram reporting policy

- Routine two-hour status messages are live-only: they include currently open or review-required paper positions, not a dump of closed-trade history.
- The recurring live-report path uses the live monitoring report builder. Legacy historical report builders are not used for scheduled live status delivery.
- A separate monthly workflow summarizes only trades closed during the previous UTC calendar month. It reports compact aggregate results (profit/loss and win/loss counts); it does not list every closed trade.
- Monthly net performance is shown only when the required fee/slippage model and position-size inputs are complete for every included trade. Otherwise net performance is explicitly marked unavailable; gross PAPER results remain distinguishable.
- Telegram delivery is acknowledged only when Telegram returns a successful API response. A green GitHub run by itself is not proof that a live status message was sent.

## Toobit low-timeframe candle archive

The archive workflow stores completed 5m and 15m candles from Toobit's public market-data API for BTC-SWAP-USDT and XAU-SWAP-USDT perpetual contracts. Data is partitioned into UTC-day CSV files under `data/market_history/`. The collector validates candle continuity and the requested window before persisting a batch; incomplete responses fail closed rather than writing partial history.

The initial bootstrap is intentionally conservative: approximately six days of 5m data and 28 days of 15m data, based on observed API availability, not a guaranteed retention promise. The archive grows only while collection succeeds. It cannot reconstruct candles no longer served by Toobit. If an interruption exceeds the provider's available history window, the missing range may be unrecoverable.

## High-level components

| Component | Responsibility |
| --- | --- |
| `market_data.py` | Retrieves and validates market candle data. |
| `indicators.py` | Calculates technical data features. |
| `strategy_engine.py` / `decision_engine.py` | Evaluates configured analysis logic and combines evidence. |
| `signal_validator.py` | Checks analysis output for consistency and required fields. |
| `risk_engine.py` | Supplies paper-simulation risk calculations. |
| `performance_engine.py` | Tracks paper records and lifecycle notifications. |
| `telegram_bot.py` | Sends configured informational Telegram messages. |
| `state_store.py` | Restores and encrypts persistent paper state. |
| `run_cycle.py` | Coordinates the canonical workflow cycle. |

## GitHub Actions operation

The workflow is `.github/workflows/run.yml`.

It can be started manually with **Actions → FANDOGH ULTIMATE AI → Run workflow**. It is also scheduled with a five-minute cron expression. GitHub-hosted scheduled workflows are best-effort; execution can be delayed and is not guaranteed to start exactly on the minute. Periodic Telegram reports are aligned to two-hour UTC buckets and sent on the first successful cycle in each bucket. The acknowledged bucket is stored in encrypted `report_state.json.enc`; failed Telegram delivery does not advance it, so a later cycle retries.

The workflow is split into two permission boundaries:

1. **paper-analysis** has repository read permission only. Checkout credentials are not persisted. It runs the regression and integration tests before restoring or modifying persistent state, then performs the paper-analysis cycle and encrypts the resulting state.
2. **publish-paper-state** runs only after successful analysis. It has the write permission needed to publish the encrypted state files to the `paper-state` branch.

Only these encrypted files are passed between jobs:

- `performance.json.enc`
- `report_state.json.enc`
- `opportunities.json.enc`

The transfer artifact is configured to expire after one day. The `paper-state` branch contains encrypted state, not plaintext state. Encryption still depends on keeping the encryption key secret.

## Required GitHub Actions secrets

Configure these in the repository's **Settings → Secrets and variables → Actions** area:

| Secret | Purpose |
| --- | --- |
| `BOT_TOKEN` | Telegram bot authentication. |
| `CHAT_ID` | Destination Telegram chat identifier. |
| `PAPER_STATE_ENCRYPTION_KEY` | Key used by `state_store.py` to restore and encrypt paper state. |

Never commit secret values, paste them into issues, or include them in logs. If a secret is exposed, rotate it through its issuing service.

The analysis job receives the Telegram secrets only in the Telegram cycle step and the encryption key only in the state restore/encrypt steps. The publishing job does not need those secrets.

## Optional GitHub Actions variables for net paper metrics

The workflow reads these non-secret repository **Variables** (not Secrets):

| Variable | Unit | Meaning |
| --- | --- | --- |
| `PAPER_BTC_FEE_RATE` | Fraction | BTC USDT perpetual fee rate (for example, 0.001 means 0.1%). |
| `PAPER_BTC_SLIPPAGE_BPS` | Basis points | Estimated adverse execution slippage for BTC. |
| `PAPER_XAU_FEE_RATE` | Fraction | XAU perpetual-contract fee rate for the account's applicable fee tier. |
| `PAPER_XAU_SLIPPAGE_BPS` | Basis points | Estimated adverse execution slippage for the XAU contract. |

Set the values under **Settings → Secrets and variables → Actions → Variables** using the current Toobit fee schedule and the account's actual tier. No default rates are assumed. Both values for a market must be present; otherwise the bot keeps gross PAPER statistics and marks net metrics unavailable. Net figures remain estimates, not actual fills.

## Historical backtest data limits

The paper walk-forward backtest requires complete lower-timeframe 5m/15m coverage for the requested interval. It merges the committed Toobit archive with current API history, with API candles taking precedence for duplicate timestamps. Every expected completed candle must be present; otherwise the run stops with `ARCHIVE_COVERAGE_INCOMPLETE`. No synthetic candles and no cross-exchange substitutions are allowed.

A 90-day backtest must not be described as available until the full required 90-day lower-timeframe history is genuinely present and passes coverage checks. Until then, choose a shorter window only if its full required coverage is available. The archive's initial 6-day/28-day bootstrap does not itself satisfy a 90-day test.

## Profitability evidence policy

A profitable-looking PAPER backtest is not automatically treated as evidence of a durable edge. Every production walk-forward summary includes a `profitability_evidence` status. It remains unconfirmed unless all closed trades have complete configured fees and slippage, complete historical funding, a valid risk budget, and a valid UTC entry timestamp.

The evidence gate requires at least 30 closed trades and 10 independent UTC entry days. It uses the timestamp-clustered moving-block bootstrap already used by the project. A positive edge is only labelled `POSITIVE_EDGE_EVIDENCE_NOT_GUARANTEE` when the lower 95% net-expectancy interval is above zero and net profit factor exceeds 1.0. Otherwise the result remains insufficient or unconfirmed. This status is a research quality gate, not a prediction or a promise of future returns.

The `FANDOGH PAPER EDGE EVIDENCE` workflow runs a 21-day, 1h production-signal PAPER walk-forward for BTC and XAU after relevant changes and weekly. The 21-day request provides a nominal 250-candle warmup plus a 250-candle out-of-sample window; the archive-readiness gate must still confirm contiguous 5m/15m auxiliary history and the production runner must verify actual main-timeframe coverage. This initial evidence check is not a substitute for longer verified history. The 4h/90-day study remains unavailable until its complete required Toobit perpetual history is present.

Net PnL is deliberately withheld if account-specific fee/slippage variables or complete historical funding data are missing. Configure the repository Actions Variables `PAPER_BTC_FEE_RATE`, `PAPER_BTC_SLIPPAGE_BPS`, `PAPER_XAU_FEE_RATE`, and `PAPER_XAU_SLIPPAGE_BPS` from the applicable Toobit account fee tier and a measured slippage assumption; do not substitute guessed defaults.

## Local setup and tests

The workflow uses Python 3.11.

Install dependencies:

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Run the test suites:

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s tests/tests -p "test*.py" -v
python -m unittest discover -s tests/test_system_integration.py/tests -p "test*.py" -v
python -m unittest discover -s tests -p "system_integration_test.py" -v
```

The same four test commands are included in the scheduled preflight and regression workflows. The nested integration suite and the legacy root integration suite are distinct and both are run. A successful test run checks code behavior; it does not prove that an external data provider, Telegram, GitHub schedule, or secret configuration is currently available.

## Maintenance notes

- Keep `run_cycle.py` as the single canonical workflow entry point.
- Keep routine Telegram status reports live-only; reserve closed-trade performance summaries for the monthly workflow.
- Preserve the strict Toobit USDT-perpetual-only boundary for both BTC-SWAP-USDT and XAU-SWAP-USDT. Spot and synthetic-short execution paths are unsupported and must be rejected.
- Do not weaken the read-only permission boundary of the analysis job.
- Do not pass plaintext state between jobs or commit plaintext state to the repository.
- Review dependency and GitHub Action updates before adopting them; run the full test suite after changes.
- Treat paper results as educational observations, not evidence of live-trading profitability.
