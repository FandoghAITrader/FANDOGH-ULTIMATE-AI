import test from "node:test";
import assert from "node:assert/strict";
import { generateKeyPairSync } from "node:crypto";
import worker, { OrderbookDispatchLedger, classifyDispatchResponse, identifyWorkflow, utcSlot } from "../src/index.js";

test("UTC slot is stable within a five-minute interval", () => {
  assert.equal(utcSlot(Date.parse("2027-01-01T00:04:59.999Z")), Date.parse("2027-01-01T00:00:00Z"));
  assert.equal(utcSlot(Date.parse("2027-01-01T00:05:00.000Z")), Date.parse("2027-01-01T00:05:00Z"));
});

test("invalid schedule time fails closed", () => {
  assert.throws(() => utcSlot(Number.NaN), /invalid_schedule_time/);
});

test("dispatch classifies accepted responses", () => {
  assert.equal(classifyDispatchResponse(200).kind, "accepted");
  assert.equal(classifyDispatchResponse(204).kind, "accepted");
});

test("429 and rate-limit 403 are retryable with bounded delay", () => {
  const headers = new Headers({ "retry-after": "3600" });
  assert.deepEqual(classifyDispatchResponse(429, headers), { kind: "retryable_rate_limit", retryAfterSeconds: 900 });
  assert.equal(classifyDispatchResponse(403, new Headers({ "x-ratelimit-remaining": "0" })).kind, "retryable_rate_limit");
  const now = Date.parse("2027-01-01T00:00:00Z");
  const httpDate = new Date(now + 120000).toUTCString();
  assert.deepEqual(
    classifyDispatchResponse(429, new Headers({ "retry-after": httpDate }), now),
    { kind: "retryable_rate_limit", retryAfterSeconds: 120 },
  );
});

test("permission and workflow validation failures are not retried", () => {
  assert.equal(classifyDispatchResponse(403).kind, "permission_denied");
  assert.equal(classifyDispatchResponse(422).kind, "invalid_dispatch");
  assert.equal(classifyDispatchResponse(503).kind, "ambiguous_or_failed");
});

test("workflow identity uses path, not display name", () => {
  const path = ".github/workflows/archive-toobit-orderbook.yml@main";
  for (const name of ["", "Unexpected display label", "Archive / 🧪", "Toobit Perpetual Order Book Archive"]) {
    assert.equal(identifyWorkflow({ name, path }), true);
  }
  assert.equal(identifyWorkflow({ name: "Toobit Perpetual Order Book Archive", path: ".github/workflows/other.yml@main" }), false);
  assert.equal(identifyWorkflow({ name: "Toobit Perpetual Order Book Archive" }), false);
});

function fakeState() {
  const values = new Map();
  return {
    storage: {
      get: async (key) => values.get(key),
      put: async (key, value) => values.set(key, structuredClone(value)),
      setAlarm: async (timestamp) => values.set("alarm", timestamp),
      getAlarm: async () => values.get("alarm") || null,
      transaction: async (callback) => callback({
        get: async (key) => values.get(key),
        put: async (key, value) => values.set(key, structuredClone(value)),
      }),
    },
    blockConcurrencyWhile: async (callback) => callback(),
  };
}

function testEnv(privateKey) {
  return {
    GITHUB_APP_ID: "123",
    GITHUB_APP_INSTALLATION_ID: "456",
    GITHUB_APP_PRIVATE_KEY: privateKey,
    GITHUB_REPOSITORY: "FandoghAITrader/FANDOGH-ULTIMATE-AI",
    HEALTHCHECKS_WORKER_URL: "https://hc.example/worker-check-id",
    HEALTHCHECKS_RUN_URL: "https://hc.example/run-check-id",
    DISPATCH_MODE: "dispatch",
  };
}
test("same UTC slot dispatches at most once and run completion is persisted", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const env = testEnv(privateKey);
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      return Response.json({ workflow_run_id: 987, html_url: "https://github.com/example/run/987" });
    }
    if (url.endsWith("/actions/runs/987")) {
      return Response.json({
        id: 987, name: "Arbitrary display name",
        path: ".github/workflows/archive-toobit-orderbook.yml@main",
        status: "completed", conclusion: "success",
      });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, env);
    const scheduledTime = Date.parse("2027-01-01T00:05:00Z");
    const request = () => new Request("https://ledger/tick", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime }),
    });
    const first = await ledger.fetch(request());
    assert.equal(first.status, 200, JSON.stringify(await first.clone().json()));
    const second = await ledger.fetch(request());
    assert.equal((await second.json()).duplicate, true);
    assert.equal(calls.filter((call) => call.url.includes("/dispatches?")).length, 1);

    const polled = await ledger.fetch(new Request("https://ledger/poll", { method: "POST" }));
    assert.equal(polled.status, 200);
    await ledger.fetch(new Request("https://ledger/poll", { method: "POST" }));
    assert.equal(calls.filter((call) => call.url === "https://hc.example/run-check-id/start").length, 1);
    assert.equal(calls.filter((call) => call.url === "https://hc.example/run-check-id").length, 1);
    const health = await ledger.fetch(new Request("https://ledger/health"));
    const snapshot = await health.json();
    assert.equal(snapshot.latest.runId, 987);
    assert.equal(snapshot.latest.state, "completed_success");
    assert.equal(snapshot.latest.conclusion, "success");
    assert.equal(calls.filter((call) => call.url.endsWith("/actions/runs/987")).length, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("workflow dispatch does not send undeclared inputs", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      return Response.json({ workflow_run_id: 988 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T00:10:00Z") }),
    }));
    const dispatch = calls.find((call) => call.url.includes("/dispatches?"));
    assert.deepEqual(JSON.parse(dispatch.init.body), { ref: "main" });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Healthchecks outage never prevents the GitHub workflow dispatch", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.startsWith("https://hc.example/")) return new Response("monitor unavailable", { status: 503 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) return Response.json({ workflow_run_id: 989 });
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T00:15:00Z") }),
    }));
    assert.equal(response.status, 200);
    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.state, "dispatched");
    assert.equal(snapshot.latest.healthcheckError, undefined);
    assert.match(snapshot.latest.runHealthcheckError, /healthcheck_http_503/);
    assert.equal(calls.filter((call) => call.url.includes("/dispatches?")).length, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("an explicit 429 is retried once by the Durable Object alarm", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const calls = [];
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    calls.push({ url, init });
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      if (dispatchCount === 1) return new Response("rate limited", { status: 429, headers: { "Retry-After": "1" } });
      return Response.json({ workflow_run_id: 990 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T00:20:00Z") }),
    }));
    assert.equal(response.status, 200);
    const queued = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(queued.latest.state, "retry_scheduled");
    const retryAt = await state.storage.getAlarm();
    assert.ok(retryAt);
    const originalNow = Date.now;
    Date.now = () => Math.max(originalNow(), retryAt + 1);
    try {
      await ledger.alarm();
      const retried = await (await ledger.fetch(new Request("https://ledger/health"))).json();
      assert.equal(retried.latest.state, "dispatched");
      assert.equal(retried.latest.runId, 990);
      assert.equal(dispatchCount, 2);
      await ledger.alarm();
      assert.equal(dispatchCount, 2);
    } finally {
      Date.now = originalNow;
    }
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("a new slot is blocked while a previous run is unresolved", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return Response.json({ workflow_run_id: 991 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const tick = (time) => new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: time }),
    });
    const first = await ledger.fetch(tick(Date.parse("2027-01-01T00:00:00Z")));
    assert.equal(first.status, 200);
    const second = await ledger.fetch(tick(Date.parse("2027-01-01T00:05:00Z")));
    const blocked = await second.json();
    assert.equal(blocked.dispatched, false);
    assert.equal(blocked.blockedByOutstandingRun, true);
    assert.equal(blocked.record.state, "skipped_overlap");
    assert.equal(blocked.record.blockedBySlot, Date.parse("2027-01-01T00:00:00Z"));
    assert.equal(dispatchCount, 1);
    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.records, 2);
    assert.equal(snapshot.latest.state, "skipped_overlap");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("GitHub App PKCS1 RSA private keys can sign installation JWTs", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs1", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const originalFetch = globalThis.fetch;
  let tokenScope;
  globalThis.fetch = async (input, init = {}) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) {
      tokenScope = JSON.parse(init.body);
      return Response.json({ token: "installation-token" });
    }
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) return Response.json({ workflow_run_id: 992 });
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T00:25:00Z") }),
    }));
    assert.equal(response.status, 200);
    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.runId, 992);
    assert.equal(snapshot.latest.state, "dispatched");
    assert.deepEqual(tokenScope, { repositories: ["FANDOGH-ULTIMATE-AI"] });
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("stale unresolved dispatch records are retained and keep the scheduler fail-closed", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const staleSlot = Date.now() - 4 * 24 * 60 * 60 * 1000;
  await state.storage.put("dispatch-ledger-v1", [{
    slot: staleSlot,
    workflow: ".github/workflows/archive-toobit-orderbook.yml",
    state: "dispatch_unknown",
  }]);
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new Error("dispatch_must_not_be_attempted");
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.now() }),
    }));
    const result = await response.json();
    assert.equal(result.blockedByOutstandingRun, true);
    assert.equal(result.record.state, "skipped_overlap");
    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.ok(snapshot.records >= 2);
    assert.equal(snapshot.latest.state, "skipped_overlap");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("scheduled handler polls before claiming a slot and heartbeats every invocation", async () => {
  const calls = [];
  const stub = {
    fetch: async (url) => {
      calls.push(url);
      return new Response("ok", { status: 200 });
    },
  };
  const env = {
    DISPATCH_MODE: "dispatch",
    ORDERBOOK_LEDGER: {
      idFromName: (name) => {
        assert.equal(name, "toobit-orderbook-main-v1");
        return "ledger-id";
      },
      get: (id) => {
        assert.equal(id, "ledger-id");
        return stub;
      },
    },
    HEALTHCHECKS_WORKER_URL: "https://hc.example/worker-check-id",
    GITHUB_APP_ID: "123",
    GITHUB_APP_INSTALLATION_ID: "456",
    GITHUB_APP_PRIVATE_KEY: "test-key-not-used",
    GITHUB_REPOSITORY: "FandoghAITrader/FANDOGH-ULTIMATE-AI",
    HEALTHCHECKS_RUN_URL: "https://hc.example/run-check-id",
  };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    return new Response("ok", { status: 200 });
  };
  try {
    await worker.scheduled({ scheduledTime: Date.parse("2027-01-01T00:30:00Z") }, env);
    assert.deepEqual(calls, [
      "https://hc.example/worker-check-id/start",
      "https://ledger/poll",
      "https://ledger/tick",
      "https://hc.example/worker-check-id",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("scheduled handler sends a failure heartbeat when ledger processing fails", async () => {
  const calls = [];
  const env = {
    DISPATCH_MODE: "dispatch",
    ORDERBOOK_LEDGER: {
      idFromName: () => "ledger-id",
      get: () => ({
        fetch: async (url) => {
          calls.push(url);
          return new Response("failed", { status: url.endsWith("/poll") ? 503 : 200 });
        },
      }),
    },
    HEALTHCHECKS_WORKER_URL: "https://hc.example/worker-check-id",
    GITHUB_APP_ID: "123",
    GITHUB_APP_INSTALLATION_ID: "456",
    GITHUB_APP_PRIVATE_KEY: "test-key-not-used",
    GITHUB_REPOSITORY: "FandoghAITrader/FANDOGH-ULTIMATE-AI",
    HEALTHCHECKS_RUN_URL: "https://hc.example/run-check-id",
  };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    return new Response("ok", { status: 200 });
  };
  try {
    await assert.rejects(
      worker.scheduled({ scheduledTime: Date.parse("2027-01-01T00:35:00Z") }, env),
      /ledger_poll_http_503/,
    );
    assert.deepEqual(calls, [
      "https://hc.example/worker-check-id/start",
      "https://ledger/poll",
      "https://hc.example/worker-check-id/fail",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("known GitHub App authentication failure does not become an ambiguous stuck dispatch", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let tokenAttempts = 0;
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) {
      tokenAttempts += 1;
      if (tokenAttempts === 1) return new Response("unauthorized", { status: 401 });
      return Response.json({ token: "installation-token" });
    }
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return Response.json({ workflow_run_id: 993 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const tick = (time) => new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: time }),
    });
    const first = await ledger.fetch(tick(Date.parse("2027-01-01T00:40:00Z")));
    assert.equal(first.status, 502);
    const firstBody = await first.json();
    assert.equal(firstBody.ambiguous, false);
    const firstSnapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(firstSnapshot.latest.state, "preflight_failed");
    const second = await ledger.fetch(tick(Date.parse("2027-01-01T00:45:00Z")));
    assert.equal(second.status, 200);
    const secondSnapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(secondSnapshot.latest.state, "dispatched");
    assert.equal(dispatchCount, 1);
    assert.equal(tokenAttempts, 2);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("scheduled handler refuses to dispatch when required monitoring secrets are missing", async () => {
  const calls = [];
  const env = {
    DISPATCH_MODE: "dispatch",
    GITHUB_APP_ID: "123",
    GITHUB_APP_INSTALLATION_ID: "456",
    GITHUB_APP_PRIVATE_KEY: "not-used-in-this-test",
    GITHUB_REPOSITORY: "FandoghAITrader/FANDOGH-ULTIMATE-AI",
    HEALTHCHECKS_WORKER_URL: "https://hc.example/worker-check-id",
    // HEALTHCHECKS_RUN_URL deliberately absent.
    ORDERBOOK_LEDGER: {
      idFromName: () => "ledger-id",
      get: () => ({
        fetch: async (url) => {
          calls.push(url);
          return new Response("should not be called", { status: 200 });
        },
      }),
    },
  };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    return new Response("ok", { status: 200 });
  };
  try {
    await assert.rejects(
      worker.scheduled({ scheduledTime: Date.parse("2027-01-01T00:50:00Z") }, env),
      /missing_required_configuration:HEALTHCHECKS_RUN_URL/,
    );
    assert.deepEqual(calls, [
      "https://hc.example/worker-check-id/start",
      "https://hc.example/worker-check-id/fail",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("active manual or push workflow runs block a new Worker dispatch", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let activeLookupCount = 0;
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) {
      activeLookupCount += 1;
      if (activeLookupCount === 1) {
        return Response.json({
          workflow_runs: [{
            id: 7001,
            name: "Arbitrary push workflow name",
            path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
            head_branch: "main",
            event: "push",
            status: "in_progress",
            html_url: "https://github.com/example/run/7001",
          }],
        });
      }
      return Response.json({ workflow_runs: [] });
    }
    if (url.endsWith("/actions/runs/7001")) {
      return Response.json({
        id: 7001,
        path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
        status: "completed",
        conclusion: "success",
      });
    }
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return Response.json({ workflow_run_id: 7002 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const tick = (time) => new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: time }),
    });
    const first = await ledger.fetch(tick(Date.parse("2027-01-01T00:55:00Z")));
    const firstResult = await first.json();
    assert.equal(firstResult.blockedByExternalRun, true, JSON.stringify(firstResult));
    assert.equal(firstResult.record.state, "running");
    assert.equal(firstResult.record.runId, 7001);
    assert.deepEqual(firstResult.record.externalRunIds, [7001]);
    assert.equal(dispatchCount, 0);
    const second = await ledger.fetch(tick(Date.parse("2027-01-01T01:00:00Z")));
    const blockedByTrackedRun = await second.json();
    assert.equal(blockedByTrackedRun.blockedByOutstandingRun, true);
    assert.equal(dispatchCount, 0);
    await ledger.fetch(new Request("https://ledger/poll", { method: "POST" }));
    const third = await ledger.fetch(tick(Date.parse("2027-01-01T01:05:00Z")));
    assert.equal(third.status, 200);
    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.state, "dispatched");
    assert.equal(snapshot.latest.runId, 7002);
    assert.equal(dispatchCount, 1);
    assert.equal(activeLookupCount, 2); // one active-run lookup on first and third slots
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("ambiguous 5xx on the one permitted retry remains fail-closed", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return dispatchCount === 1
        ? new Response("rate limited", { status: 429, headers: { "retry-after": "1" } })
        : new Response("upstream error", { status: 503 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const tick = (time) => new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: time }),
    });
    const first = await ledger.fetch(tick(Date.parse("2027-01-01T01:10:00Z")));
    assert.equal((await first.json()).retryScheduled, true);
    const rows = await state.storage.get("dispatch-ledger-v1");
    rows[0].retryAt = Date.now() - 1;
    await state.storage.put("dispatch-ledger-v1", rows);

    await ledger.alarm();
    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.state, "retry_unknown");
    const next = await ledger.fetch(tick(Date.parse("2027-01-01T01:15:00Z")));
    const nextResult = await next.json();
    assert.equal(nextResult.blockedByOutstandingRun, true);
    assert.equal(dispatchCount, 2);
  } finally {
    globalThis.fetch = originalFetch;
  }
});



test("pending rate-limit retry is cancelled when dispatcher returns to shadow mode", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const env = testEnv(privateKey);
  let dispatchCount = 0;
  let tokenCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) {
      tokenCount += 1;
      return Response.json({ token: "installation-token" });
    }
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) {
      return Response.json({ workflow_runs: [] });
    }
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return new Response("rate limited", { status: 429, headers: { "retry-after": "60" } });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, env);
    const first = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T01:12:00Z") }),
    }));
    assert.equal((await first.json()).retryScheduled, true);
    assert.equal(dispatchCount, 1);

    // Simulate rollback/disablement before the independently scheduled DO alarm fires.
    env.DISPATCH_MODE = "shadow";
    await ledger.alarm();

    const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.state, "retry_cancelled_mode_change");
    assert.equal(snapshot.latest.cancellationReason, "dispatch_mode_not_dispatch");
    assert.equal(dispatchCount, 1);
    assert.equal(tokenCount, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("shadow ledger records UTC slots without dispatching and deduplicates repeats", async () => {
  const state = fakeState();
  const ledger = new OrderbookDispatchLedger(state, {});
  const makeRequest = (time) => new Request("https://ledger/shadow", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scheduledTime: time }),
  });
  const first = await (await ledger.fetch(makeRequest(Date.parse("2027-01-01T02:00:00Z")))).json();
  assert.equal(first.mode, "shadow");
  assert.equal(first.record.state, "shadow_observed");
  assert.equal(first.duplicate, false);
  const duplicate = await (await ledger.fetch(makeRequest(Date.parse("2027-01-01T02:04:59Z")))).json();
  assert.equal(duplicate.duplicate, true);
  assert.equal(duplicate.record.state, "shadow_observed");
  const snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
  assert.equal(snapshot.records, 1);
});

test("scheduled handler defaults to safe shadow mode without GitHub credentials", async () => {
  const calls = [];
  const stub = {
    fetch: async (url, options) => {
      calls.push({ url, options });
      if (String(url).endsWith("/shadow")) return Response.json({ mode: "shadow" });
      throw new Error("shadow_mode_must_not_poll_or_dispatch");
    },
  };
  const env = {
    HEALTHCHECKS_WORKER_URL: "https://hc.example/worker-check-id",
    ORDERBOOK_LEDGER: {
      idFromName: (name) => {
        assert.equal(name, "toobit-orderbook-main-v1");
        return "ledger-id";
      },
      get: () => stub,
    },
  };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    calls.push({ url });
    return new Response("ok", { status: 200 });
  };
  try {
    await worker.scheduled({ scheduledTime: Date.parse("2027-01-01T02:05:00Z") }, env);
    assert.deepEqual(calls.map((item) => item.url), [
      "https://hc.example/worker-check-id/start",
      "https://ledger/shadow",
      "https://hc.example/worker-check-id",
    ]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("GitHub App token creation rejects repositories outside the hard-coded allowlist", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  const env = testEnv(privateKey);
  env.GITHUB_REPOSITORY = "some-other-owner/some-other-repo";
  const originalFetch = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (input) => {
    const url = String(input);
    calls.push(url);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    throw new Error("GitHub API must not be called for a non-allowlisted repository");
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, env);
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T00:27:00Z") }),
    }));
    assert.equal(response.status, 502);
    const body = await response.json();
    assert.equal(body.ambiguous, false);
    assert.match(body.record.error, /repository_not_allowlisted/);
    assert.equal(body.record.state, "preflight_failed");
    assert.equal(calls.some((url) => url.startsWith("https://api.github.com/")), false);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("public health endpoint returns only a sanitized cadence summary", async () => {
  const internal = {
    ok: true,
    workflow: ".github/workflows/archive-toobit-orderbook.yml",
    records: 1,
    latest: {
      slot: Date.parse("2027-01-01T00:30:00Z"),
      mode: "dispatch",
      state: "completed_success",
      createdAt: "2027-01-01T00:30:01.000Z",
      runId: 12345,
      runUrl: "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/12345",
      error: "private-internal-diagnostic",
      completedAt: "2027-01-01T00:31:00.000Z",
    },
  };
  const env = {
    ORDERBOOK_LEDGER: {
      idFromName: (name) => {
        assert.equal(name, "toobit-orderbook-main-v1");
        return "ledger-id";
      },
      get: () => ({
        fetch: async (url) => {
          assert.equal(url, "https://ledger/health");
          return Response.json(internal);
        },
      }),
    },
  };
  const response = await worker.fetch(new Request("https://worker.example/health"), env);
  assert.equal(response.status, 200);
  const body = await response.json();
  assert.equal(body.ok, true);
  assert.equal(body.latest.state, "completed_success");
  assert.equal(body.latest.runId, undefined);
  assert.equal(body.latest.runUrl, undefined);
  assert.equal(body.latest.error, undefined);
  assert.equal((await worker.fetch(new Request("https://worker.example/health", { method: "POST" }), env)).status, 404);
});



test("ambiguous initial 5xx dispatch remains outstanding and blocks later slots", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) return Response.json({ workflow_runs: [] });
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return new Response("gateway timeout", { status: 503 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const tick = (time) => new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: time }),
    });
    const first = await ledger.fetch(tick(Date.parse("2027-01-01T03:00:00Z")));
    const firstResult = await first.json();
    assert.equal(first.status, 502);
    assert.equal(firstResult.record.state, "dispatch_unknown");
    const second = await ledger.fetch(tick(Date.parse("2027-01-01T03:05:00Z")));
    const secondResult = await second.json();
    assert.equal(secondResult.blockedByOutstandingRun, true);
    assert.equal(secondResult.record.blockedByState, "dispatch_unknown");
    assert.equal(dispatchCount, 1);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("all overlapping active workflow runs stay locked until every run completes", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let activeLookupCount = 0;
  let dispatchCount = 0;
  const pollCounts = new Map();
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) {
      activeLookupCount += 1;
      if (activeLookupCount === 1) {
        return Response.json({ workflow_runs: [
          {
            id: 7101,
            name: "Unexpected first display name",
            path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
            head_branch: "main",
            event: "push",
            status: "in_progress",
            html_url: "https://github.com/example/run/7101",
          },
          {
            id: 7102,
            name: "Unexpected second display name",
            path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
            head_branch: "main",
            event: "workflow_dispatch",
            status: "queued",
            html_url: "https://github.com/example/run/7102",
          },
        ] });
      }
      return Response.json({ workflow_runs: [] });
    }
    const match = url.match(/\/actions\/runs\/(7101|7102)$/);
    if (match) {
      const id = Number(match[1]);
      const count = (pollCounts.get(id) || 0) + 1;
      pollCounts.set(id, count);
      const completed = id === 7101 || count >= 2;
      return Response.json({
        id,
        path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
        status: completed ? "completed" : "in_progress",
        conclusion: completed ? (id === 7101 ? "success" : "failure") : null,
        html_url: `https://github.com/example/run/${id}`,
      });
    }
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return Response.json({ workflow_run_id: 7103 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const tick = (time) => new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: time }),
    });
    const first = await ledger.fetch(tick(Date.parse("2027-01-01T04:00:00Z")));
    const firstResult = await first.json();
    assert.equal(firstResult.blockedByExternalRun, true);
    assert.deepEqual(firstResult.record.externalRunIds, [7101, 7102]);
    assert.deepEqual(firstResult.record.trackedRuns.map((run) => run.id), [7101, 7102]);
    assert.equal(dispatchCount, 0);

    await ledger.fetch(new Request("https://ledger/poll", { method: "POST" }));
    let snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.state, "running");
    assert.equal(snapshot.latest.trackedRuns.find((run) => run.id === 7101).status, "completed");
    assert.equal(snapshot.latest.trackedRuns.find((run) => run.id === 7102).status, "in_progress");

    const blocked = await ledger.fetch(tick(Date.parse("2027-01-01T04:05:00Z")));
    assert.equal((await blocked.json()).blockedByOutstandingRun, true);
    assert.equal(dispatchCount, 0);

    await ledger.fetch(new Request("https://ledger/poll", { method: "POST" }));
    snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    const ledgerRecords = await state.storage.get("dispatch-ledger-v1");
    const completedOriginal = ledgerRecords.find((record) =>
      record.externalRunIds?.length === 2
      && record.externalRunIds.includes(7101)
      && record.externalRunIds.includes(7102)
    );
    const skippedOverlap = ledgerRecords.find((record) =>
      record.slot === Date.parse("2027-01-01T04:05:00Z")
    );
    assert.ok(completedOriginal, "original external-run record should remain in the ledger");
    assert.equal(completedOriginal.state, "completed_failure");
    assert.equal(completedOriginal.conclusion, "failure");
    assert.equal(completedOriginal.trackedRuns.every((run) => run.status === "completed"), true);
    assert.ok(skippedOverlap, "overlapping 04:05 slot should be retained separately");
    assert.equal(skippedOverlap.state, "skipped_overlap");
    assert.equal(snapshot.latest.state, "skipped_overlap");

    const next = await ledger.fetch(tick(Date.parse("2027-01-01T04:10:00Z")));
    assert.equal(next.status, 200);
    snapshot = await (await ledger.fetch(new Request("https://ledger/health"))).json();
    assert.equal(snapshot.latest.state, "dispatched");
    assert.equal(snapshot.latest.runId, 7103);
    assert.equal(dispatchCount, 1);
    assert.equal(activeLookupCount, 2);
    assert.equal(pollCounts.get(7101), 2);
    assert.equal(pollCounts.get(7102), 2);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("active workflow run on page two is found before dispatch", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let pageCount = 0;
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) {
      pageCount += 1;
      if (new URL(url).searchParams.get("page") === "1") {
        const completed = Array.from({ length: 100 }, (_, index) => ({
          id: 8000 + index,
          name: "Arbitrary historical name",
          path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
          head_branch: "main",
          status: "completed",
        }));
        return Response.json({ workflow_runs: completed }, {
          headers: {
            Link: '<https://api.github.com/repos/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/workflows/archive-toobit-orderbook.yml/runs?branch=main&per_page=100&page=2>; rel="next"',
          },
        });
      }
      if (new URL(url).searchParams.get("page") === "2") {
        return Response.json({ workflow_runs: [{
          id: 99999,
          name: "Unexpected workflow display name",
          path: ".github/workflows/archive-toobit-orderbook.yml@refs/heads/main",
          head_branch: "main",
          status: "queued",
          html_url: "https://github.com/FandoghAITrader/FANDOGH-ULTIMATE-AI/actions/runs/99999",
        }] });
      }
    }
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return Response.json({ workflow_run_id: 100000 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T03:10:00Z") }),
    }));
    const result = await response.json();
    assert.equal(result.blockedByExternalRun, true, JSON.stringify({ result, pageCount, dispatchCount }));
    assert.equal(result.record.runId, 99999);
    assert.equal(result.record.runState, "queued");
    assert.equal(pageCount, 2);
    assert.equal(dispatchCount, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});


test("active-run pagination failure fails closed without dispatch", async () => {
  const { privateKey } = generateKeyPairSync("rsa", {
    modulusLength: 2048,
    privateKeyEncoding: { type: "pkcs8", format: "pem" },
    publicKeyEncoding: { type: "spki", format: "pem" },
  });
  const state = fakeState();
  let dispatchCount = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input) => {
    const url = String(input);
    if (url.startsWith("https://hc.example/")) return new Response("ok", { status: 200 });
    if (url.endsWith("/access_tokens")) return Response.json({ token: "installation-token" });
    if (url.includes("/actions/workflows/archive-toobit-orderbook.yml/runs?")) {
      return new Response("GitHub unavailable", { status: 503 });
    }
    if (url.includes("/dispatches?return_run_details=true")) {
      dispatchCount += 1;
      return Response.json({ workflow_run_id: 100001 });
    }
    throw new Error(`unexpected_fetch:${url}`);
  };
  try {
    const ledger = new OrderbookDispatchLedger(state, testEnv(privateKey));
    const response = await ledger.fetch(new Request("https://ledger/tick", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ scheduledTime: Date.parse("2027-01-01T03:15:00Z") }),
    }));
    const result = await response.json();
    assert.equal(response.status, 502);
    assert.equal(result.record.state, "preflight_failed");
    assert.equal(dispatchCount, 0);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
