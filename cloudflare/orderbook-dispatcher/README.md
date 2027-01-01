# FANDOGH external Order Book dispatcher (staged)

This Worker is limited to dispatching the existing Toobit **USDT perpetual** order-book archive workflow. It does not collect market data, read exchange credentials, place orders, mutate PAPER state, or dispatch any other workflow.

## Stage-1 boundary

- Five-minute Cron Trigger with UTC slot identity and Durable Object serialization/idempotency. `DISPATCH_MODE` defaults to `shadow`; shadow mode records/deduplicates timer slots and sends only the Worker heartbeat. It requires no GitHub App credentials, does not poll GitHub, and cannot dispatch the archive. `dispatch` mode is an explicit later cutover setting.
- A Durable Object serializes slot claims, blocks a new dispatch while a previous run is unresolved, and retains terminal history for three days (up to 1,000 records) while preserving unresolved/ambiguous records indefinitely. Skipped overlapping slots are recorded; unresolved states fail closed and require operator reconciliation rather than risking duplicate collection.
- The dispatcher sends only `ref: main`; it intentionally sends no workflow inputs because the current order-book workflow does not declare `workflow_dispatch.inputs`.
- GitHub App installation tokens are minted at runtime. Use a dedicated GitHub App installed only on this repository with **Actions: read/write** and **Metadata: read-only**. Do not use a personal access token.
- Dispatch uses `return_run_details=true`. The returned run ID is persisted and polled; dispatch acceptance is never reported as successful execution.
- Explicit 429 / rate-limit 403 responses may be retried once through a Durable Object alarm. Network failures after the dispatch request begins and 5xx outcomes are not blindly retried because acceptance may be ambiguous. Authentication/token failures before dispatch are recorded as known preflight failures, so they do not permanently lock the scheduler. Permission errors and 422 are not retried.
- Workflow identity is checked using the API `path`, not display `name`.
- External Healthchecks integration is configured by secrets only; no secrets are present in this PR. Shadow mode requires only `HEALTHCHECKS_WORKER_URL`. Dispatch mode additionally requires `HEALTHCHECKS_RUN_URL` and all GitHub App/repository credentials.
- This PR adds code and tests only. It does not deploy the Worker or activate its Cron Trigger. The first deployment stage must set/retain `DISPATCH_MODE=shadow`; do not set `dispatch` before separate cutover approval.

## Scheduler coexistence and cutover boundary

The existing GitHub native `schedule` trigger remains active on `main` during the initial **shadow-only** observation. It is safe to run the five-minute Worker Cron at the same time ONLY because `DISPATCH_MODE=shadow` records timer slots and heartbeats but cannot poll GitHub or dispatch a workflow. Confirm the deployed Worker variable is `shadow` before enabling its Cron.

Before switching to `DISPATCH_MODE=dispatch`, a separate reviewed cutover change must remove the native `schedule` trigger from the order-book workflow and verify that change is active on `main`. Never run two dispatch-capable schedulers concurrently. Rollback must disable the Worker Cron first, then restore the native schedule. The native schedule is a rollback mode, not a simultaneous dispatch fallback. No cutover is included in this PR.

## Required Worker secrets

For the initial shadow stage, configure only:

- `HEALTHCHECKS_WORKER_URL` (private ping URL for Worker invocation heartbeat)

Only after the separate scheduler cutover is approved, add these dispatch-mode secrets:

- `GITHUB_APP_ID`
- `GITHUB_APP_INSTALLATION_ID`
- `GITHUB_APP_PRIVATE_KEY` (PEM private key)
- `HEALTHCHECKS_RUN_URL` (private ping URL for completed workflow-run heartbeat)

Never commit secret values or paste them into chat.

## Health semantics

The Durable Object ledger distinguishes `dispatching`, `dispatched`, `running`, `skipped_overlap`, `completed_success`, `completed_failure`, `accepted_untracked`, `dispatch_unknown`, `preflight_failed`, and retry failures (including `retry_unknown` for an ambiguous retry response). A new slot is not dispatched while any prior run is unresolved, including an ambiguous dispatch with no run ID; those cases fail closed until reconciled. Only `completed_success` is a successful timer execution. A temporary GitHub run lookup 404 remains pollable and is not treated as success. Worker invocation and completed-run healthchecks use separate endpoints. Each Cron invocation emits its own Worker start/success/failure heartbeat, even if a slot is blocked or duplicate; a completed-run heartbeat is emitted once per resolved run. An outage in the monitoring service never blocks dispatch.

## Tests

Run with Node.js 20+:

```sh
node --test cloudflare/orderbook-dispatcher/test/*.test.js
```

## Rollout gates

1. Review and test code; no Cloudflare deployment is performed by this PR.
2. Deploy the Worker with its five-minute Cron enabled, `DISPATCH_MODE=shadow`, and only the Worker Healthchecks secret. The native GitHub schedule remains active and safe because shadow mode cannot dispatch.
3. Observe shadow slots for six hours: at least 65/72 unique slot observations, no gap over 15 minutes, healthy Worker heartbeats, and zero Worker-generated GitHub workflow dispatches. Fewer than 60/72 => stop and investigate; 60–64 => hold without promotion.
4. Verify missed-heartbeat alerting by disabling Worker Cron after the shadow observation.
5. Configure a dedicated GitHub App with only Actions read/write and Metadata read-only; add dispatch-mode secrets outside Git.
6. In a separate reviewed cutover, remove the native GitHub `schedule` trigger and verify it is disabled on `main` before switching Worker mode. Never run two dispatch-capable schedulers concurrently.
7. Set `DISPATCH_MODE=dispatch` only after cutover and explicit operational approval.
8. Six-hour dispatch acceptance: at least 65/72 completed-success runs; fewer than 60/72 => disable Worker and restore native schedule; 60–64 => hold and investigate.
9. Twenty-four-hour dispatch acceptance including UTC midnight: at least 260/288 successful completions and no gap over 15 minutes.
10. Do not claim resolution until both dispatch observation windows pass.
6. Six-hour observation: at least 65/72 successful completed runs; fewer than 60/72 => disable Worker and restore native schedule; 60–64 => stop expansion and investigate.
7. Twenty-four-hour observation including UTC midnight: at least 260/288 successful completed runs and no gap over 15 minutes.
8. Deliberately disable Worker and verify external missed-heartbeat alerting.
9. Do not claim resolution until both observation windows pass.

GitHub's 60-day scheduled-workflow inactivity rule is independent of Worker dispatches. Worker `workflow_dispatch` runs do not count as default-branch activity. Normal archive commits currently provide activity; if default-branch commits stop approaching 45 days, add a separately reviewed monthly keepalive commit workflow. Do not rely on manual dispatches as keepalive activity.

Candle archive, PAPER signal workflows, `four_hour_best_paper_signal.yml`, and `paper-state-instrument-audit` remain out of scope.
