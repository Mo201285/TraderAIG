// Wednesday Clash: one 24-hour cycle per account (Wed 14:00 → Thu 14:00
// EET). A Wednesday account expires after one day; the next Wednesday
// needs a fresh account. The program name alone cannot tell cycles
// apart — every Wednesday account is "Wednesday Clash" — so the cycle
// comes from the policy window covering the row's registration date,
// falling back to the creation date when no policy window is recorded.
// Pure date logic, no React/API: unit-testable in isolation.

const pad2 = (n: number) => String(n).padStart(2, "0");
const isoLocal = (d: Date) =>
  `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;

// The coming Wednesday 14:00 → Thu 14:00 (24 hours). Single source of
// truth for the Wednesday window: the form's competitionWindowFor
// delegates its Wednesday branch here, and the accounts list classifies
// rows against it.
export const wednesdayCycleWindowFor = (
  now: Date,
): { from: string; until: string | null } => {
  const day = new Date(now.getFullYear(), now.getMonth(), now.getDate(), 14, 0);
  let delta = (3 - day.getDay() + 7) % 7;
  if (delta === 0 && now.getTime() >= day.getTime()) delta = 7;
  const start = new Date(day.getTime() + delta * 86_400_000);
  return {
    from: isoLocal(start),
    until: isoLocal(new Date(start.getTime() + 86_400_000)),
  };
};

// The Wednesday cycle in progress (Wed 14:00 → Thu 14:00), or the coming
// one when none is in progress. The "coming" window alone would call
// Dec 9 current at Dec 2 15:00 — in the middle of the Dec 2 cycle — so
// the grouping must use this, not the coming window.
export const currentWednesdayCycleWindowFor = (
  now: Date,
): { from: string; until: string | null } => {
  const coming = wednesdayCycleWindowFor(now);
  const comingStart = new Date(coming.from);
  const prevStart = new Date(comingStart.getTime() - 7 * 86_400_000);
  const prevEnd = prevStart.getTime() + 86_400_000;
  if (now.getTime() >= prevStart.getTime() && now.getTime() < prevEnd) {
    return { from: isoLocal(prevStart), until: isoLocal(new Date(prevEnd)) };
  }
  return coming;
};

// The "YYYY-MM-DD" of the Wednesday cycle an account was registered for,
// from its creation time: the cycle in progress at creation, or the
// coming one. Registration happens on the Wednesday itself (before or
// during its 24 hours) or in the days before it; an account created
// after a cycle has ended belongs to the next Wednesday.
export const wednesdayCycleStartFor = (
  createdAt: string | undefined,
): string | null => {
  if (!createdAt) return null;
  const created = new Date(createdAt);
  if (Number.isNaN(created.getTime())) return null;
  return currentWednesdayCycleWindowFor(created).from.slice(0, 10);
};

export type WednesdayCycle = "current" | "past" | "future";

// Which Wednesday cycle a row belongs to, relative to the cycle in
// progress / coming (`cycleStartDate`, "YYYY-MM-DD").
// Primary: the row's policy window (the policy covering its registration
// date). A cycle covers the reference Wednesday when it starts on or
// before that Wednesday and ends after it — a window ending on the
// reference date itself is the previous cycle, already over (Wednesday
// cycles end on startDate + 1, so the comparison is date-granular).
// Fallback: the creation-derived cycle. No cycle data at all: never
// present the row as current (fail closed).
export const classifyWednesdayCycle = (
  window: { starts?: string | null; ends?: string | null } | null,
  createdAt: string | undefined,
  cycleStartDate: string,
): WednesdayCycle => {
  const starts = window?.starts ?? "";
  const ends = window?.ends ?? "";
  if (starts && ends) {
    if (ends <= cycleStartDate) return "past";
    if (starts > cycleStartDate) return "future";
    return "current";
  }
  const cycle = wednesdayCycleStartFor(createdAt);
  if (!cycle) return "past";
  if (cycle < cycleStartDate) return "past";
  if (cycle > cycleStartDate) return "future";
  return "current";
};
