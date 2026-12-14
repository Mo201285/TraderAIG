// Monthly Clash: one calendar month per account (1st 12:00 UTC → last day
// 21:00 UTC). The published window is 14:00 EET on the 1st to 23:00 EET
// on the last day; EET is UTC+2, so the stored window is the UTC instant
// with its zone stated explicitly (+00:00). A naive "10:00" start is how
// December was recorded 2h early -- never again: the zone is part of the
// value. Pure date logic, no React/API: unit-testable in isolation.
// Single source of truth for the monthly window: the form's
// competitionWindowFor delegates its monthly branch here, as the
// Wednesday branch delegates to its cycle helper.
const pad2 = (n: number) => String(n).padStart(2, "0");

export const currentMonthlyCycleWindowFor = (
  now: Date,
): { from: string; until: string | null } => {
  const closes = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 0, 21),
  );
  const afterClose = now.getTime() > closes.getTime();
  const month = afterClose ? (now.getUTCMonth() + 1) % 12 : now.getUTCMonth();
  const year =
    afterClose && now.getUTCMonth() === 11
      ? now.getUTCFullYear() + 1
      : now.getUTCFullYear();
  const lastDay = new Date(year, month + 1, 0).getDate();
  return {
    from: `${year}-${pad2(month + 1)}-01T12:00+00:00`,
    until: `${year}-${pad2(month + 1)}-${pad2(lastDay)}T21:00+00:00`,
  };
};
