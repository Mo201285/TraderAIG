// The recommendation register (chart-alerts design §10, step (d)).
//
// One register, two groups — NEW (open/entered, newest issued first) and
// FINISHED (won/lost/expired_open/expired_untouched/indeterminate, newest
// settled first) — permanent retention: a finished card stays in the
// register as evidence, filters only filter the display, nothing is ever
// pruned here. Every card is interactive in the approved way: a collapsed
// summary, click to expand the full trade data, click again to collapse.
// Status comes from the live record, never from a frozen prototype — an
// expired alert shows as finished, never as "new".
//
// Three timeframe tabs per card (§10.3): ANALYSIS (H1 — why the
// recommendation was issued: the clearance evidence), EXECUTION (the
// evaluator frame, M1 today — the alert's own window chart with its
// lines; the only frame the alert lives and is measured on), DAILY
// MANAGEMENT (the UTC-day account context). Readiness (§10.4) is the
// five live conditions computed at display time, never stored and never
// an order; losing a condition shows "not ready" with the reason and
// never cancels the measurement.
//
// Read-only display: this page never orders, never settles an alert,
// never recomputes an outcome, never writes anywhere. Numbers come only
// from the mirror register, the stored window, and the live reads; an
// account the live read does not cover shows غير معروف, never a guess.

import { useCallback, useEffect, useRef, useState } from "react";
import type {
  AlertRecord,
  AlertRegisterEntry,
  AlertWindowPayload,
  ExecutionTruthView,
  Language,
} from "../../types";
import { api } from "../../lib/useData";
import {
  accountAliases,
  alertChartLines,
  computeDisplayReadiness,
  entryBarEpoch,
  formatAlertR,
  formatCountdown,
  groupAlerts,
  parseIsoUtc,
  READINESS_CONDITIONS,
  type ReadinessResult,
} from "../../lib/alertDisplay";
import {
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  SectionLabel,
  StateChip,
  Tab,
  ff,
  isRtl,
} from "../ui/shared";
import AlertWindowChart, { SIGNAL_MARKER_COLOR } from "../AlertWindowChart";
import type { SeriesMarker, UTCTimestamp } from "lightweight-charts";

// ---------------------------------------------------------------- text

const T = {
  en: {
    title: "Recommendations Register",
    sub: "Every recommendation as an alert on its chart — new and finished, with the chart-measured outcome. Read-only: a card never opens a trade.",
    newGroup: "New",
    finishedGroup: "Finished",
    symbol: "Symbol",
    venue: "Venue",
    strategy: "Strategy",
    all: "All",
    loading: "Loading the register…",
    noAlertsTitle: "No alerts published yet",
    noAlertsHint: "The evaluator has not issued an alert to the mirror register. When it does, the card appears here first.",
    noMatchTitle: "Nothing matches the filters",
    noMatchHint: "Clear a filter to see the whole register.",
    loadErrorTitle: "The register is unavailable",
    loadErrorHint: "The mirror could not be read. The register shows nothing rather than stale cards.",
    retry: "Retry",
    refresh: "Refresh",
    live: "live",
    mock: "unavailable",
    account: "Account",
    direction: "Direction",
    long: "Long",
    short: "Short",
    entryRange: "Entry range",
    entry: "Entry",
    stop: "Stop",
    tp1: "TP1",
    tp2: "TP2",
    lots: "Lots",
    risk: "Risk",
    issued: "Issued",
    expires: "Expires",
    decided: "Settled",
    decision: "Clearance",
    condition: "Condition",
    invalidation: "Invalidation",
    windowRef: "Window",
    barsUnit: "bars",
    analysis: "Analysis · H1",
    execution: "Execution",
    daily: "Daily management",
    readiness: "Entry readiness",
    ready: "Ready",
    notReady: "Not ready",
    unknown: "Unknown",
    condEntry: "Entry range untouched",
    condExpiry: "Expiry still alive",
    condValid: "Stop and targets still valid",
    condRisk: "Risk lines green",
    condPosition: "No open position on the symbol",
    outcome: "Chart-measured outcome",
    path: "Path",
    entryBar: "Entry bar",
    exitBar: "Exit bar",
    entryPrice: "Entry price",
    exitPrice: "Exit price",
    realisedR: "Realised R",
    unrealisedR: "Unrealised R",
    measuredFrom: "Measured from",
    slDistance: "Stop distance",
    family: "Family",
    gapEntry: "Gap entry (filled at the open)",
    noTp: "No target — exit by stop or expiry",
    realised: "Realised",
    unrealised: "Unrealised (mark-to-market)",
    ev: "Expected value",
    pf: "Profit factor",
    trades: "Trades",
    oos: "Out-of-sample EV",
    wf: "Walk-forward",
    survival: "Survival",
    sensEv: "Sensitivity EV",
    sensPf: "Sensitivity PF",
    gates: "Gates passed",
    windowFresh: "Window fresh",
    windowStale: "Window stale",
    windowMissing: "No window",
    windowHint: "The alert has no stored evaluation window, so its outcome cannot be measured from the chart.",
    windowLoading: "Loading the window…",
    windowError: "The window could not be read.",
    equity: "Equity",
    balance: "Balance",
    unrealisedPnl: "Unrealised P&L",
    openPositions: "Open positions",
    breaches: "Risk breaches",
    todayAlerts: "Alerts today on this account",
    accountUnknownHint: "This account is not covered by the live read, so its figures are unknown — never guessed.",
    sourceLine: "Source",
  },
  ar: {
    title: "سجل التوصيات",
    sub: "كل توصية تنبيه على شارتها — الجديدة والمنتهية، مع النتيجة المقيسة من الشارت. للقراءة فقط: البطاقة لا تفتح صفقة أبداً.",
    newGroup: "جديدة",
    finishedGroup: "منتهية",
    symbol: "الرمز",
    venue: "المنصة",
    strategy: "الاستراتيجية",
    all: "الكل",
    loading: "جارٍ تحميل السجل…",
    noAlertsTitle: "لا توجد تنبيهات منشورة بعد",
    noAlertsHint: "لم يصدر المقيّم تنبيهاً إلى سجل المرآة بعد. وعندما يصدر، تظهر بطاقته هنا أولاً.",
    noMatchTitle: "لا شيء يطابق المرشحات",
    noMatchHint: "ألغِ مرشحاً لرؤية السجل كاملاً.",
    loadErrorTitle: "السجل غير متاح",
    loadErrorHint: "تعذّرت قراءة المرآة. والسجل لا يعرض شيئاً بدل بطاقات قديمة.",
    retry: "إعادة المحاولة",
    refresh: "تحديث",
    live: "مباشر",
    mock: "غير متاح",
    account: "الحساب",
    direction: "الاتجاه",
    long: "شراء",
    short: "بيع",
    entryRange: "نطاق الدخول",
    entry: "الدخول",
    stop: "الوقف",
    tp1: "الهدف 1",
    tp2: "الهدف 2",
    lots: "الحجم",
    risk: "الخطر",
    issued: "الإصدار",
    expires: "الانتهاء",
    decided: "الحسم",
    decision: "التصريح",
    condition: "الشرط",
    invalidation: "الإبطال",
    windowRef: "النافذة",
    barsUnit: "شمعة",
    analysis: "التحليل · H1",
    execution: "التنفيذ",
    daily: "الإدارة اليومية",
    readiness: "جاهزية الدخول",
    ready: "جاهز",
    notReady: "غير جاهز",
    unknown: "غير معروف",
    condEntry: "نطاق الدخول لم يُلمس بعد",
    condExpiry: "الانتهاء ما زال حياً",
    condValid: "الوقف والهدفان ما زالا صالحين",
    condRisk: "خطوط الخطر خضراء",
    condPosition: "لا موضع مفتوح على الرمز نفسه",
    outcome: "النتيجة المقيسة من الشارت",
    path: "المسار",
    entryBar: "شريط الدخول",
    exitBar: "شريط الخروج",
    entryPrice: "سعر الدخول",
    exitPrice: "سعر الخروج",
    realisedR: "R المحقق",
    unrealisedR: "R غير المحقق",
    measuredFrom: "قيس من",
    slDistance: "مسافة الوقف",
    family: "العائلة",
    gapEntry: "دخول بفجوة (مُلئ عند الافتتاح)",
    noTp: "بلا هدف — الخروج بالوقف أو بالانتهاء",
    realised: "المحقق",
    unrealised: "غير المحقق (قيمة سوقية)",
    ev: "القيمة المتوقعة",
    pf: "معامل الربح",
    trades: "الصفقات",
    oos: "القيمة المتوقعة خارج العينة",
    wf: "المشي للأمام",
    survival: "البقاء",
    sensEv: "حساسية القيمة المتوقعة",
    sensPf: "حساسية معامل الربح",
    gates: "البوابات المجتازة",
    windowFresh: "النافذة حديثة",
    windowStale: "النافذة متأخرة",
    windowMissing: "لا نافذة",
    windowHint: "التنبيه بلا نافذة تقييم مخزنة، فلا يمكن قياس نتيجته من الشارت.",
    windowLoading: "جارٍ تحميل النافذة…",
    windowError: "تعذّرت قراءة النافذة.",
    equity: "الحقوق",
    balance: "الرصيد",
    unrealisedPnl: "الربح/الخسارة غير المحققة",
    openPositions: "المراكز المفتوحة",
    breaches: "خروقات الخطر",
    todayAlerts: "تنبيهات اليوم على هذا الحساب",
    accountUnknownHint: "هذا الحساب غير مشمول بالقراءة الحية، فأرقامه غير معروفة — ولا تُخمَّن أبداً.",
    sourceLine: "المصدر",
  },
} as const;

const STATUS_LABEL: Record<string, [string, string]> = {
  open: ["Open", "مفتوح"],
  entered: ["Entered", "دخل"],
  won: ["Won", "رابح"],
  lost: ["Lost", "خاسر"],
  expired_open: ["Expired open", "منتهٍ مفتوحاً"],
  expired_untouched: ["Expired untouched", "منتهٍ بلا دخول"],
  indeterminate: ["Indeterminate", "غير محدد"],
  revoked: ["Revoked", "أُلغيت"],
};

const STATUS_COLOR: Record<string, string> = {
  open: "#3b82f6",
  entered: "#f59e0b",
  won: "#22c55e",
  lost: "#ef4444",
  expired_open: "#f59e0b",
  expired_untouched: "#64748b",
  indeterminate: "#a78bfa",
  revoked: "#64748b",
};

const CONDITION_LABEL: Record<string, [string, string]> = {
  entry_untouched: ["Entry range untouched", "نطاق الدخول لم يُلمس بعد"],
  expiry_alive: ["Expiry still alive", "الانتهاء ما زال حياً"],
  not_invalidated: ["Stop and targets still valid", "الوقف والهدفان ما زالا صالحين"],
  risk_lines_green: ["Risk lines green", "خطوط الخطر خضراء"],
  no_open_position: ["No open position on the symbol", "لا موضع مفتوح على الرمز نفسه"],
};

const REASON_LABEL: Record<string, [string, string]> = {
  entry_range_missing: ["entry range missing from the record", "نطاق الدخول غير موجود في السجل"],
  no_bars_after_issue: ["no bars after issue yet", "لا شموع بعد الإصدار بعد"],
  expiry_missing: ["expiry missing from the record", "وقت الانتهاء غير موجود في السجل"],
  stop_or_direction_missing: ["stop or direction missing", "الوقف أو الاتجاه غير موجود"],
  account_not_covered_by_live_read: [
    "account not covered by the live device read",
    "الحساب غير مشمول بالقراءة الحية من الجهاز",
  ],
  risk_read_unavailable: ["risk read unavailable", "قراءة المخاطر غير متاحة"],
  position_read_unavailable: ["position read unavailable", "قراءة المراكز غير متاحة"],
};

// The register polls lightly: alerts change slowly (a new alert every
// ~30 minutes, an outcome every ~5), while the countdown ticks locally.
const REGISTER_POLL_MS = 30_000;

function fmtPrice(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return Number(value.toFixed(6)).toString();
}

function fmtNum(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  return value.toFixed(digits);
}

function fmtUsd(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "—";
  const sign = value > 0 ? "+" : "";
  return `${sign}$${value.toFixed(2)}`;
}

function fmtDateTime(iso: string | null | undefined): string {
  const epoch = parseIsoUtc(iso);
  if (epoch === null) return "—";
  return `${new Date(epoch * 1000).toISOString().replace("T", " ").slice(0, 16)} UTC`;
}

function fmtDate(iso: string | null | undefined): string {
  const epoch = parseIsoUtc(iso);
  if (epoch === null) return "—";
  return new Date(epoch * 1000).toISOString().slice(0, 10);
}

/** Epoch seconds -> "Dec 8, 05:23 UTC" (window fields are epoch, not ISO). */
function fmtEpoch(epoch: number | null | undefined): string {
  if (epoch === null || epoch === undefined || !Number.isFinite(epoch)) return "—";
  return `${new Date(epoch * 1000).toISOString().replace("T", " ").slice(0, 16)} UTC`;
}

function startOfUtcDay(nowSec: number): number {
  return Math.floor(nowSec / 86400) * 86400;
}

interface WindowLoad {
  status: "loading" | "ready" | "error";
  payload: AlertWindowPayload | null;
  state: string;
  error?: string;
}

/** Snap an epoch to the nearest stored bar at or before it (markers must sit on a real bar). */
function snapToBar(
  bars: readonly { time: number }[],
  epoch: number | null,
): number | null {
  if (epoch === null) return null;
  let best: number | null = null;
  for (const bar of bars) {
    if (bar.time <= epoch) best = bar.time;
    else break;
  }
  if (best === null && bars.length) best = bars[0].time;
  return best;
}

function markersFor(
  record: AlertRecord,
  bars: readonly { time: number }[],
): SeriesMarker<UTCTimestamp>[] {
  const markers: SeriesMarker<UTCTimestamp>[] = [];
  const signal = snapToBar(bars, entryBarEpoch(record));
  if (signal !== null) {
    markers.push({
      time: signal as UTCTimestamp,
      position: "belowBar",
      color: SIGNAL_MARKER_COLOR,
      shape: "arrowUp",
      text: "S",
    });
  }
  const outcome = record.outcome;
  if (outcome) {
    const entry = snapToBar(bars, outcome.entry_bar ?? null);
    if (entry !== null) {
      markers.push({
        time: entry as UTCTimestamp,
        position: record.direction === "long" ? "belowBar" : "aboveBar",
        color: "#22c55e",
        shape: "circle",
        text: "E",
      });
    }
    const exit = snapToBar(bars, outcome.exit_bar ?? null);
    if (exit !== null) {
      markers.push({
        time: exit as UTCTimestamp,
        position: record.direction === "long" ? "aboveBar" : "belowBar",
        color: outcome.status === "won" ? "#22c55e" : "#ef4444",
        shape: "circle",
        text: "X",
      });
    }
  }
  return markers;
}

function readinessChipColor(overall: ReadinessResult["overall"]): string {
  if (overall === "ready") return "#22c55e";
  if (overall === "not_ready") return "#ef4444";
  return "#64748b";
}

function conditionChipColor(state: string): string {
  if (state === "pass") return "#22c55e";
  if (state === "fail") return "#ef4444";
  return "#64748b";
}

// ---------------------------------------------------------------- card

function ReadinessCard({
  readiness,
  lang,
}: {
  readiness: ReadinessResult;
  lang: Language;
}) {
  const t = T[lang];
  const rtl = isRtl(lang);
  const overallLabel =
    readiness.overall === "ready"
      ? t.ready
      : readiness.overall === "not_ready"
        ? t.notReady
        : t.unknown;
  return (
    <div
      className="rounded-md border p-3"
      style={{
        borderColor: readinessChipColor(readiness.overall),
        backgroundColor: "color-mix(in srgb, currentColor 4%, transparent)",
      }}
      aria-label={`${t.readiness}: ${overallLabel}`}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold">{t.readiness}</span>
        <StateChip label={overallLabel} color={readinessChipColor(readiness.overall)} />
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {READINESS_CONDITIONS.map((code) => {
          const state = readiness.conditions[code];
          const label =
            CONDITION_LABEL[code][rtl ? 1 : 0] ?? code;
          const reason = readiness.reasons?.[code];
          const reasonLabel = reason
            ? REASON_LABEL[reason]?.[rtl ? 1 : 0] ?? reason
            : null;
          const stateLabel =
            state === "pass"
              ? t.ready
              : state === "fail"
                ? t.notReady
                : reasonLabel
                  ? `${t.unknown} — ${reasonLabel}`
                  : t.unknown;
          return (
            <StateChip
              key={code}
              label={`${label} — ${stateLabel}`}
              color={conditionChipColor(state)}
            />
          );
        })}
      </div>
    </div>
  );
}

function OutcomeBlock({
  record,
  lang,
}: {
  record: AlertRecord;
  lang: Language;
}) {
  const t = T[lang];
  const rtl = isRtl(lang);
  const outcome = record.outcome;
  if (!outcome) return null;
  const statusLabel = STATUS_LABEL[outcome.status]?.[rtl ? 1 : 0] ?? outcome.status;
  const rText = formatAlertR(outcome.r);
  return (
    <div className="rounded-md border p-3" style={{ borderColor: STATUS_COLOR[outcome.status] ?? "var(--border)" }}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-semibold">{t.outcome}</span>
        <StateChip label={statusLabel} color={STATUS_COLOR[outcome.status] ?? "#64748b"} />
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <span>
          <b>{rText}</b>
        </span>
        {outcome.realised_r !== null && outcome.realised_r !== undefined && (
          <span className="text-muted-foreground">
            {t.realisedR}: {formatAlertR(outcome.realised_r)}
          </span>
        )}
        {outcome.unrealised_r !== null && outcome.unrealised_r !== undefined && (
          <span className="text-muted-foreground">
            {t.unrealisedR}: {formatAlertR(outcome.unrealised_r)}
          </span>
        )}
        {outcome.entry_price !== null && outcome.entry_price !== undefined && (
          <span className="text-muted-foreground">
            {t.entryPrice}: {fmtPrice(outcome.entry_price)}
          </span>
        )}
        {outcome.exit_price !== null && outcome.exit_price !== undefined && (
          <span className="text-muted-foreground">
            {t.exitPrice}: {fmtPrice(outcome.exit_price)}
          </span>
        )}
        {outcome.decided_at && (
          <span className="text-muted-foreground">
            {t.decided}: {fmtDateTime(outcome.decided_at)}
          </span>
        )}
        {outcome.entry_bar !== null && outcome.entry_bar !== undefined && (
          <span className="text-muted-foreground">
            {t.entryBar}: {fmtEpoch(outcome.entry_bar)}
          </span>
        )}
        {outcome.exit_bar !== null && outcome.exit_bar !== undefined && (
          <span className="text-muted-foreground">
            {t.exitBar}: {fmtEpoch(outcome.exit_bar)}
          </span>
        )}
      </div>
      <div className="mt-1 text-xs text-muted-foreground">
        {outcome.gap_entry && <span>{t.gapEntry}. </span>}
        {outcome.no_tp && <span>{t.noTp}. </span>}
        {outcome.status === "expired_open" && (
          <span>{t.unrealised}. </span>
        )}
        {(outcome.status === "won" || outcome.status === "lost") && (
          <span>{t.realised}. </span>
        )}
        {outcome.path && outcome.path.length > 0 && (
          <span>
            {t.path}: {outcome.path.join(" ← ")}
          </span>
        )}
        {outcome.measured_from && (
          <span>
            {" · "}
            {t.measuredFrom}: {outcome.measured_from.venue} {outcome.measured_from.symbol}{" "}
            {outcome.measured_from.timeframe} ({outcome.measured_from.bars} {t.barsUnit})
          </span>
        )}
      </div>
    </div>
  );
}

function AlertCard({
  entry,
  alias,
  lang,
  truth,
  riskBreaches,
  windowLoad,
  onEnsureWindow,
  expanded,
  onToggle,
  allEntries,
}: {
  entry: AlertRegisterEntry;
  alias?: string;
  lang: Language;
  truth: ExecutionTruthView | null;
  riskBreaches: number | null;
  windowLoad: WindowLoad | undefined;
  onEnsureWindow: (alertId: string) => void;
  expanded: boolean;
  onToggle: () => void;
  allEntries: AlertRegisterEntry[];
}) {
  const record = entry.payload;
  const t = T[lang];
  const rtl = isRtl(lang);
  const [nowSec, setNowSec] = useState(() => Math.floor(Date.now() / 1000));
  const [tab, setTab] = useState<"analysis" | "execution" | "daily">("execution");

  // The countdown ticks locally every second — the register polls the
  // mirror only every 30s, so a ticking card costs no traffic.
  useEffect(() => {
    const id = window.setInterval(() => setNowSec(Math.floor(Date.now() / 1000)), 1000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (expanded) onEnsureWindow(record.alert_id);
  }, [expanded, record.alert_id, onEnsureWindow]);

  const bars = windowLoad?.payload?.bars ?? [];
  const covered =
    truth !== null &&
    String(truth.account.login) === (record.account ?? "").trim();
  const positionOpen = covered
    ? truth.positions.some(
        (p) => p.symbol.toUpperCase() === record.symbol.toUpperCase(),
      )
    : null;
  const readiness =
    record.status === "open"
      ? computeDisplayReadiness(record, bars, {
          now: nowSec,
          accountCovered: covered,
          riskBreaches,
          positionOpen,
        })
      : null;

  const countdown = formatCountdown(record.expires_at, nowSec);
  const statusLabel = STATUS_LABEL[record.status]?.[rtl ? 1 : 0] ?? record.status;
  const statusColor = STATUS_COLOR[record.status] ?? "#64748b";
  const dirLabel = record.direction === "long" ? t.long : t.short;
  const ev = record.reason;
  const ref = record.bar_window_ref;
  const todayStart = startOfUtcDay(nowSec);
  const todayCount = allEntries.filter(
    (e) =>
      (e.payload.account ?? "").trim() === (record.account ?? "").trim() &&
      (parseIsoUtc(e.payload.issued_at) ?? 0) >= todayStart,
  ).length;
  const windowState = windowLoad?.state ?? "missing";

  const summary = (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={expanded}
      className="w-full text-left rtl:text-right"
      style={{ fontFamily: ff(lang) }}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <b className="text-sm">
            {record.symbol} {record.strategy_id} {dirLabel}
          </b>
          {alias && <StateChip label={alias} color="#c9a227" />}
          <StateChip label={statusLabel} color={statusColor} />
          <StateChip
            label={
              record.status === "open" || record.status === "entered"
                ? `${t.expires}: ${countdown.text}`
                : `${t.decided}: ${fmtDate(record.outcome?.decided_at ?? record.issued_at)}`
            }
            color={countdown.expired ? "#ef4444" : "#64748b"}
          />
        </div>
        <span className="text-xs text-muted-foreground" aria-hidden="true">
          {expanded ? "▲" : "▼"}
        </span>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span>
          {t.entryRange}: {fmtPrice(record.entry_range[0])}–{fmtPrice(record.entry_range[1])}
        </span>
        <span>
          {t.stop}: {fmtPrice(record.stop_loss)}
        </span>
        <span>
          {t.tp1}: {fmtPrice(record.take_profit_1)}
        </span>
        <span>
          {t.tp2}: {fmtPrice(record.take_profit_2)}
        </span>
        <span>
          {t.lots}: {Number.isFinite(record.lots) ? fmtNum(record.lots, 2) : t.unknown}
        </span>
        <span>
          {t.risk}: {Number.isFinite(record.risk_usd) ? fmtUsd(record.risk_usd) : t.unknown}
        </span>
        <span>
          {t.decision}: {ev?.decision ?? t.unknown}
        </span>
        {record.outcome && (
          <span>
            <b style={{ color: "var(--foreground)" }}>{formatAlertR(record.outcome.r)}</b>
          </span>
        )}
      </div>
      <div className="mt-1 text-[11px] text-muted-foreground">
        {t.issued}: {fmtDateTime(record.issued_at)} · {t.account}: {alias ?? record.account} · {t.venue}: {record.venue}
      </div>
    </button>
  );

  if (!expanded) {
    return (
      <Card className="p-3">
        {summary}
        {readiness && (
          <div className="mt-2">
            <ReadinessCard readiness={readiness} lang={lang} />
          </div>
        )}
      </Card>
    );
  }

  const lines = alertChartLines(record);
  const markers = markersFor(record, bars);

  return (
    <Card className="p-3">
      {summary}
      <Tab
        tabs={[
          { id: "analysis", label: t.analysis },
          { id: "execution", label: t.execution },
          { id: "daily", label: t.daily },
        ]}
        active={tab}
        onChange={(id) => setTab(id as "analysis" | "execution" | "daily")}
        lang={lang}
      />

      <div className="mt-3">
        {tab === "analysis" && (
          <div className="grid gap-2 sm:grid-cols-2">
            <div className="rounded-md border p-3 text-xs">
              <SectionLabel lang={lang}>{t.decision}</SectionLabel>
              <div className="mt-1 space-y-1">
                <div>
                  {t.decision}: {ev?.decision ?? "—"}
                </div>
                {record.condition && (
                  <div>
                    {t.condition}: {record.condition}
                  </div>
                )}
                {record.invalidation && (
                  <div>
                    {t.invalidation}: {record.invalidation}
                  </div>
                )}
                {ev?.gates_passed !== undefined && ev?.gates_passed !== null && (
                  <div>
                    {t.gates}: {ev.gates_passed}
                  </div>
                )}
                {ev?.family && (
                  <div>
                    {t.family}: {ev.family}
                  </div>
                )}
              </div>
            </div>
            <div className="rounded-md border p-3 text-xs">
              <SectionLabel lang={lang}>{t.analysis}</SectionLabel>
              <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-1">
                <span>{t.ev}</span>
                <b>{fmtNum(ev?.expected_value_r, 4)}</b>
                <span>{t.pf}</span>
                <b>{fmtNum(ev?.profit_factor, 3)}</b>
                <span>{t.trades}</span>
                <b>{ev?.trades ?? "—"}</b>
                <span>{t.oos}</span>
                <b>{fmtNum(ev?.oos_ev_r, 4)}</b>
                <span>{t.wf}</span>
                <b>{ev?.walkforward ?? "—"}</b>
                <span>{t.survival}</span>
                <b>{fmtNum(ev?.survival, 3)}</b>
                <span>{t.sensEv}</span>
                <b>{fmtNum(ev?.sensitivity_ev_r, 4)}</b>
                <span>{t.sensPf}</span>
                <b>{fmtNum(ev?.sensitivity_pf, 3)}</b>
              </div>
            </div>
          </div>
        )}

        {tab === "execution" && (
          <div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <StateChip
                label={
                  windowState === "fresh"
                    ? t.windowFresh
                    : windowState === "stale"
                      ? t.windowStale
                      : t.windowMissing
                }
                color={
                  windowState === "fresh"
                    ? "#22c55e"
                    : windowState === "stale"
                      ? "#f59e0b"
                      : "#64748b"
                }
              />
              <span className="text-muted-foreground">
                {record.venue} · {record.symbol} · {record.timeframe} · {bars.length} {t.barsUnit}
                {windowLoad?.payload &&
                  ` · ${fmtEpoch(windowLoad.payload.window_start)} – ${fmtEpoch(windowLoad.payload.window_end)}`}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
              <span>
                {t.entry}: {fmtPrice(record.entry)}
              </span>
              <span>
                {t.slDistance}: {fmtPrice(record.sl_distance)}
              </span>
              <span>
                {t.stop}: {fmtPrice(record.stop_loss)}
              </span>
              <span>
                {t.tp1}: {fmtPrice(record.take_profit_1)}
              </span>
              <span>
                {t.tp2}: {fmtPrice(record.take_profit_2)}
              </span>
            </div>
            {windowLoad?.status === "loading" && (
              <div className="mt-2 text-xs text-muted-foreground">{t.windowLoading}</div>
            )}
            {windowLoad?.status === "error" && (
              <div className="mt-2 text-xs text-red-500">{t.windowError}</div>
            )}
            {windowLoad?.status === "ready" && windowLoad.payload && (
              <div className="mt-2">
                <AlertWindowChart
                  bars={windowLoad.payload.bars}
                  lines={lines}
                  markers={markers}
                  timeframe={record.timeframe}
                  rtl={rtl}
                  resetKey={record.alert_id}
                />
              </div>
            )}
            {windowState === "missing" && (
              <div className="mt-2 text-xs text-muted-foreground">{t.windowHint}</div>
            )}
            {readiness && (
              <div className="mt-3">
                <ReadinessCard readiness={readiness} lang={lang} />
              </div>
            )}
            {record.outcome && (
              <div className="mt-3">
                <OutcomeBlock record={record} lang={lang} />
              </div>
            )}
          </div>
        )}

        {tab === "daily" && (
          <div className="grid gap-2 sm:grid-cols-2">
            <div className="rounded-md border p-3 text-xs">
              <SectionLabel lang={lang}>{t.daily}</SectionLabel>
              {!covered && (
                <div className="mt-1 text-muted-foreground">{t.accountUnknownHint}</div>
              )}
              {covered && truth && (
                <div className="mt-1 grid grid-cols-2 gap-x-3 gap-y-1">
                  <span>{t.account}</span>
                  <b>{String(truth.account.login)}</b>
                  <span>{t.equity}</span>
                  <b>{fmtUsd(truth.account.equity)}</b>
                  <span>{t.balance}</span>
                  <b>{fmtUsd(truth.account.balance)}</b>
                  <span>{t.unrealisedPnl}</span>
                  <b>{fmtUsd(truth.metrics.unrealized_pnl)}</b>
                  <span>{t.openPositions}</span>
                  <b>{truth.positions.length}</b>
                  <span>{t.breaches}</span>
                  <b>{riskBreaches === null ? t.unknown : String(riskBreaches)}</b>
                  <span>{t.todayAlerts}</span>
                  <b>{todayCount}</b>
                </div>
              )}
            </div>
            <div className="rounded-md border p-3 text-xs">
              <SectionLabel lang={lang}>{t.sourceLine}</SectionLabel>
              <div className="mt-1 space-y-1 text-muted-foreground">
                <div>
                  {t.issued}: {fmtDateTime(record.issued_at)}
                </div>
                <div>
                  {t.windowRef}: {ref?.from ?? "—"} – {ref?.to ?? "—"} ({ref?.bars ?? 0} {t.barsUnit})
                </div>
                {record.entry_bar_time && (
                  <div>
                    {t.entryBar}: {fmtDateTime(record.entry_bar_time)}
                  </div>
                )}
                <div>
                  {t.venue}: {record.venue} · {record.symbol} · {record.timeframe}
                </div>
              </div>
            </div>
          </div>
        )}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- page

export default function AlertsPage({ lang }: { lang: Language }) {
  const t = T[lang];
  const rtl = isRtl(lang);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [entries, setEntries] = useState<AlertRegisterEntry[]>([]);
  const [truth, setTruth] = useState<ExecutionTruthView | null>(null);
  const [riskBreaches, setRiskBreaches] = useState<number | null>(null);
  const [windows, setWindows] = useState<Record<string, WindowLoad>>({});
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [symbolFilter, setSymbolFilter] = useState("");
  const [venueFilter, setVenueFilter] = useState("");
  const [strategyFilter, setStrategyFilter] = useState("");
  const firstLoadRef = useRef(true);
  const windowRequestedRef = useRef<Set<string>>(new Set());

  // The register + the live reads load together. A failed mirror read is
  // an error, never a silent empty register — nothing is shown rather
  // than stale or invented cards. The live reads are best-effort: when
  // the truth endpoint is not live, the page keeps the register and the
  // cards show غير معروف for the account figures.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (firstLoadRef.current) setLoading(true);
      setError(null);
      const [alerts, truthRes, riskRes] = await Promise.all([
        api.getAlerts({ limit: 500 }),
        api.getExecutionTruth(),
        api.getRiskState(),
      ]);
      if (cancelled) return;
      firstLoadRef.current = false;
      if (!alerts.ok) {
        setError(alerts.error ?? "Mirror unavailable");
        setLoading(false);
        return;
      }
      setEntries(alerts.data.alerts ?? []);
      setTruth(truthRes.ok && truthRes.source === "live" ? truthRes.data : null);
      setRiskBreaches(riskRes.ok ? riskRes.data.breaches.length : null);
      setLoading(false);
    })();
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  // Light poll: alerts change slowly (a new alert every ~30 minutes, an
  // outcome every ~5), and the countdown ticks locally, so the register
  // refreshes every 30s without ever flashing a loader.
  useEffect(() => {
    const id = window.setInterval(() => {
      if (!document.hidden) setAttempt((a) => a + 1);
    }, REGISTER_POLL_MS);
    return () => window.clearInterval(id);
  }, []);

  const ensureWindow = useCallback((alertId: string) => {
    if (windowRequestedRef.current.has(alertId)) return;
    windowRequestedRef.current.add(alertId);
    setWindows((prev) => ({
      ...prev,
      [alertId]: { status: "loading", payload: null, state: "missing" },
    }));
    void (async () => {
      const res = await api.getAlertWindow(alertId);
      if (!res.ok) {
        windowRequestedRef.current.delete(alertId);
        setWindows((prev) => ({
          ...prev,
          [alertId]: { status: "error", payload: null, state: "missing", error: res.error },
        }));
        return;
      }
      setWindows((prev) => ({
        ...prev,
        [alertId]: {
          status: "ready",
          payload: res.data.payload ?? null,
          state: res.data.state ?? "missing",
        },
      }));
    })();
  }, []);

  const symbols = [...new Set(entries.map((e) => e.payload.symbol))].sort();
  const venues = [...new Set(entries.map((e) => e.payload.venue))].sort();
  const strategies = [...new Set(entries.map((e) => e.payload.strategy_id))].sort();

  const filtered = entries.filter(
    (e) =>
      (!symbolFilter || e.payload.symbol === symbolFilter) &&
      (!venueFilter || e.payload.venue === venueFilter) &&
      (!strategyFilter || e.payload.strategy_id === strategyFilter),
  );
  const groups = groupAlerts(filtered);
  const aliases = accountAliases(entries);

  const selectClass =
    "rounded-md border bg-card px-2 py-1 text-xs text-foreground";

  return (
    <div className="space-y-4" dir={rtl ? "rtl" : "ltr"}>
      <PageHeader
        title={t.title}
        subtitle={t.sub}
        lang={lang}
        actions={
          <div className="flex items-center gap-2">
            {!loading && !error && (
              <StateChip label={t.live} color="#22c55e" />
            )}
            <button
              type="button"
              onClick={() => setAttempt((a) => a + 1)}
              className="rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-muted"
              style={{ fontFamily: ff(lang) }}
            >
              {t.refresh}
            </button>
          </div>
        }
      />

      {loading && entries.length === 0 && <LoadingState label={t.loading} lang={lang} />}

      {!loading && error && (
        <>
          <ErrorState
            title={t.loadErrorTitle}
            hint={`${t.loadErrorHint} ${error}`}
            lang={lang}
          />
          <div>
            <button
              type="button"
              onClick={() => setAttempt((a) => a + 1)}
              className="rounded-md border px-3 py-1.5 text-xs font-medium hover:bg-muted"
              style={{ fontFamily: ff(lang) }}
            >
              {t.retry}
            </button>
          </div>
        </>
      )}

      {!loading && !error && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-xs text-muted-foreground" htmlFor="alerts-symbol">
              {t.symbol}
            </label>
            <select
              id="alerts-symbol"
              className={selectClass}
              value={symbolFilter}
              onChange={(e) => setSymbolFilter(e.target.value)}
            >
              <option value="">{t.all}</option>
              {symbols.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
            <label className="text-xs text-muted-foreground" htmlFor="alerts-venue">
              {t.venue}
            </label>
            <select
              id="alerts-venue"
              className={selectClass}
              value={venueFilter}
              onChange={(e) => setVenueFilter(e.target.value)}
            >
              <option value="">{t.all}</option>
              {venues.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
            <label className="text-xs text-muted-foreground" htmlFor="alerts-strategy">
              {t.strategy}
            </label>
            <select
              id="alerts-strategy"
              className={selectClass}
              value={strategyFilter}
              onChange={(e) => setStrategyFilter(e.target.value)}
            >
              <option value="">{t.all}</option>
              {strategies.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>

          {entries.length === 0 && (
            <EmptyState title={t.noAlertsTitle} hint={t.noAlertsHint} lang={lang} />
          )}

          {entries.length > 0 && groups.new.length === 0 && groups.finished.length === 0 && (
            <EmptyState title={t.noMatchTitle} hint={t.noMatchHint} lang={lang} />
          )}

          {groups.new.length > 0 && (
            <section aria-label={t.newGroup} className="space-y-2">
              <SectionLabel lang={lang}>
                {t.newGroup} ({groups.new.length})
              </SectionLabel>
              {groups.new.map((entry) => (
                <AlertCard
                  key={entry.payload.alert_id}
                  entry={entry}
                  alias={aliases[String(entry.payload.account ?? "").trim()]}
                  lang={lang}
                  truth={truth}
                  riskBreaches={riskBreaches}
                  windowLoad={windows[entry.payload.alert_id]}
                  onEnsureWindow={ensureWindow}
                  expanded={expandedId === entry.payload.alert_id}
                  onToggle={() =>
                    setExpandedId((cur) =>
                      cur === entry.payload.alert_id ? null : entry.payload.alert_id,
                    )
                  }
                  allEntries={entries}
                />
              ))}
            </section>
          )}

          {groups.finished.length > 0 && (
            <section aria-label={t.finishedGroup} className="space-y-2">
              <SectionLabel lang={lang}>
                {t.finishedGroup} ({groups.finished.length})
              </SectionLabel>
              {groups.finished.map((entry) => (
                <AlertCard
                  key={entry.payload.alert_id}
                  entry={entry}
                  alias={aliases[String(entry.payload.account ?? "").trim()]}
                  lang={lang}
                  truth={truth}
                  riskBreaches={riskBreaches}
                  windowLoad={windows[entry.payload.alert_id]}
                  onEnsureWindow={ensureWindow}
                  expanded={expandedId === entry.payload.alert_id}
                  onToggle={() =>
                    setExpandedId((cur) =>
                      cur === entry.payload.alert_id ? null : entry.payload.alert_id,
                    )
                  }
                  allEntries={entries}
                />
              ))}
            </section>
          )}
        </>
      )}
    </div>
  );
}
