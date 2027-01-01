const API = "https://api.github.com";
const WORKFLOW = ".github/workflows/archive-toobit-orderbook.yml";
const ALLOWED_REPOSITORY = "FandoghAITrader/FANDOGH-ULTIMATE-AI";
const FIVE_MINUTES = 5 * 60 * 1000;
const LEDGER_KEY = "dispatch-ledger-v1";
const OUTSTANDING_STATES = new Set([
  "dispatching", "dispatched", "running", "retry_scheduled", "retry_dispatching",
  "accepted_untracked", "dispatch_unknown", "retry_unknown", "workflow_identity_mismatch",
]);

function base64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function der(tag, content) {
  const length = content.length;
  let lengthBytes;
  if (length < 128) {
    lengthBytes = Uint8Array.of(length);
  } else {
    const octets = [];
    let remaining = length;
    while (remaining > 0) {
      octets.unshift(remaining & 0xff);
      remaining >>>= 8;
    }
    lengthBytes = Uint8Array.of(0x80 | octets.length, ...octets);
  }
  const output = new Uint8Array(1 + lengthBytes.length + length);
  output[0] = tag;
  output.set(lengthBytes, 1);
  output.set(content, 1 + lengthBytes.length);
  return output;
}

function concatBytes(...arrays) {
  const output = new Uint8Array(arrays.reduce((total, item) => total + item.length, 0));
  let offset = 0;
  for (const item of arrays) {
    output.set(item, offset);
    offset += item.length;
  }
  return output;
}

function pemToBytes(pem) {
  const match = String(pem).match(/-----BEGIN ([A-Z ]+)-----([\s\S]+?)-----END \1-----/);
  if (!match) throw new Error("invalid_private_key_pem");
  const binary = atob(match[2].replace(/\s/g, ""));
  const keyBytes = Uint8Array.from(binary, (char) => char.charCodeAt(0));
  if (match[1] === "PRIVATE KEY") return keyBytes; // PKCS#8
  if (match[1] !== "RSA PRIVATE KEY") throw new Error("unsupported_private_key_pem_type");
  // GitHub App downloads commonly provide PKCS#1 RSA keys. WebCrypto
  // imports PKCS#8, so wrap the PKCS#1 DER without changing the key material.
  const rsaEncryptionOid = Uint8Array.of(
    0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86,
    0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00,
  );
  const version = Uint8Array.of(0x02, 0x01, 0x00);
  return der(0x30, concatBytes(version, rsaEncryptionOid, der(0x04, keyBytes)));
}

export function utcSlot(timestamp) {
  if (!Number.isFinite(timestamp) || timestamp < 0) throw new Error("invalid_schedule_time");
  return Math.floor(timestamp / FIVE_MINUTES) * FIVE_MINUTES;
}

export function classifyDispatchResponse(status, headers = new Headers(), nowMs = Date.now()) {
  if (status >= 200 && status < 300) return { kind: "accepted" };
  const rawRetryAfter = headers.get("retry-after");
  const numericRetryAfter = Number(rawRetryAfter);
  const retryDate = rawRetryAfter && !Number.isFinite(numericRetryAfter) ? Date.parse(rawRetryAfter) : NaN;
  const retryAfter = Number.isFinite(numericRetryAfter) && numericRetryAfter > 0
    ? numericRetryAfter
    : Number.isFinite(retryDate) && retryDate > nowMs
      ? Math.ceil((retryDate - nowMs) / 1000)
      : 60;
  const remaining = headers.get("x-ratelimit-remaining");
  if (status === 429 || (status === 403 && (remaining === "0" || Boolean(rawRetryAfter)))) {
    return { kind: "retryable_rate_limit", retryAfterSeconds: Math.min(retryAfter, 900) };
  }
  if (status === 403) return { kind: "permission_denied" };
  if (status === 422) return { kind: "invalid_dispatch" };
  return { kind: "ambiguous_or_failed" };
}

export function identifyWorkflow(run, expectedPath = WORKFLOW) {
  if (!run || typeof run !== "object") return false;
  const path = String(run.path || "").split("@", 1)[0];
  return path === expectedPath;
}

function encodeJson(value) {
  return new TextEncoder().encode(JSON.stringify(value));
}

async function signJwt(appId, privateKeyPem, nowSeconds = Math.floor(Date.now() / 1000)) {
  const header = base64url(encodeJson({ alg: "RS256", typ: "JWT" }));
  const payload = base64url(encodeJson({ iat: nowSeconds - 30, exp: nowSeconds + 8 * 60, iss: appId }));
  const unsigned = `${header}.${payload}`;
  const key = await crypto.subtle.importKey(
    "pkcs8", pemToBytes(privateKeyPem),
    { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["sign"],
  );
  const signature = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key, new TextEncoder().encode(unsigned));
  return `${unsigned}.${base64url(new Uint8Array(signature))}`;
}

async function githubInstallationToken(env) {
  // Enforce the repository boundary in code, not only in deployment docs.
  if (env.GITHUB_REPOSITORY !== ALLOWED_REPOSITORY) {
    throw new Error("repository_not_allowlisted");
  }
  const jwt = await signJwt(env.GITHUB_APP_ID, env.GITHUB_APP_PRIVATE_KEY);
  const response = await fetch(`${API}/app/installations/${env.GITHUB_APP_INSTALLATION_ID}/access_tokens`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${jwt}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "fandogh-timer",
    },
    // Even if the App installation has broader access, this token is narrowed
    // to the single repository that this Worker is permitted to dispatch.
    body: JSON.stringify({ repositories: [ALLOWED_REPOSITORY.split("/")[1]] }),
  });
  if (!response.ok) throw new Error(`installation_token_http_${response.status}`);
  const data = await response.json();
  if (!data.token) throw new Error("installation_token_missing");
  return data.token;
}

async function githubRequest(path, token, options = {}) {
  return fetch(`${API}${path}`, {
    ...options,
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "fandogh-timer",
      ...(options.headers || {}),
    },
  });
}

async function findActiveWorkflowRuns(token, repository) {
  const endpoint = `/repos/${repository}/actions/workflows/archive-toobit-orderbook.yml/runs`;
  const activeStatuses = new Set(["queued", "in_progress", "waiting", "pending", "requested"]);
  const active = new Map();
  let nextPath = `${endpoint}?branch=main&per_page=100&page=1`;
  // Fail closed rather than treating an incomplete scan as "no active run".
  // The hard cap protects the Worker from unbounded API pagination.
  for (let page = 1; nextPath && page <= 20; page += 1) {
    const response = await githubRequest(nextPath, token);
    if (!response.ok) throw new Error(`active_run_lookup_http_${response.status}`);
    const payload = await response.json();
    if (!Array.isArray(payload.workflow_runs)) throw new Error("active_run_lookup_invalid_payload");
    for (const run of payload.workflow_runs) {
      if (
        identifyWorkflow(run)
        && run.head_branch === "main"
        && activeStatuses.has(run.status)
        && Number.isSafeInteger(run.id)
      ) active.set(run.id, run);
    }

    const link = response.headers.get("link") || "";
    const match = link.match(/<([^>]+)>\s*;\s*rel="next"/i);
    if (!match) {
      nextPath = null;
      break;
    }
    const nextUrl = new URL(match[1]);
    if (
      nextUrl.origin !== API
      || nextUrl.pathname !== endpoint
      || nextUrl.searchParams.get("branch") !== "main"
    ) throw new Error("active_run_lookup_invalid_next_link");
    nextPath = `${nextUrl.pathname}${nextUrl.search}`;
    if (page === 20) throw new Error("active_run_lookup_pagination_limit");
  }
  return [...active.values()];
}
async function healthcheck(env, suffix = "", kind = "worker") {
  const configuredUrl = kind === "run" ? env.HEALTHCHECKS_RUN_URL : env.HEALTHCHECKS_WORKER_URL;
  if (!configuredUrl) return null;
  try {
    const base = configuredUrl.replace(/\/$/, "");
    const response = await fetch(`${base}${suffix}`, { method: "GET" });
    if (!response.ok) return `healthcheck_http_${response.status}`;
    return null;
  } catch (error) {
    // Monitoring outages must never block or misclassify the GitHub dispatch.
    return String(error).slice(0, 160);
  }
}


export class OrderbookDispatchLedger {
  constructor(state, env) {
    this.state = state;
    this.env = env;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") {
      const ledger = await this.readLedger();
      return Response.json({
        ok: true,
        workflow: WORKFLOW,
        records: ledger.length,
        latest: ledger.at(-1) || null,
      });
    }
    if (request.method === "POST" && url.pathname === "/poll") {
      await this.pollOutstanding();
      return Response.json({ ok: true });
    }
    if (request.method === "POST" && url.pathname === "/shadow") {
      const body = await request.json().catch(() => ({}));
      const slot = utcSlot(Number(body.scheduledTime));
      const record = await this.recordShadowSlot(slot);
      return Response.json({ mode: "shadow", ...record });
    }
    if (request.method !== "POST" || url.pathname !== "/tick") {
      return new Response("not_found", { status: 404 });
    }
    const body = await request.json().catch(() => ({}));
    const slot = utcSlot(Number(body.scheduledTime));
    const claim = await this.claimSlot(slot);
    if (claim.duplicate) return Response.json({ duplicate: true, record: claim.record });
    if (claim.blocked) {
      return Response.json({ dispatched: false, blockedByOutstandingRun: true, record: claim.record });
    }
    return this.processSlot(claim.record);
  }

  pruneLedger(records) {
    const cutoff = Date.now() - 3 * 24 * 60 * 60 * 1000;
    const valid = records.filter((item) => item && typeof item.slot === "number");
    const unresolved = valid.filter((item) => OUTSTANDING_STATES.has(item.state));
    const recentTerminal = valid
      .filter((item) => !OUTSTANDING_STATES.has(item.state) && item.slot >= cutoff)
      .slice(-1000);
    // Never age out an unresolved dispatch: doing so could silently permit
    // a duplicate run after an ambiguous API outcome.
    return [...recentTerminal, ...unresolved].sort((a, b) => a.slot - b.slot);
  }

  async readLedger() {
    return (await this.state.storage.get(LEDGER_KEY) || [])
      .filter((item) => item && typeof item.slot === "number");
  }

  async recordShadowSlot(slot) {
    // Shadow observations are terminal ledger entries: they prove the timer
    // fired without contacting GitHub or dispatching the archive workflow.
    return this.state.storage.transaction(async (txn) => {
      const records = (await txn.get(LEDGER_KEY) || [])
        .filter((item) => item && typeof item.slot === "number");
      const existing = records.find((item) => item.slot === slot);
      if (existing) return { duplicate: true, record: existing };
      const record = {
        slot,
        workflow: WORKFLOW,
        mode: "shadow",
        state: "shadow_observed",
        createdAt: new Date().toISOString(),
      };
      records.push(record);
      await txn.put(LEDGER_KEY, this.pruneLedger(records));
      return { duplicate: false, record };
    });
  }

  async claimSlot(slot) {
    // Atomically reject a new slot while any previous dispatch is unresolved.
    // This closes the race between adjacent Cron invocations without holding
    // a transaction open during external network requests.
    return this.state.storage.transaction(async (txn) => {
      const records = (await txn.get(LEDGER_KEY) || [])
        .filter((item) => item && typeof item.slot === "number");
      const existing = records.find((item) => item.slot === slot);
      if (existing) return { duplicate: true, record: existing };
      const outstanding = records
        .filter((item) => OUTSTANDING_STATES.has(item.state))
        .sort((a, b) => a.slot - b.slot)[0];
      if (outstanding) {
        const skipped = {
          slot,
          workflow: WORKFLOW,
          state: "skipped_overlap",
          createdAt: new Date().toISOString(),
          blockedBySlot: outstanding.slot,
          blockedByState: outstanding.state,
        };
        records.push(skipped);
        await txn.put(LEDGER_KEY, this.pruneLedger(records));
        return { duplicate: false, blocked: true, record: skipped };
      }
      const record = {
        slot,
        workflow: WORKFLOW,
        state: "dispatching",
        createdAt: new Date().toISOString(),
        dispatchAttempt: 1,
      };
      records.push(record);
      await txn.put(LEDGER_KEY, this.pruneLedger(records));
      return { duplicate: false, blocked: false, record };
    });
  }

  async updateRecord(slot, patch) {
    return this.state.storage.transaction(async (txn) => {
      const records = (await txn.get(LEDGER_KEY) || [])
        .filter((item) => item && typeof item.slot === "number");
      const record = records.find((item) => item.slot === slot);
      if (!record) return null;
      Object.assign(record, patch);
      await txn.put(LEDGER_KEY, this.pruneLedger(records));
      return record;
    });
  }

  async processSlot(record) {
    const slot = record.slot;
    let dispatchRequestStarted = false;
    try {
      const token = await githubInstallationToken(this.env);
      const activeRuns = await findActiveWorkflowRuns(token, this.env.GITHUB_REPOSITORY);
      if (activeRuns.length) {
        const active = activeRuns[0];
        const updated = await this.updateRecord(slot, {
          state: "running",
          runId: active.id,
          runUrl: active.html_url || null,
          externalRun: true,
          externalRunIds: activeRuns.map((run) => run.id).filter(Number.isSafeInteger),
          externalRunUrls: activeRuns.map((run) => run.html_url).filter((value) => typeof value === "string"),
          trackedRuns: activeRuns
            .filter((run) => Number.isSafeInteger(run.id))
            .map((run) => ({
              id: run.id,
              status: run.status || "unknown",
              conclusion: run.status === "completed" ? (run.conclusion || "unknown") : null,
              html_url: run.html_url || null,
            })),
          externalOverlapCheckedAt: new Date().toISOString(),
          runState: active.status,
        });
        const runStartError = await healthcheck(this.env, "/start", "run");
        if (runStartError) await this.updateRecord(slot, { runHealthcheckError: runStartError });
        return Response.json({ accepted: false, blockedByExternalRun: true, record: updated });
      }
      const path = `/repos/${this.env.GITHUB_REPOSITORY}/actions/workflows/archive-toobit-orderbook.yml/dispatches`;
      dispatchRequestStarted = true;
      const response = await githubRequest(path, token, {
        method: "POST",
        body: JSON.stringify({ ref: "main", return_run_details: true }),
        headers: { "Content-Type": "application/json" },
      });
      const classification = classifyDispatchResponse(response.status, response.headers);
      if (classification.kind === "retryable_rate_limit") {
        const retryAt = Date.now() + classification.retryAfterSeconds * 1000;
        const patch = {
          state: "retry_scheduled",
          retryAt,
          error: `http_${response.status}`,
        };
        const runHealthError = await healthcheck(this.env, "/fail", "run");
        if (runHealthError) patch.runHealthcheckError = runHealthError;
        const updated = await this.updateRecord(slot, patch);
        await this.state.storage.setAlarm(retryAt);
        return Response.json({ accepted: false, retryScheduled: true, record: updated });
      }
      if (!response.ok) {
        // An ambiguous response can mean GitHub accepted the dispatch before
        // the gateway failed. Persist it as unresolved so later slots cannot
        // dispatch a duplicate while the outcome is unknown.
        const patch = {
          state: classification.kind === "ambiguous_or_failed" ? "dispatch_unknown" : classification.kind,
          error: `http_${response.status}`,
        };
        const runHealthError = await healthcheck(this.env, "/fail", "run");
        if (runHealthError) patch.runHealthcheckError = runHealthError;
        const updated = await this.updateRecord(slot, patch);
        return Response.json({ accepted: false, record: updated }, { status: 502 });
      }
      const payload = await response.json().catch(() => ({}));
      const runId = payload.workflow_run_id || payload.run_id || payload.id;
      const patch = Number.isSafeInteger(runId) && runId > 0
        ? {
            runId,
            runUrl: payload.html_url || null,
            state: "dispatched",
            dispatchedAt: new Date().toISOString(),
          }
        : {
            state: "accepted_untracked",
            error: "dispatch_accepted_without_run_id",
          };
      if (!record.hadOutstandingRun) {
        const runStartError = await healthcheck(this.env, "/start", "run");
        if (runStartError) patch.runHealthcheckError = runStartError;
      }
      const updated = await this.updateRecord(slot, patch);
      return Response.json({
        accepted: true,
        tracked: Number.isSafeInteger(runId) && runId > 0,
        record: updated,
      }, { status: Number.isSafeInteger(runId) && runId > 0 ? 200 : 202 });
    } catch (error) {
      // Network failures are ambiguous: never retry a dispatch that may have reached GitHub.
      const patch = {
        // Token/JWT failures happen before the dispatch request is sent and
        // are known failures, not ambiguous delivery. Only a failure after
        // starting the dispatch request must fail closed as unknown.
        state: dispatchRequestStarted ? "dispatch_unknown" : "preflight_failed",
        error: String(error).slice(0, 240),
      };
      const runHealthError = await healthcheck(this.env, "/fail", "run");
      if (runHealthError) patch.runHealthcheckError = runHealthError;
      const updated = await this.updateRecord(slot, patch);
      return Response.json({ accepted: false, ambiguous: dispatchRequestStarted, record: updated }, { status: 502 });
    }
  }

  async pollOutstanding() {
    const snapshot = await this.readLedger();
    const pending = snapshot.filter((item) =>
      ["dispatched", "running"].includes(item.state)
      && (Number.isSafeInteger(item.runId)
        || (Array.isArray(item.externalRunIds) && item.externalRunIds.some(Number.isSafeInteger))),
    );
    if (pending.length) {
      const token = await githubInstallationToken(this.env);
      for (const record of pending) {
        // A pre-existing overlap can contain several independently running
        // Actions executions. Track every ID; the first one finishing must not
        // release the dispatch lock while another execution is still active.
        const runIds = [...new Set(
          (Array.isArray(record.externalRunIds) ? record.externalRunIds : [record.runId])
            .filter((id) => Number.isSafeInteger(id) && id > 0),
        )];
        const trackedRuns = new Map(
          (Array.isArray(record.trackedRuns) ? record.trackedRuns : [])
            .filter((item) => item && Number.isSafeInteger(item.id))
            .map((item) => [item.id, item]),
        );
        let pollError = null;
        for (const runId of runIds) {
          const response = await githubRequest(
            `/repos/${this.env.GITHUB_REPOSITORY}/actions/runs/${runId}`, token,
          );
          if (!response.ok) {
            // A transient 404/5xx must leave this ID unresolved and block new dispatches.
            trackedRuns.set(runId, {
              ...(trackedRuns.get(runId) || { id: runId }),
              pollState: "unknown",
              lastPollError: `http_${response.status}`,
            });
            pollError = `http_${response.status}`;
            continue;
          }
          const run = await response.json();
          if (!identifyWorkflow(run) || run.id !== runId) {
            trackedRuns.set(runId, {
              id: runId,
              pollState: "identity_mismatch",
              lastPollError: "workflow_identity_mismatch",
            });
            pollError = "workflow_identity_mismatch";
            continue;
          }
          trackedRuns.set(runId, {
            id: runId,
            status: run.status || "unknown",
            conclusion: run.status === "completed" ? (run.conclusion || "unknown") : null,
            html_url: run.html_url || trackedRuns.get(runId)?.html_url || null,
            polledAt: new Date().toISOString(),
          });
        }

        const allRuns = runIds.map((id) => trackedRuns.get(id) || { id, status: "unknown" });
        const allCompleted = allRuns.length > 0 && allRuns.every((item) => item.status === "completed");
        const anyFailure = allRuns.some((item) => item.status === "completed" && item.conclusion !== "success");
        const patch = {
          trackedRuns: allRuns,
          externalRunIds: runIds,
          lastPollError: pollError,
        };
        if (allCompleted) {
          patch.state = anyFailure ? "completed_failure" : "completed_success";
          patch.runState = "completed";
          patch.conclusion = anyFailure ? "failure" : "success";
          patch.completedAt = new Date().toISOString();
        } else {
          patch.state = "running";
          patch.runState = allRuns.some((item) => item.status === "in_progress") ? "in_progress" : "queued";
          // Preserve a diagnostic when at least one tracked run could not be verified.
          if (pollError) patch.lastPollError = pollError;
        }
        await this.updateRecord(record.slot, patch);
      }
    }

    const records = await this.readLedger();
    const outstanding = records.some((item) => OUTSTANDING_STATES.has(item.state));
    const latestRun = records
      .filter((item) => item.runId && ["completed_success", "completed_failure"].includes(item.state))
      .sort((a, b) => b.slot - a.slot)[0];
    if (!outstanding && latestRun && !latestRun.runHealthcheckAt) {
      const isSuccess = latestRun.state === "completed_success";
      const healthError = await healthcheck(this.env, isSuccess ? "" : "/fail", "run");
      const patch = healthError
        ? { runHealthcheckError: healthError }
        : { runHealthcheckAt: new Date().toISOString(), runHealthcheckError: null };
      await this.updateRecord(latestRun.slot, patch);
    }
  }

  async alarm() {
    // Durable Object alarms survive independently of Cron invocations. A retry
    // created in dispatch mode must not dispatch after rollback to shadow mode.
    const mode = String(this.env.DISPATCH_MODE || "shadow").trim().toLowerCase();
    if (mode !== "dispatch") {
      await this.state.storage.transaction(async (txn) => {
        const records = (await txn.get(LEDGER_KEY) || [])
          .filter((item) => item && typeof item.slot === "number");
        const record = records.find((item) =>
          ["retry_scheduled", "retry_dispatching"].includes(item.state)
        );
        if (!record) return;
        record.state = "retry_cancelled_mode_change";
        record.cancelledAt = new Date().toISOString();
        record.cancellationReason = "dispatch_mode_not_dispatch";
        await txn.put(LEDGER_KEY, this.pruneLedger(records));
      });
      return;
    }

    // Claim the one permitted retry atomically, then release the DO before I/O.
    const due = await this.state.storage.transaction(async (txn) => {
      const records = (await txn.get(LEDGER_KEY) || [])
        .filter((item) => item && typeof item.slot === "number");
      const record = records.find((item) => item.state === "retry_scheduled" && item.retryAt <= Date.now());
      if (!record) return null;
      record.state = "retry_dispatching";
      record.dispatchAttempt += 1;
      await txn.put(LEDGER_KEY, this.pruneLedger(records));
      return record;
    });
    if (!due) return;

    let patch;
    let retryDispatchRequestStarted = false;
    try {
      const token = await githubInstallationToken(this.env);
      const activeRuns = await findActiveWorkflowRuns(token, this.env.GITHUB_REPOSITORY);
      if (activeRuns.length) {
        const active = activeRuns[0];
        patch = {
          state: "running",
          runId: active.id,
          runUrl: active.html_url || null,
          externalRun: true,
          externalRunIds: activeRuns.map((run) => run.id).filter(Number.isSafeInteger),
          externalRunUrls: activeRuns.map((run) => run.html_url).filter((value) => typeof value === "string"),
          trackedRuns: activeRuns
            .filter((run) => Number.isSafeInteger(run.id))
            .map((run) => ({
              id: run.id,
              status: run.status || "unknown",
              conclusion: run.status === "completed" ? (run.conclusion || "unknown") : null,
              html_url: run.html_url || null,
            })),
          externalOverlapCheckedAt: new Date().toISOString(),
          runState: active.status,
        };
        const runStartError = await healthcheck(this.env, "/start", "run");
        if (runStartError) patch.runHealthcheckError = runStartError;
      } else {
        const path = `/repos/${this.env.GITHUB_REPOSITORY}/actions/workflows/archive-toobit-orderbook.yml/dispatches`;
        retryDispatchRequestStarted = true;
        const response = await githubRequest(path, token, {
        method: "POST",
        body: JSON.stringify({ ref: "main", return_run_details: true }),
        headers: { "Content-Type": "application/json" },
      });
        if (!response.ok) {
          const classification = classifyDispatchResponse(response.status, response.headers);
          // A 5xx or other ambiguous response may follow an accepted dispatch.
          // Keep the ledger fail-closed rather than allowing a duplicate slot.
          patch = {
            state: classification.kind === "ambiguous_or_failed" ? "retry_unknown" : "retry_failed",
            error: `http_${response.status}`,
          };
        } else {
          const payload = await response.json().catch(() => ({}));
          const runId = payload.workflow_run_id || payload.run_id || payload.id;
          patch = Number.isSafeInteger(runId) && runId > 0
            ? {
                state: "dispatched",
                runId,
                runUrl: payload.html_url || null,
                dispatchedAt: new Date().toISOString(),
              }
            : { state: "accepted_untracked", error: "retry_accepted_without_run_id" };
          if (!due.hadOutstandingRun) {
            const runStartError = await healthcheck(this.env, "/start", "run");
            if (runStartError) patch.runHealthcheckError = runStartError;
          }
        }
      }
    } catch (error) {
      patch = {
        state: retryDispatchRequestStarted ? "retry_unknown" : "retry_preflight_failed",
        error: String(error).slice(0, 240),
      };
    }

    if (["retry_failed", "retry_unknown", "retry_preflight_failed"].includes(patch.state)) {
      const runHealthError = await healthcheck(this.env, "/fail", "run");
      if (runHealthError) patch.runHealthcheckError = runHealthError;
    }
    await this.updateRecord(due.slot, patch);
  }
}

export default {
  async scheduled(event, env) {
    // This heartbeat represents the Cron invocation itself, not a successful
    // GitHub dispatch. It must also advance when a slot is blocked or duplicate.
    if (env.HEALTHCHECKS_WORKER_URL) await healthcheck(env, "/start", "worker");
    try {
      const mode = String(env.DISPATCH_MODE || "shadow").trim().toLowerCase();
      if (!String(env.HEALTHCHECKS_WORKER_URL || "").trim()) {
        throw new Error("missing_required_configuration:HEALTHCHECKS_WORKER_URL");
      }
      const id = env.ORDERBOOK_LEDGER.idFromName("toobit-orderbook-main-v1");
      const stub = env.ORDERBOOK_LEDGER.get(id);
      if (mode === "shadow") {
        // Safe default: record the expected UTC slot and heartbeat only.
        // No GitHub credentials, GitHub API calls, or archive dispatch occur.
        const shadowResponse = await stub.fetch("https://ledger/shadow", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ scheduledTime: event.scheduledTime }),
        });
        if (!shadowResponse.ok) throw new Error(`ledger_shadow_http_${shadowResponse.status}`);
      } else if (mode === "dispatch") {
        const required = [
          "GITHUB_APP_ID", "GITHUB_APP_INSTALLATION_ID", "GITHUB_APP_PRIVATE_KEY",
          "GITHUB_REPOSITORY", "HEALTHCHECKS_RUN_URL",
        ];
        const missing = required.filter((key) => !String(env[key] || "").trim());
        if (missing.length) throw new Error(`missing_required_configuration:${missing.join(",")}`);
        // Reconcile completed runs before claiming the next slot; otherwise a
        // run that completed between Cron ticks would cause a needless skipped slot.
        const pollResponse = await stub.fetch("https://ledger/poll", { method: "POST" });
        if (!pollResponse.ok) throw new Error(`ledger_poll_http_${pollResponse.status}`);
        const tickResponse = await stub.fetch("https://ledger/tick", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ scheduledTime: event.scheduledTime }),
        });
        if (!tickResponse.ok) throw new Error(`ledger_tick_http_${tickResponse.status}`);
      } else {
        throw new Error(`invalid_dispatch_mode:${mode}`);
      }
      await healthcheck(env, "", "worker");
    } catch (error) {
      if (env.HEALTHCHECKS_WORKER_URL) await healthcheck(env, "/fail", "worker");
      throw error;
    }
  },

  async fetch(request, env) {
    if (request.method !== "GET" || new URL(request.url).pathname !== "/health") {
      return new Response("not_found", { status: 404 });
    }
    const id = env.ORDERBOOK_LEDGER.idFromName("toobit-orderbook-main-v1");
    const response = await env.ORDERBOOK_LEDGER.get(id).fetch("https://ledger/health");
    if (!response.ok) return new Response("health_unavailable", { status: 503 });
    const snapshot = await response.json();
    const latest = snapshot.latest;
    // The public health endpoint exposes cadence/status only, never run URLs,
    // run IDs, API errors, or other detailed ledger fields.
    return Response.json({
      ok: snapshot.ok === true,
      workflow: WORKFLOW,
      records: Number(snapshot.records) || 0,
      latest: latest ? {
        slot: latest.slot,
        mode: latest.mode || "dispatch",
        state: latest.state,
        createdAt: latest.createdAt || null,
        dispatchedAt: latest.dispatchedAt || null,
        completedAt: latest.completedAt || null,
      } : null,
    });
  },
};
