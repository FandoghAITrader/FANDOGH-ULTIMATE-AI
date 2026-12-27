# FANDOGH ULTIMATE AI

Educational market-data analysis and paper-monitoring project for BTC and gold-related instruments.

> **Paper / educational use only.** This repository is not connected to an order-execution service and must not be used as a source of personalized financial advice. Paper results are simulations and do not represent real fills, costs, or future performance.

## What the project does

The scheduled workflow runs a controlled analysis cycle, validates incoming market data, computes technical features, evaluates the configured analysis components, records paper-monitoring events, sends approved paper signals and lifecycle notifications, and sends one comprehensive status/performance report per two-hour UTC window to the configured Telegram chat.

The project does not place real orders.

## Instruments and data labels

The configured data sources do not represent two equivalent spot markets:

- **BTC/USDT:** BTCUSDT spot-market data, quoted in USDT.
- **Gold-related instrument:** XAU-SWAP-USDT perpetual contract data, settled in USDT. This is a derivative contract, not the same thing as spot XAU/USD.

Reports should retain these distinctions. A perpetual-contract price can differ from a spot gold reference price.

## Main execution path

The canonical GitHub Actions entry point is:

- `run_cycle.py` — scheduled paper-analysis cycle.

The older `main.py` and `run_bot.py` launchers are deprecated. They intentionally exit with a message directing maintainers to the GitHub Actions workflow and `run_cycle.py`; they must not be used as independent runners.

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
| `PAPER_BTC_FEE_RATE` | Fraction | BTC spot fee rate (for example, 0.001 means 0.1%). |
| `PAPER_BTC_SLIPPAGE_BPS` | Basis points | Estimated adverse execution slippage for BTC. |
| `PAPER_XAU_FEE_RATE` | Fraction | XAU perpetual-contract fee rate for the account's applicable fee tier. |
| `PAPER_XAU_SLIPPAGE_BPS` | Basis points | Estimated adverse execution slippage for the XAU contract. |

Set the values under **Settings → Secrets and variables → Actions → Variables** using the current Toobit fee schedule and the account's actual tier. No default rates are assumed. Both values for a market must be present; otherwise the bot keeps gross PAPER statistics and marks net metrics unavailable. Net figures remain estimates, not actual fills.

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
- Preserve the distinction between BTC/USDT spot data and the XAU-SWAP-USDT perpetual contract.
- Do not weaken the read-only permission boundary of the analysis job.
- Do not pass plaintext state between jobs or commit plaintext state to the repository.
- Review dependency and GitHub Action updates before adopting them; run the full test suite after changes.
- Treat paper results as educational observations, not evidence of live-trading profitability.
