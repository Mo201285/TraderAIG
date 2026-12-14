// Tests for the unified live-trading reading (src/lib/liveTrading).
// Run: node --test src/lib/liveTrading.test.ts
// (Node strips types natively, so imports carry the .ts extension here;
// the app itself imports the module without one, as Vite resolves it.)
import test from "node:test";
import assert from "node:assert/strict";
import {
  SNAPSHOT_MAX_AGE_SECONDS,
  latestGrantRequest,
  liveStartControlVisible,
  snapshotState,
} from "./liveTrading.ts";
import type {
  LiveGrantRequest,
  LiveTradingSnapshotEnvelope,
} from "../types/index.ts";

const NOW_MS = 1_800_000_000_000;

function envelope(overrides: Partial<LiveTradingSnapshotEnvelope> = {}) {
  const base: LiveTradingSnapshotEnvelope = {
    account_id: "acct-1",
    state: "fresh",
    fresh: true,
    max_age_seconds: SNAPSHOT_MAX_AGE_SECONDS,
    snapshot: {
      account_id: "acct-1",
      authorized: true,
      account_environment: "demo",
      consented_at: "2026-12-01T10:00:00+00:00",
      armed: true,
      engine_running: false,
      would_start: true,
      promotion_cleared: ["nzdusd:ict_liquidity_sweep_reversal:v7"],
      launch_checks: [],
      refusals: [],
      collected_at: NOW_MS / 1000,
    },
    received_at: NOW_MS / 1000,
    source: "device",
  };
  return { ...base, ...overrides };
}

test("snapshotState: fresh within the window", () => {
  assert.equal(snapshotState(envelope(), NOW_MS), "fresh");
  assert.equal(
    snapshotState(
      envelope({ received_at: NOW_MS / 1000 - (SNAPSHOT_MAX_AGE_SECONDS - 1) }),
      NOW_MS,
    ),
    "fresh",
  );
});

test("snapshotState: stale past the window, and a future timestamp is stale", () => {
  assert.equal(
    snapshotState(
      envelope({ received_at: NOW_MS / 1000 - (SNAPSHOT_MAX_AGE_SECONDS + 1) }),
      NOW_MS,
    ),
    "stale",
  );
  assert.equal(
    snapshotState(envelope({ received_at: NOW_MS / 1000 + 60 }), NOW_MS),
    "stale",
  );
});

test("snapshotState: missing is missing, never unauthorized", () => {
  assert.equal(snapshotState(null, NOW_MS), "missing");
  assert.equal(snapshotState(undefined, NOW_MS), "missing");
  assert.equal(snapshotState(envelope({ snapshot: null }), NOW_MS), "missing");
  assert.equal(snapshotState(envelope({ received_at: null }), NOW_MS), "missing");
  // a missing snapshot carries no authorization claim at all
  const missing = envelope({ snapshot: null });
  assert.equal("authorized" in (missing.snapshot ?? {}), false);
});

test("liveStartControlVisible: true only when everything holds", () => {
  assert.equal(
    liveStartControlVisible({ snapshot: envelope(), isOwner: true, nowMs: NOW_MS }),
    true,
  );
});

test("liveStartControlVisible: hidden for unauthorized accounts", () => {
  const unauth = envelope();
  unauth.snapshot = { ...unauth.snapshot!, authorized: false, would_start: false };
  assert.equal(
    liveStartControlVisible({ snapshot: unauth, isOwner: true, nowMs: NOW_MS }),
    false,
  );
});

test("liveStartControlVisible: hidden without a cleared strategy", () => {
  const noStrategy = envelope();
  noStrategy.snapshot = {
    ...noStrategy.snapshot!,
    would_start: false,
    promotion_cleared: [],
    refusals: ["no strategy is at the paper/production stage"],
  };
  assert.equal(
    liveStartControlVisible({ snapshot: noStrategy, isOwner: true, nowMs: NOW_MS }),
    false,
  );
});

test("liveStartControlVisible: hidden for a non-owned account", () => {
  assert.equal(
    liveStartControlVisible({ snapshot: envelope(), isOwner: false, nowMs: NOW_MS }),
    false,
  );
});

test("liveStartControlVisible: hidden when the snapshot is stale or missing", () => {
  const stale = envelope({
    received_at: NOW_MS / 1000 - (SNAPSHOT_MAX_AGE_SECONDS + 1),
  });
  assert.equal(
    liveStartControlVisible({ snapshot: stale, isOwner: true, nowMs: NOW_MS }),
    false,
  );
  assert.equal(
    liveStartControlVisible({ snapshot: null, isOwner: true, nowMs: NOW_MS }),
    false,
  );
  assert.equal(
    liveStartControlVisible({
      snapshot: envelope({ snapshot: null }),
      isOwner: true,
      nowMs: NOW_MS,
    }),
    false,
  );
});

function request(overrides: Partial<LiveGrantRequest> = {}): LiveGrantRequest {
  return {
    request_id: "lgr-1",
    account_id: "acct-1",
    owner_user_id: "owner-1",
    kind: "grant",
    status: "pending",
    reason: "",
    requested_at: 1000,
    resolved_at: null,
    resolved_by: "",
    ...overrides,
  };
}

test("latestGrantRequest: newest by requested_at, null when none", () => {
  assert.equal(latestGrantRequest([]), null);
  const oldest = request({ request_id: "lgr-old", requested_at: 1000 });
  const newest = request({ request_id: "lgr-new", requested_at: 2000 });
  assert.equal(latestGrantRequest([oldest, newest])?.request_id, "lgr-new");
  assert.equal(latestGrantRequest([newest, oldest])?.request_id, "lgr-new");
});
