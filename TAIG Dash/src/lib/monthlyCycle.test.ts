// Tests for the Monthly Clash cycle helper (src/lib/monthlyCycle).
// Run: node --test src/lib/monthlyCycle.test.ts
// (Node strips types natively, so imports carry the .ts extension here;
// the app itself imports the module without one, as Vite resolves it.)
import test from "node:test";
import assert from "node:assert/strict";
import { currentMonthlyCycleWindowFor } from "./monthlyCycle.ts";

// UTC dates: the monthly window is UTC (14:00 EET = 12:00 UTC on the 1st,
// 23:00 EET = 21:00 UTC on the last day), so the tests build dates in UTC.

test("Dec 2 → the December window is Dec 1 12:00 UTC → Dec 31 21:00 UTC", () => {
  const window = currentMonthlyCycleWindowFor(
    new Date(Date.UTC(2026, 11, 2, 12, 0)),
  );
  assert.equal(window.from, "2026-12-01T12:00+00:00");
  assert.equal(window.until, "2026-12-31T21:00+00:00");
});

test("the zone is explicit: the window never carries a naive time", () => {
  const window = currentMonthlyCycleWindowFor(
    new Date(Date.UTC(2026, 11, 2, 12, 0)),
  );
  assert.ok(window.from.endsWith("+00:00"));
  assert.ok((window.until ?? "").endsWith("+00:00"));
  // The old value was 10:00 -- 2h early. It must never come back.
  assert.ok(!window.from.includes("T10:00"));
});

test("Dec 31 20:00 UTC is still the December window (close is 21:00)", () => {
  const window = currentMonthlyCycleWindowFor(
    new Date(Date.UTC(2026, 11, 31, 20, 0)),
  );
  assert.equal(window.from, "2026-12-01T12:00+00:00");
  assert.equal(window.until, "2026-12-31T21:00+00:00");
});

test("Dec 31 21:30 UTC is past the close → the January window", () => {
  const window = currentMonthlyCycleWindowFor(
    new Date(Date.UTC(2026, 11, 31, 21, 30)),
  );
  assert.equal(window.from, "2027-01-01T12:00+00:00");
  assert.equal(window.until, "2027-01-31T21:00+00:00");
});

test("Feb 2027 has 28 days: the window ends Feb 28 21:00 UTC", () => {
  const window = currentMonthlyCycleWindowFor(
    new Date(Date.UTC(2027, 1, 10, 12, 0)),
  );
  assert.equal(window.from, "2027-02-01T12:00+00:00");
  assert.equal(window.until, "2027-02-28T21:00+00:00");
});
