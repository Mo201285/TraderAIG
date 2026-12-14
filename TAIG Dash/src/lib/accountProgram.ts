// Program derivation for the accounts list.
//
// The cloud stores `program` EMPTY on every account row (verified from the
// 2026-12-01 02:00 UTC cloud backup: all five rows — 1394844, 1163774,
// 1705779, OKX Demo, OKX Live — have program ""). Historical now:
// 1394844 and 1163774 were deleted 2026-12-04 under the ended-competition
// retirement rule; the empty-program fact still holds for the rest.
// The list grouping tests the program with regexes, so with the row
// alone every account falls into the "Other venues" catch-all: no
// "Past Wednesday cycles" archive, no past-monthly archive, and
// 1163774 shows as LIVE instead of expired.
//
// The recorded binding (GET /challenge/programs, matched by login + server)
// carries the program the row was enrolled under, so it is the fallback
// source: a stored program is never overridden — the binding is consulted
// only when the row's own program is empty.
//
// Pure functions, no React/API: unit-testable in isolation (node --test).

// The program a row belongs to: its stored program when present, else the
// program of its recorded binding. Empty when neither knows.
export const effectiveProgram = (
  rowProgram: string | undefined | null,
  bindingProgram: string | undefined | null,
): string => {
  const row = (rowProgram ?? "").trim();
  if (row) return row;
  return (bindingProgram ?? "").trim();
};

export const isWednesdayProgram = (program: string): boolean =>
  /wednesday/i.test(program);

export const isMonthlyClashProgram = (program: string): boolean =>
  /clash/i.test(program) && !isWednesdayProgram(program);

export type PolicyWindowCandidate = {
  effective_from?: string | null;
  effective_until?: string | null;
  policy_version: string;
};

// Pick the policy version whose window is the row's cycle window, from the
// versions covering its registration date.
//
// A closed window (defined effective_until) is the cycle's real window.
// An open-ended version is the program's terms in force, not a cycle: the
// Wednesday policy has three versions for the same Nov 25 start — v1 and
// v2 close Nov 26, v3 is open-ended — and picking v3 by version alone
// makes the cycle classification fall back to the creation date, which
// misclassifies 1163774 (its cloud created_at is Nov 26, a re-registration
// date, which belongs to the Dec 2 cycle by creation date). Preferring the
// closed window keeps the policy-window-first rule honest; when only an
// open-ended version covers the date, it is still selected.
export const selectWindowPolicy = <T extends PolicyWindowCandidate>(
  candidates: readonly T[],
): T | undefined =>
  [...candidates].sort(
    (left, right) =>
      (left.effective_until ? 0 : 1) - (right.effective_until ? 0 : 1) ||
      (right.effective_from ?? "").localeCompare(left.effective_from ?? "") ||
      right.policy_version.localeCompare(left.policy_version),
  )[0];

export type TimelineStatus = "live" | "restricting" | "ended" | "upcoming";

export type TimelinePolicyCandidate = PolicyWindowCandidate & {
  is_fully_resolved?: boolean;
  missing_rules?: string[] | null;
};

// Timeline status for one grouped competition: the window and status come
// from the closed-window selection (selectWindowPolicy), not the newest
// version. The Wednesday policy's open-ended v3 would otherwise make a
// closed cycle look live (window 2026-11-25 → open, status LIVE) while the
// account card already shows ENDED. A genuinely live competition — only an
// open-ended policy whose window has not ended — still shows LIVE. Never
// uses created_at: the cloud's created_at for 1163774 is Nov 26, a
// re-registration date, not the Nov 25 registration.
export const timelineStatusForPolicies = (
  policies: readonly TimelinePolicyCandidate[],
  todayDate: string,
): TimelineStatus => {
  const policy = selectWindowPolicy(policies);
  if (!policy) return "upcoming";
  const ends = policy.effective_until?.slice(0, 10) ?? "";
  const starts = policy.effective_from?.slice(0, 10) ?? "";
  if (ends && ends < todayDate) return "ended";
  if (starts && starts > todayDate) return "upcoming";
  if (!policy.is_fully_resolved || (policy.missing_rules?.length ?? 0) > 0) {
    return "restricting";
  }
  return "live";
};
