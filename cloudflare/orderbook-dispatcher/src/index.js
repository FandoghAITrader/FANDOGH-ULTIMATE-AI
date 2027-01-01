const API = "https://api.github.com";
const WORKFLOW = ".github/workflows/archive-toobit-orderbook.yml";
const FIVE_MINUTES = 5 * 60 * 1000;
const LEDGER_KEY = "dispatch-ledger-v1";

function base64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function pemToBytes(pem) {
  const clean = pem.replace(/-----BEGIN PRIVATE KEY-----|-----END PRIVATE KEY-----|\s/g, "");
  const binary = atob(clean);
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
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
  const jwt = await signJwt(env.GITHUB_APP_ID, env.GITHUB_APP_PRIVATE_KEY);
  const response = await fetch(`${API}/app/installations/${env.GITHUB_APP_INSTALLATION_ID}/access_tokens`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${jwt}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "fandogh-timer",
    },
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
      const ledger = await this.state.storage.get(LEDGER_KEY) || [];
      return Response.json({
        ok: true,
        workflow: WORKFLOW,
        records: ledger.length,
        latest: ledger.at(-1) || null,
      });
    }
    if (request.method === "POST" && url.pathname === "/poll") {
      return this.state.blockConcurrencyWhile(async () => {
        await this.pollOutstanding();
        return Response.json({ ok: true });
      });
    }
    if (request.method !== "POST" || url.pathname !== "/tick") {
      return new Response("not_found", { status: 404 });
    }
    const body = await request.json().catch(() => ({}));
    const scheduledTime = Number(body.scheduledTime);
    const slot = utcSlot(scheduledTime);
    return this.state.blockConcurrencyWhile(async () => this.processSlot(slot));
  }

  async readLedger() {
    return (await this.state.storage.get(LEDGER_KEY) || []).filter((item) => item && typeof item.slot === "number");
  }

  async writeLedger(records) {
    const cutoff = Date.now() - 3 * 24 * 60 * 60 * 1000;
    await this.state.storage.put(LEDGER_KEY, records.filter((item) => item.slot >= cutoff).slice(-1000));
  }

  async processSlot(slot) {
    const records = await this.readLedger();
    const existing = records.find((item) => item.slot === slot);
    if (existing) return Response.json({ duplicate: true, record: existing });
    const hadOutstandingRun = records.some((item) =>
      ["dispatching", "dispatched", "running", "retry_scheduled", "retry_dispatching"].includes(item.state)
    );

    const record = {
      hadOutstandingRun,
      slot,
      workflow: WORKFLOW,
      state: "dispatching",
      createdAt: new Date().toISOString(),
      dispatchAttempt: 1,
    };
    records.push(record);
    await this.writeLedger(records);

    try {
      const token = await githubInstallationToken(this.env);
      const path = `/repos/${this.env.GITHUB_REPOSITORY}/actions/workflows/archive-toobit-orderbook.yml/dispatches?return_run_details=true`;
      const response = await githubRequest(path, token, {
        method: "POST",
        body: JSON.stringify({ ref: "main" }),
        headers: { "Content-Type": "application/json" },
      });
      const classification = classifyDispatchResponse(response.status, response.headers);
      if (classification.kind === "retryable_rate_limit") {
        record.state = "retry_scheduled";
        record.retryAt = Date.now() + classification.retryAfterSeconds * 1000;
        record.error = `http_${response.status}`;
        const workerHealthError = await healthcheck(this.env, "/fail", "worker");
        if (workerHealthError) record.healthcheckError = workerHealthError;
        const runHealthError = await healthcheck(this.env, "/fail", "run");
        if (runHealthError) record.runHealthcheckError = runHealthError;
        await this.writeLedger(records);
        await this.state.storage.setAlarm(record.retryAt);
        return Response.json({ accepted: false, retryScheduled: true, record });
      }
      if (!response.ok) {
        record.state = classification.kind;
        record.error = `http_${response.status}`;
        await this.writeLedger(records);
        const failHealthError = await healthcheck(this.env, "/fail", "worker");
        if (failHealthError) record.healthcheckError = failHealthError;
        const runFailHealthError = await healthcheck(this.env, "/fail", "run");
        if (runFailHealthError) record.runHealthcheckError = runFailHealthError;
        return Response.json({ accepted: false, record }, { status: 502 });
      }
      const payload = await response.json().catch(() => ({}));
      const runId = payload.workflow_run_id || payload.run_id || payload.id;
      if (!Number.isSafeInteger(runId) || runId <= 0) {
        record.state = "accepted_untracked";
        record.error = "dispatch_accepted_without_run_id";
        await this.writeLedger(records);
        return Response.json({ accepted: true, tracked: false, record }, { status: 202 });
      }
      record.runId = runId;
      record.runUrl = payload.html_url || null;
      record.state = "dispatched";
      record.dispatchedAt = new Date().toISOString();
      const workerHealthError = await healthcheck(this.env, "", "worker");
      if (workerHealthError) record.healthcheckError = workerHealthError;
      if (!hadOutstandingRun) {
        const runStartError = await healthcheck(this.env, "/start", "run");
        if (runStartError) record.runHealthcheckError = runStartError;
      }
      await this.writeLedger(records);
      return Response.json({ accepted: true, tracked: true, record });
    } catch (error) {
      // Network failures are ambiguous: never retry a dispatch that may have reached GitHub.
      record.state = "dispatch_unknown";
      record.error = String(error).slice(0, 240);
      await this.writeLedger(records);
      const workerHealthError = await healthcheck(this.env, "/fail", "worker");
      if (workerHealthError) record.healthcheckError = workerHealthError;
      const runHealthError = await healthcheck(this.env, "/fail", "run");
      if (runHealthError) record.runHealthcheckError = runHealthError;
      return Response.json({ accepted: false, ambiguous: true, record }, { status: 502 });
    }
  }

  async pollOutstanding() {
    const records = await this.readLedger();
    const pending = records.filter((item) => item.runId && ["dispatched", "running"].includes(item.state));
    if (!pending.length) return;
    const token = await githubInstallationToken(this.env);
    for (const record of pending) {
      const response = await githubRequest(
        `/repos/${this.env.GITHUB_REPOSITORY}/actions/runs/${record.runId}`, token,
      );
      if (!response.ok) {
        // GitHub may briefly return 404 before the new run becomes visible.
        // Keep it pollable; do not convert temporary visibility lag into success.
        record.lastPollError = `http_${response.status}`;
        continue;
      }
      const run = await response.json();
      if (!identifyWorkflow(run)) {
        record.state = "workflow_identity_mismatch";
        continue;
      }
      record.runState = run.status;
      if (run.status === "completed") {
        record.state = run.conclusion === "success" ? "completed_success" : "completed_failure";
        record.conclusion = run.conclusion;
        record.completedAt = new Date().toISOString();
      } else {
        record.state = "running";
      }
    }
    await this.writeLedger(records);
    const outstanding = records.some((item) =>
      ["dispatching", "dispatched", "running", "retry_scheduled", "retry_dispatching"].includes(item.state)
    );
    const latest = records.reduce((current, item) => !current || item.slot > current.slot ? item : current, null);
    if (!outstanding && latest?.state === "completed_success") {
      const healthError = await healthcheck(this.env, "", "run");
      if (healthError) latest.runHealthcheckError = healthError;
    } else if (latest && ["completed_failure", "workflow_identity_mismatch", "permission_denied", "invalid_dispatch", "ambiguous_or_failed", "dispatch_unknown", "retry_failed", "retry_unknown"].includes(latest.state)) {
      const healthError = await healthcheck(this.env, "/fail", "run");
      if (healthError) latest.runHealthcheckError = healthError;
    }
    await this.writeLedger(records);
  }

  async alarm() {
    return this.state.blockConcurrencyWhile(async () => {
    const records = await this.readLedger();
    const due = records.find((item) => item.state === "retry_scheduled" && item.retryAt <= Date.now());
    if (!due) return;
    // Explicit 429/rate-limit responses mean GitHub rejected the request, so one
    // bounded retry is safe. Ambiguous network/5xx outcomes are never retried.
    due.state = "retry_dispatching";
    due.dispatchAttempt += 1;
    await this.writeLedger(records);
    try {
      const token = await githubInstallationToken(this.env);
      const path = `/repos/${this.env.GITHUB_REPOSITORY}/actions/workflows/archive-toobit-orderbook.yml/dispatches?return_run_details=true`;
      const response = await githubRequest(path, token, {
        method: "POST",
        body: JSON.stringify({ ref: "main" }),
        headers: { "Content-Type": "application/json" },
      });
      if (!response.ok) {
        due.state = "retry_failed";
        due.error = `http_${response.status}`;
      } else {
        const payload = await response.json().catch(() => ({}));
        const runId = payload.workflow_run_id || payload.run_id || payload.id;
        due.state = Number.isSafeInteger(runId) ? "dispatched" : "accepted_untracked";
        if (Number.isSafeInteger(runId)) {
          due.runId = runId;
          due.runUrl = payload.html_url || null;
          due.dispatchedAt = new Date().toISOString();
        }
        const workerHealthError = await healthcheck(this.env, "", "worker");
        if (workerHealthError) due.healthcheckError = workerHealthError;
        if (!due.hadOutstandingRun) {
          const runStartError = await healthcheck(this.env, "/start", "run");
          if (runStartError) due.runHealthcheckError = runStartError;
        }
      }
    } catch (error) {
      due.state = "retry_unknown";
      due.error = String(error).slice(0, 240);
    }
    await this.writeLedger(records);
    if (["retry_failed", "retry_unknown"].includes(due.state)) {
      const healthError = await healthcheck(this.env, "/fail", "worker");
      if (healthError) due.healthcheckError = healthError;
      const runHealthError = await healthcheck(this.env, "/fail", "run");
      if (runHealthError) due.runHealthcheckError = runHealthError;
      await this.writeLedger(records);
    }
    });
  }
}


export default {
  async scheduled(event, env) {
    const id = env.ORDERBOOK_LEDGER.idFromName("toobit-orderbook-main-v1");
    const stub = env.ORDERBOOK_LEDGER.get(id);
    const tickResponse = await stub.fetch("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: event.scheduledTime }),
    });
    if (!tickResponse.ok) throw new Error(`ledger_tick_http_${tickResponse.status}`);
    const pollResponse = await stub.fetch("https://ledger/poll", { method: "POST" });
    if (!pollResponse.ok) throw new Error(`ledger_poll_http_${pollResponse.status}`);
  },

  async fetch(request, env) {
    if (new URL(request.url).pathname !== "/health") return new Response("not_found", { status: 404 });
    const id = env.ORDERBOOK_LEDGER.idFromName("toobit-orderbook-main-v1");
    return env.ORDERBOOK_LEDGER.get(id).fetch("https://ledger/health");
  },
};
