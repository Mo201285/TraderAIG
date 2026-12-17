// Display-only rules for the chart-alert register (design §10, step (d)).
//
// Client-side mirror of operations/alert_display.py — one rule, two
// renderings, no second source of truth for what "ready" means. Read-only
// by construction: this module never orders, never settles an alert, never
// recomputes an outcome, never touches an account and never writes
// anywhere. It turns stored alert records + stored venue windows + live
// reads into what the register shows: the NEW/FINISHED groups, the live
// expiry countdown, the five display-time readiness conditions, and the
// chart price lines. Every function is pure.
//
// Readiness (design §10.4) is a display-time answer to "can I still enter
// this recommendation now?". It is never stored, and losing a condition
// never cancels the measurement: the alert stays `open` and its chart
// outcome is still measured by the outcome job. Conditions 1–3 are
// computable from the stored window bars + the client clock. Conditions
// 4–5 need a per-account live read; when the alert's account is NOT
// covered by that read, the condition is `unknown` and the overall
// readiness is `unknown` — never guessed, never shown "ready", never
// blocked as "not ready" (decided 2026-12-08).
//
// Condition 3 (not invalidated) is read from the bars as a candle CLOSE
// beyond the stop after issue — that is the invalidation text itself
// (design §1: "close of a candle beyond the stop"). It is deliberately
// not the outcome rule (wick touch, design §3): the outcome measures
// what the market filled; invalidation is the recommendation's own
// kill-switch, and it speaks in closes.

import type {
  AlertRecord,
  AlertRegisterEntry,
  AlertStatus,
  AlertWindowBar,
} from "../types";

// The register's groups (design §10.1): NEW is still live, FINISHED is
// settled by the outcome job or by revocation. A record whose status is
// neither is corrupt for display — it belongs to no group and is dropped,
// never guessed into one.
export const NEW_GROUP_STATUSES: readonly AlertStatus[] = ["open", "entered"];
export const FINISHED_GROUP_STATUSES: readonly AlertStatus[] = [
  "won",
  "lost",
  "expired_open",
  "expired_untouched",
  "indeterminate",
  "revoked",
];

// Readiness condition states. "unknown" is a first-class answer: the layer
// shows غير معروف rather than inventing a pass or a fail.
export type ConditionState = "pass" | "fail" | "unknown";
export const CONDITION_PASS: ConditionState = "pass";
export const CONDITION_FAIL: ConditionState = "fail";
export const CONDITION_UNKNOWN: ConditionState = "unknown";

export type ReadinessOverall = "ready" | "not_ready" | "unknown";
export const READINESS_READY: ReadinessOverall = "ready";
export const READINESS_NOT_READY: ReadinessOverall = "not_ready";
export const READINESS_UNKNOWN: ReadinessOverall = "unknown";

// Readiness condition codes (design §10.4, in order).
export const READINESS_CONDITIONS = [
  "entry_untouched",
  "expiry_alive",
  "not_invalidated",
  "risk_lines_green",
  "no_open_position",
] as const;
export type ReadinessCondition = (typeof READINESS_CONDITIONS)[number];

export interface ReadinessResult {
  conditions: Record<ReadinessCondition, ConditionState>;
  overall: ReadinessOverall;
  /** Named reason code for every unknown condition. */
  reasons: Partial<Record<ReadinessCondition, string>>;
}

const ALIAS_LETTERS = "أبجدهوزحطيكلمنسعفصقرشتثخذضظغ";

/**
 * Deterministic display alias per account (حساب-أ, حساب-ب, ... in
 * sorted-login order — the same rule the public snapshot uses), so
 * every card can name its account without relying on a heading.
 */
export function accountAliases(
  entries: readonly AlertRegisterEntry[],
): Record<string, string> {
  const logins = Array.from(
    new Set(
      (entries ?? [])
        .map((e) => String(e?.payload?.account ?? "").trim())
        .filter(Boolean),
    ),
  ).sort();
  const out: Record<string, string> = {};
  logins.forEach((login, i) => {
    out[login] =
      i < ALIAS_LETTERS.length ? `حساب-${ALIAS_LETTERS[i]}` : `حساب-${i + 1}`;
  });
  return out;
}

export interface ChartLine {
  price: number;
  kind: "entry_low" | "entry_high" | "stop_loss" | "take_profit_1" | "take_profit_2";
  style: "dashed" | "solid";
  title: string;
}

/** ISO-8601 UTC text (or an epoch number) -> epoch seconds, or null. */
export function parseIsoUtc(text: unknown): number | null {
  if (typeof text === "number" && Number.isFinite(text)) return text;
  if (typeof text !== "string" || !text.trim()) return null;
  const trimmed = text.trim();
  // Date.parse treats a zone-less ISO string as local time; the records
  // carry UTC, so a missing designator means Z — same as the Python side.
  const zoned =
    /([Zz]|[+-]\d{2}:?\d{2})$/.test(trimmed) || /^\d{4}-\d{2}-\d{2}$/.test(trimmed)
      ? trimmed
      : `${trimmed}Z`;
  const ms = Date.parse(zoned);
  if (!Number.isFinite(ms)) return null;
  return ms / 1000;
}

function epochOf(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  return parseIsoUtc(value);
}

function numOf(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

export interface AlertGroups {
  new: AlertRegisterEntry[];
  finished: AlertRegisterEntry[];
}

/**
 * Split register entries into the NEW and FINISHED groups (§10.1).
 * NEW is `open`/`entered`, newest issued first. FINISHED is the settled
 * statuses, newest settled first (by the outcome's `decided_at` — or the
 * revocation's `revoked_at` for a revoked record — falling back to
 * `issued_at` when a settled record carries no decision stamp).
 * Entries whose status is neither are dropped — never guessed into a
 * group. The input is never mutated, and no record's status is ever
 * changed here: grouping is a read, not a settlement.
 */
export function groupAlerts(entries: readonly AlertRegisterEntry[]): AlertGroups {
  const fresh: AlertRegisterEntry[] = [];
  const finished: AlertRegisterEntry[] = [];
  for (const entry of entries ?? []) {
    const payload = entry?.payload;
    if (!payload || typeof payload !== "object") continue;
    const status = String(payload.status ?? "");
    if ((NEW_GROUP_STATUSES as readonly string[]).includes(status)) {
      fresh.push(entry);
    } else if ((FINISHED_GROUP_STATUSES as readonly string[]).includes(status)) {
      finished.push(entry);
    }
    // Any other status belongs to no group: dropped, never guessed.
  }
  const issuedOf = (entry: AlertRegisterEntry): number =>
    parseIsoUtc(entry.payload?.issued_at) ?? 0;
  const decidedOf = (entry: AlertRegisterEntry): number => {
    const decided = parseIsoUtc(entry.payload?.outcome?.decided_at)
      ?? parseIsoUtc(entry.payload?.revocation?.revoked_at);
    return decided ?? issuedOf(entry);
  };
  fresh.sort((a, b) => issuedOf(b) - issuedOf(a));
  finished.sort((a, b) => decidedOf(b) - decidedOf(a));
  return { new: fresh, finished };
}

export interface Countdown {
  text: string;
  expired: boolean;
}

/**
 * The live expiry countdown for a card (§10.2). `expiresAt` is an epoch
 * number (or ISO text). "2h 14m" above an hour, "14m 32s" above a minute,
 * "32s" below it, "expired" at or past expiry. An unparseable expiry is
 * "unknown", never a guessed countdown.
 */
export function formatCountdown(
  expiresAt: string | number | null | undefined,
  now: number,
): Countdown {
  const expires =
    typeof expiresAt === "string" ? parseIsoUtc(expiresAt) : epochOf(expiresAt);
  if (expires === null || expires === undefined) {
    return { text: "unknown", expired: false };
  }
  const remaining = expires - now;
  if (remaining <= 0) return { text: "expired", expired: true };
  const total = Math.floor(remaining);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours) return { text: `${hours}h ${String(minutes).padStart(2, "0")}m`, expired: false };
  if (minutes) return { text: `${minutes}m ${String(seconds).padStart(2, "0")}s`, expired: false };
  return { text: `${seconds}s`, expired: false };
}

interface NormalisedBar {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
}

function barsAfterIssue(
  bars: readonly AlertWindowBar[] | null | undefined,
  issued: number | null,
): NormalisedBar[] {
  const out: NormalisedBar[] = [];
  for (const raw of bars ?? []) {
    const when = epochOf(raw?.time);
    if (when === null) continue;
    if (issued !== null && when <= issued) continue;
    const open = numOf(raw?.open);
    const high = numOf(raw?.high);
    const low = numOf(raw?.low);
    const close = numOf(raw?.close);
    if (open === null || high === null || low === null || close === null) continue;
    out.push({ time: when, open, high, low, close });
  }
  return out;
}

export interface DisplayReadinessInput {
  now: number;
  accountCovered: boolean;
  riskBreaches?: number | null;
  positionOpen?: boolean | null;
}

/**
 * The five live readiness conditions (design §10.4), at display time.
 *
 * `bars` are the stored window bars; only bars opened after `issued_at`
 * count. `accountCovered` says whether the alert's account was found by
 * the per-account live read; `riskBreaches` is the caller risk state's
 * breach count (null when that read was not live); `positionOpen` says
 * whether an open position on the alert's symbol exists in that account
 * (null when unknown).
 *
 * The overall is `unknown` when any condition is unknown, `not_ready`
 * when any is failed, `ready` only when all five pass. Losing a
 * condition never cancels the measurement — the caller keeps the alert
 * open and the outcome job still measures it.
 */
export function computeDisplayReadiness(
  alert: AlertRecord,
  bars: readonly AlertWindowBar[] | null | undefined,
  input: DisplayReadinessInput,
): ReadinessResult {
  const issued = parseIsoUtc(alert?.issued_at);
  const expires = parseIsoUtc(alert?.expires_at);
  const after = barsAfterIssue(bars, issued);

  // 1. The entry range has not been touched yet (wick overlap, either
  // direction — the range is the same interval for a long and a short
  // alike).
  const entryRange = alert?.entry_range ?? [];
  const low = numOf(entryRange[0]);
  const high = numOf(entryRange[1]);
  const rangeOk = low !== null && high !== null && low < high;
  const reasons: Partial<Record<ReadinessCondition, string>> = {};
  let entryState: ConditionState;
  if (!rangeOk) {
    entryState = CONDITION_UNKNOWN;
    reasons.entry_untouched = "entry_range_missing";
  } else if (!after.length) {
    entryState = CONDITION_UNKNOWN;
    reasons.entry_untouched = "no_bars_after_issue";
  } else {
    const touched = after.some((bar) => bar.low <= (high as number) && bar.high >= (low as number));
    entryState = touched ? CONDITION_FAIL : CONDITION_PASS;
  }

  // 2. Expiry is still alive.
  let expiryState: ConditionState;
  if (expires === null) {
    expiryState = CONDITION_UNKNOWN;
    reasons.expiry_alive = "expiry_missing";
  } else {
    expiryState = input.now >= expires ? CONDITION_FAIL : CONDITION_PASS;
  }

  // 3. The stop and targets are still valid — not invalidated. The
  // invalidation text (§1) is a candle CLOSE beyond the stop.
  const stop = numOf(alert?.stop_loss);
  const direction = String(alert?.direction ?? "");
  let invalidatedState: ConditionState;
  if (stop === null || (direction !== "long" && direction !== "short")) {
    invalidatedState = CONDITION_UNKNOWN;
    reasons.not_invalidated = "stop_or_direction_missing";
  } else if (!after.length) {
    invalidatedState = CONDITION_UNKNOWN;
    reasons.not_invalidated = "no_bars_after_issue";
  } else {
    const closedBeyond =
      direction === "long"
        ? after.some((bar) => bar.close <= (stop as number))
        : after.some((bar) => bar.close >= (stop as number));
    invalidatedState = closedBeyond ? CONDITION_FAIL : CONDITION_PASS;
  }

  // 4. The risk lines are green. No per-account live daily-loss read
  // exists in the dashboard API, so the input is the caller risk state:
  // a breach there is a real risk-line failure on the device the account
  // trades on, and failing is the conservative direction. An uncovered
  // account never shows green on a device-wide read.
  let riskState: ConditionState;
  if (!input.accountCovered) {
    riskState = CONDITION_UNKNOWN;
    reasons.risk_lines_green = "account_not_covered_by_live_read";
  } else if (input.riskBreaches === null || input.riskBreaches === undefined) {
    riskState = CONDITION_UNKNOWN;
    reasons.risk_lines_green = "risk_read_unavailable";
  } else {
    riskState = input.riskBreaches > 0 ? CONDITION_FAIL : CONDITION_PASS;
  }

  // 5. No open position on the same symbol in the same account.
  let positionState: ConditionState;
  if (!input.accountCovered) {
    positionState = CONDITION_UNKNOWN;
    reasons.no_open_position = "account_not_covered_by_live_read";
  } else if (input.positionOpen === null || input.positionOpen === undefined) {
    positionState = CONDITION_UNKNOWN;
    reasons.no_open_position = "position_read_unavailable";
  } else {
    positionState = input.positionOpen ? CONDITION_FAIL : CONDITION_PASS;
  }

  const conditions: Record<ReadinessCondition, ConditionState> = {
    entry_untouched: entryState,
    expiry_alive: expiryState,
    not_invalidated: invalidatedState,
    risk_lines_green: riskState,
    no_open_position: positionState,
  };
  const values = Object.values(conditions);
  let overall: ReadinessOverall;
  if (values.includes(CONDITION_UNKNOWN)) {
    overall = READINESS_UNKNOWN;
  } else if (values.includes(CONDITION_FAIL)) {
    overall = READINESS_NOT_READY;
  } else {
    overall = READINESS_READY;
  }
  return { conditions, overall, reasons };
}

/**
 * The alert's price lines for its window chart (design §1). Entry range
 * as two dashed neutral lines (a zone, not one line), the stop as a solid
 * red line, TP1 dashed green (moves the stop to breakeven) and TP2 solid
 * green. Pure descriptors — the renderer maps `style`/`kind` to colours;
 * nothing here draws, orders, or measures.
 */
export function alertChartLines(alert: AlertRecord): ChartLine[] {
  const entryRange = alert?.entry_range ?? [];
  const low = numOf(entryRange[0]);
  const high = numOf(entryRange[1]);
  if (low === null || high === null || !(low < high)) return [];
  const stop = numOf(alert?.stop_loss);
  const tp1 = numOf(alert?.take_profit_1);
  const tp2 = numOf(alert?.take_profit_2);
  if (stop === null || tp1 === null || tp2 === null) return [];
  return [
    { price: low, kind: "entry_low", style: "dashed", title: "entry low" },
    { price: high, kind: "entry_high", style: "dashed", title: "entry high" },
    { price: stop, kind: "stop_loss", style: "solid", title: "SL" },
    { price: tp1, kind: "take_profit_1", style: "dashed", title: "TP1" },
    { price: tp2, kind: "take_profit_2", style: "solid", title: "TP2" },
  ];
}

/**
 * An alert lives on its own symbol and timeframe only (§1). An AUDUSD M1
 * alert never shows on an XAUUSD chart or an M15 frame — showing it there
 * would measure it on candles its recommendation was never built on.
 * Absence is honesty here.
 */
export function isAlertForChart(
  alert: AlertRecord,
  symbol: string,
  timeframe: string,
): boolean {
  return (
    String(alert?.symbol ?? "").trim().toUpperCase() ===
      String(symbol ?? "").trim().toUpperCase() &&
    String(alert?.timeframe ?? "").trim().toUpperCase() ===
      String(timeframe ?? "").trim().toUpperCase()
  );
}

/** The signal bar's epoch time, or null when it is unparseable. */
export function entryBarEpoch(alert: AlertRecord): number | null {
  return parseIsoUtc(alert?.entry_bar_time);
}

/** Chart-measured R for display: "+1.00R", "−1.00R", "0.00R", "—" when absent. */
export function formatAlertR(r: number | null | undefined): string {
  if (r === null || r === undefined || !Number.isFinite(r)) return "—";
  const sign = r > 0 ? "+" : r < 0 ? "−" : "";
  return `${sign}${Math.abs(r).toFixed(2)}R`;
}
