// Tests for the accounts-list program derivation (src/lib/accountProgram).
// Run: node --test src/lib/accountProgram.test.ts
// (Node strips types natively, so imports carry the .ts extension here;
// the app itself imports the module without one, as Vite resolves it.)
import test from "node:test";
import assert from "node:assert/strict";
import {
  effectiveProgram,
  isMonthlyClashProgram,
  isWednesdayProgram,
  selectWindowPolicy,
  timelineStatusForPolicies,
} from "./accountProgram.ts";
import { classifyWednesdayCycle } from "./wednesdayCycle.ts";

// The cloud rows behind the fix (2026-12-01 02:00 UTC backup, read-only):
// program "" on every row; bindings 1163774 → Wednesday Clash,
// 1394844 / 1705779 → November Clash; 1163774 created_at Nov 26
// (a re-registration date, not the Nov 25 registration).
// Historical now: 1394844 / 1163774 rows deleted 2026-12-04 under the
// ended-competition retirement rule; 1705779 keeps the November binding.

test("empty program + Wednesday binding → Wednesday", () => {
  assert.equal(effectiveProgram("", "Wednesday Clash"), "Wednesday Clash");
  assert.equal(
    isWednesdayProgram(effectiveProgram("", "Wednesday Clash")),
    true,
  );
});

test("empty program + November binding → monthly", () => {
  const program = effectiveProgram("", "November Clash");
  assert.equal(isMonthlyClashProgram(program), true);
  assert.equal(isWednesdayProgram(program), false);
});

test("program present → unchanged, binding ignored", () => {
  assert.equal(
    effectiveProgram("November Clash", "Wednesday Clash"),
    "November Clash",
  );
  assert.equal(effectiveProgram("December Clash", undefined), "December Clash");
});

test("whitespace-only program → binding used", () => {
  assert.equal(effectiveProgram("   ", "Wednesday Clash"), "Wednesday Clash");
});

test("empty program + no binding → empty (fail closed)", () => {
  assert.equal(effectiveProgram("", undefined), "");
  assert.equal(effectiveProgram(null, null), "");
  assert.equal(isWednesdayProgram(effectiveProgram("", undefined)), false);
  assert.equal(isMonthlyClashProgram(effectiveProgram("", undefined)), false);
});

test("December Clash is still monthly, Wednesday Clash still Wednesday", () => {
  assert.equal(isMonthlyClashProgram("December Clash"), true);
  assert.equal(isWednesdayProgram("Wednesday Clash"), true);
  assert.equal(isMonthlyClashProgram("Wednesday Clash"), false);
});

const wednesdayVersions = [
  {
    policy_version: "2026-11-v1",
    effective_from: "2026-11-25T10:00:00Z",
    effective_until: "2026-11-26T10:00:00Z",
  },
  {
    policy_version: "2026-11-v2",
    effective_from: "2026-11-25T10:00:00Z",
    effective_until: "2026-11-26T10:00:00Z",
  },
  {
    policy_version: "2026-11-v3",
    effective_from: "2026-11-25T10:00:00Z",
    effective_until: null,
  },
];

test("window selection prefers a closed window over the open-ended version", () => {
  assert.equal(
    selectWindowPolicy(wednesdayVersions)?.policy_version,
    "2026-11-v2",
  );
});

test("window selection picks the newest closed version when several cover", () => {
  assert.equal(
    selectWindowPolicy(wednesdayVersions.slice(0, 2))?.policy_version,
    "2026-11-v2",
  );
});

test("window selection keeps the open-ended version when it is the only cover", () => {
  assert.equal(
    selectWindowPolicy(wednesdayVersions.slice(2))?.policy_version,
    "2026-11-v3",
  );
});

test("window selection returns undefined for no candidates", () => {
  assert.equal(selectWindowPolicy([]), undefined);
});

test("1163774 (cloud data): empty program, Wednesday binding, Nov 26 created_at → past", () => {
  const program = effectiveProgram("", "Wednesday Clash");
  assert.equal(isWednesdayProgram(program), true);
  const window = selectWindowPolicy(wednesdayVersions);
  assert.equal(window?.policy_version, "2026-11-v2");
  // The closed window must win: the Nov 26 created_at is a re-registration
  // date and must never move this row to the Dec 2 cycle.
  const cycle = classifyWednesdayCycle(
    {
      starts: window?.effective_from?.slice(0, 10),
      ends: window?.effective_until?.slice(0, 10),
    },
    "2026-11-26T20:16:08.521971+00:00",
    "2026-12-02",
  );
  assert.equal(cycle, "past");
});

test("1705779 (cloud data): empty program, November binding → past-monthly archive", () => {
  const program = effectiveProgram("", "November Clash");
  assert.equal(isMonthlyClashProgram(program), true);
  assert.notEqual(program, "December Clash");
});

test("creation-date fallback alone would call a post-cycle registration current — the trap the closed window avoids", () => {
  // Any registration after the Nov 25–26 cycle and before Dec 2 14:00 falls
  // in the Dec 2 cycle by creation date alone, in every timezone.
  const cycle = classifyWednesdayCycle(
    null,
    "2026-11-27T12:00:00Z",
    "2026-12-02",
  );
  assert.equal(cycle, "current");
});

// The real cloud policy rows behind the timeline fix (2026-12-01 02:00 UTC
// backup, read-only): Wednesday v1/v2 close Nov 26, v3 open-ended; v1
// unresolved (missing max_leverage), v2/v3 resolved; November only v4,
// closed Nov 30. Sizes are identical across a program's versions.
const wednesdayTimelineVersions = [
  {
    policy_version: "2026-11-v1",
    effective_from: "2026-11-25T10:00:00Z",
    effective_until: "2026-11-26T10:00:00Z",
    is_fully_resolved: false,
    missing_rules: ["max_leverage"],
  },
  {
    policy_version: "2026-11-v2",
    effective_from: "2026-11-25T10:00:00Z",
    effective_until: "2026-11-26T10:00:00Z",
    is_fully_resolved: true,
    missing_rules: [],
  },
  {
    policy_version: "2026-11-v3",
    effective_from: "2026-11-25T10:00:00Z",
    effective_until: null,
    is_fully_resolved: true,
    missing_rules: [],
  },
];
const novemberTimelineVersions = [
  {
    policy_version: "2026-11-v4",
    effective_from: "2026-11-02T10:00",
    effective_until: "2026-11-30T21:00",
    is_fully_resolved: true,
    missing_rules: [],
  },
];

const TODAY = "2026-12-01";

test("timeline: Wednesday (v1/v2 closed Nov 26 + v3 open) → ENDED, window Nov 25 → Nov 26", () => {
  const window = selectWindowPolicy(wednesdayTimelineVersions);
  assert.equal(window?.policy_version, "2026-11-v2");
  assert.equal(window?.effective_from?.slice(0, 10), "2026-11-25");
  assert.equal(window?.effective_until?.slice(0, 10), "2026-11-26");
  assert.equal(
    timelineStatusForPolicies(wednesdayTimelineVersions, TODAY),
    "ended",
  );
  // The closed v2 is resolved, so no unresolved line appears on the entry.
  assert.deepEqual(window?.missing_rules, []);
});

test("timeline: November (v4 only) → ENDED, window Nov 2 → Nov 30", () => {
  const window = selectWindowPolicy(novemberTimelineVersions);
  assert.equal(window?.policy_version, "2026-11-v4");
  assert.equal(window?.effective_from?.slice(0, 10), "2026-11-02");
  assert.equal(window?.effective_until?.slice(0, 10), "2026-11-30");
  assert.equal(
    timelineStatusForPolicies(novemberTimelineVersions, TODAY),
    "ended",
  );
});

test("timeline: open-ended-only policy, started and resolved → LIVE", () => {
  // "Future window" here means a window that has not ended: the open-ended
  // policy is the competition's live terms, not a closed cycle.
  assert.equal(
    timelineStatusForPolicies(
      [
        {
          policy_version: "2026-12-v1",
          effective_from: "2026-11-25T10:00:00Z",
          effective_until: null,
          is_fully_resolved: true,
          missing_rules: [],
        },
      ],
      TODAY,
    ),
    "live",
  );
});

test("timeline: open-ended-only policy starting in the future → UPCOMING", () => {
  assert.equal(
    timelineStatusForPolicies(
      [
        {
          policy_version: "2026-12-v1",
          effective_from: "2026-12-02T14:00:00Z",
          effective_until: null,
          is_fully_resolved: true,
          missing_rules: [],
        },
      ],
      TODAY,
    ),
    "upcoming",
  );
});

test("timeline: open-ended-only policy, started but unresolved → RESTRICTING", () => {
  assert.equal(
    timelineStatusForPolicies(
      [
        {
          policy_version: "2026-11-v1",
          effective_from: "2026-11-25T10:00:00Z",
          effective_until: null,
          is_fully_resolved: false,
          missing_rules: ["max_leverage"],
        },
      ],
      TODAY,
    ),
    "restricting",
  );
});

test("timeline: no policies → UPCOMING", () => {
  assert.equal(timelineStatusForPolicies([], TODAY), "upcoming");
});
