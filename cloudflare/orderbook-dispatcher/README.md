# FANDOGH external Order Book dispatcher (staged)

This Worker is deliberately limited to dispatching the existing Toobit **USDT perpetual** order-book archive workflow. It does not collect market data, read exchange credentials, place orders, mutate PAPER state, or dispatch any other workflow.

## Stage-1 boundary

- One cron slot every five minutes; UTC slot identity is `floor(scheduledTime / 300000) * 300000`.
- A Durable Object serializes slot claims and stores a bounded three-day ledger.
- The dispatcher sends only `ref: main`; it intentionally sends no workflow inputs because the current order-book workflow does not declare `workflow_dispatch.inputs`.
- GitHub App installation tokens are minted at runtime. Use a dedicated GitHub App installed only on this repository with **Actions: read/write** and **Metadata: read-only**. Do not use a personal access token.
- Dispatch uses `return_run_details=true`. The returned run ID is persisted and polled; dispatch acceptance is never reported as successful execution.
- Explicit 429 / rate-limit 403 responses may be retried once through a Durable Object alarm. Network failures, 5xx, permission errors, and 422 are not retried because acceptance may be ambiguous or configuration is invalid.
- The Worker has no Cloudflare deployment or live schedule activation in this PR.

## Required Worker secrets

Set these with `wrangler secret put` or the Cloudflare dashboard:

- `GITHUB_APP_ID`
- `GITHUB_APP_INSTALLATION_ID`
- `GITHUB_APP_PRIVATE_KEY` (PEM private key)
- `HEALTHCHECKS_URL` (private ping URL)

Never commit secret values or paste them into chat.

## Health semantics

The health endpoint reports the latest ledger record. Ledger states distinguish `dispatching`, `dispatched`, `running`, `completed_success`, `completed_failure`, `accepted_untracked`, `dispatch_unknown`, and explicit retry failures. Only `completed_success` is a successful timer execution.

## Tests

Run with Node.js 20+:

```sh
node --test cloudflare/orderbook-dispatcher/test/*.test.js
```

## Rollout gates

1. Review and test code; no secrets or Cloudflare deployment in this stage.
2. Deploy with cron disabled and exercise the health endpoint.
3. Configure the GitHub App and Healthchecks secrets outside Git.
4. Enable only the order-book cron after an explicit operational approval.
5. Observe 6 hours: at least 65/72 successful completed runs; fewer than 60/72 is an automatic stop and rollback. 60–64 is inconclusive and blocks expansion.
6. Observe 24 hours including UTC midnight: at least 260/288 successful completed runs, no gap over 15 minutes.
7. Test deliberate Worker shutdown and confirm external missed-heartbeat alerting.
8. Candle archive, PAPER signal workflows, `four_hour_best_paper_signal.yml`, and `paper-state-instrument-audit` remain out of scope.

GitHub's native schedule remains enabled as a fallback. GitHub Actions concurrency is not changed here.
