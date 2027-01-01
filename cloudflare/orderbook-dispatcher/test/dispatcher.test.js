import test from "node:test";
import assert from "node:assert/strict";
import { classifyDispatchResponse, identifyWorkflow, utcSlot } from "../src/index.js";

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

