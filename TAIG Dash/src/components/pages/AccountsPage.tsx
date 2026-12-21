import { lazy, Suspense, useEffect, useMemo, useState } from "react";
import type {
  AccountRow,
  Mt5RegistrationResult,
  Mt5AccountType,
  KnownMt5Server,
  AccountDecisionDeskView,
  AccountRiskPolicyLimits,
  AccountTradingWindows,
  AccountLearningRecord,
  AccountRegistrationResult,
  ChallengePolicyRecord,
  ForTradersAccountType,
  Language,
  OnboardingApproval,
  OnboardingCandidate,
  OnboardingDiscovery,
  OnboardingReport,
  OnboardingScanView,
  OnboardingTournamentTemplate,
  StrategyContract,
} from "../../types";
import {
  Btn,
  Card,
  EmptyState,
  LoadingState,
  PageHeader,
  SectionLabel,
  StateChip,
  UnreachableState,
  ff,
  fd,
  serverText,
} from "../ui/shared";
import { ErrorState } from "../../design";
import ChallengeManager from "./ChallengeManager";
// Site completion: execution + paper live INSIDE the account page
// (trades tab / desk tab), scoped to the selected account -- no
// separate nav tabs, no logic change in either surface.
const ExecutionCenterPage = lazy(() => import("./ExecutionCenterPage"));
const PaperWorkflowPage = lazy(() => import("./PaperWorkflowPage"));
import { toneColors } from "../../design/tokens";
import { useData, api } from "../../lib/useData";
import {
  latestGrantRequest,
  liveStartControlVisible,
} from "../../lib/liveTrading";
import {
  classifyWednesdayCycle,
  currentWednesdayCycleWindowFor,
} from "../../lib/wednesdayCycle";
import { currentMonthlyCycleWindowFor } from "../../lib/monthlyCycle";
import {
  effectiveProgram,
  isMonthlyClashProgram,
  isWednesdayProgram,
  selectWindowPolicy,
  timelineStatusForPolicies,
} from "../../lib/accountProgram";
import {
  diffRiskPolicyLimits,
  riskPolicyResetDropsOnePosition,
} from "../../lib/riskPolicy";

// Venue identity is not uniform -- an MT5 account is addressed by (login,
// server) because the same login on another server is a different account,
// while a CEX account is (venue, login) with a passphrase only on OKX. The form
// must ask for exactly the fields the backend will require, or a submission
// fails after the operator has typed a secret.
const VENUES = ["mt5", "binance", "okx", "bybit"] as const;
type Venue = (typeof VENUES)[number];

const VENUE_FIELDS: Record<Venue, { key: string; secret: boolean; required: boolean }[]> = {
  mt5: [
    { key: "login", secret: false, required: true },
    { key: "password", secret: true, required: true },
    { key: "server", secret: false, required: true },
  ],
  binance: [
    { key: "api_key", secret: false, required: true },
    { key: "api_secret", secret: true, required: true },
  ],
  okx: [
    { key: "api_key", secret: false, required: true },
    { key: "api_secret", secret: true, required: true },
    { key: "passphrase", secret: true, required: true },
  ],
  bybit: [
    { key: "api_key", secret: false, required: true },
    { key: "api_secret", secret: true, required: true },
  ],
};

const VENUE_LABEL: Record<string, string> = {
  mt5: "MT5",
  binance: "Binance",
  okx: "OKX",
  bybit: "Bybit",
};

// Venue values arrive from the API in mixed case ("MT5" from a direct DB
// insert, "mt5" from the onboarding flow); normalise before any comparison
// or lookup so one venue never splits into two.
const venueKey = (venue: string | undefined | null): string =>
  (venue ?? "").trim().toLowerCase();

// The monthly competition is the user's explicit default: it is named for
// its month and runs to ~21:00 UTC on the month's last day, so after that
// the next month's Clash is the default.
const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
const monthlyClashNameFor = (now: Date): string => {
  const closes = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() + 1, 0, 21));
  const afterClose = now.getTime() > closes.getTime();
  const month = afterClose ? (now.getUTCMonth() + 1) % 12 : now.getUTCMonth();
  return `${MONTH_NAMES[month]} Clash`;
};

type Source = "mt5" | "cex";
type AccountKind = "real" | "demo" | "challenge";

const isForTradersProvider = (value: string) =>
  ["fortraders", "fortradersltd", "fttrading", "fttradingltd"].includes(
    value.replace(/[^a-z]/gi, "").toLowerCase(),
  );

// Instruments are derived from the competition type, never typed: a monthly
// Clash activates the provider's Forex + indices + crypto + metal (the live
// policy's allow-list count is shown when known); Wednesday Clash is
// Forex-only with an empty allow-list (fail-closed).
const derivedInstrumentsFor = (
  programName: string,
  english: boolean,
  symbolCount?: number,
): string => {
  if (/wednesday/i.test(programName)) {
    return english
      ? "Forex only · no symbols allow-listed (fail-closed)"
      : "فوركس فقط · بلا رموز مسموحة (رفض مغلق)";
  }
  if (/clash/i.test(programName)) {
    return symbolCount
      ? english
        ? `${symbolCount} symbols · Forex + indices + crypto + metal`
        : `${symbolCount} رمزاً · فوركس + مؤشرات + كريبتو + معدن`
      : english
        ? "Forex + indices + crypto + metal"
        : "فوركس + مؤشرات + كريبتو + معدن";
  }
  return "—";
};

// The competition window the form submits, derived from the type -- never
// typed. Monthly: the 1st 12:00 UTC to the last day 21:00 UTC of the
// default month. Wednesday: the cycle in progress (Wed 14:00 for 24 hours) when
// one is in progress, else the coming Wednesday 14:00.
const pad2 = (n: number) => String(n).padStart(2, "0");
const isoLocal = (d: Date) =>
  `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
type CompetitionType = "monthly" | "wednesday";
const competitionWindowFor = (
  type: CompetitionType,
  now: Date,
): { from: string; until: string | null } => {
  // Wednesday: the cycle in progress when one is in progress, else the
  // coming Wednesday — the window rule lives in lib/wednesdayCycle
  // (single source of truth with the list grouping below), not here.
  // The coming window alone would send Dec 9 during the Dec 2 cycle,
  // and the server refuses an unpublished event size instead of
  // guessing one (HTTP 400), so the form must use the current cycle.
  if (type === "wednesday") return currentWednesdayCycleWindowFor(now);
  // Monthly: the cycle in progress, or the coming month once this one
  // has closed -- the window rule lives in lib/monthlyCycle (single
  // source of truth), not here. The window is UTC with its zone stated
  // explicitly (Dec 1 12:00+00:00 to Dec 31 21:00+00:00); a naive
  // "10:00" start is how December was recorded 2h early.
  return currentMonthlyCycleWindowFor(now);
};
const competitionProgramFor = (type: CompetitionType, now: Date): string => {
  if (type === "wednesday") return "Wednesday Clash";
  return monthlyClashNameFor(now);
};

const isVerifiedForTradersScan = (report: OnboardingReport) =>
  report.identity.provider_basis === "probe" &&
  isForTradersProvider(report.identity.provider) &&
  report.verification.status === "verified" &&
  report.kind_confirmed &&
  report.approval.allowed &&
  !report.approval.requires_acknowledgement;

const PROGRAM_TYPE_LABEL: Record<
  ForTradersAccountType["program_type"],
  { en: string; ar: string }
> = {
  tournament: { en: "Tournament", ar: "مسابقة" },
  challenge: { en: "Challenge", ar: "تحدٍّ" },
  funded: { en: "Funded / instant", ar: "ممول / فوري" },
};

type ChallengePolicyOption = {
  key: string;
  provider: string;
  program: string;
  server: string;
  policies: ChallengePolicyRecord[];
};

const SOURCE_LABEL: Record<Source, { en: string; ar: string }> = {
  mt5: { en: "MT5 — broker account", ar: "MT5 — حساب وسيط" },
  cex: { en: "CEX — crypto exchange", ar: "CEX — منصة عملات رقمية" },
};

const KIND_LABEL: Record<AccountKind, { en: string; ar: string }> = {
  real: { en: "Real account", ar: "حساب حقيقي" },
  demo: { en: "Demo account", ar: "حساب تجريبي" },
  challenge: { en: "Challenge / funded", ar: "حساب تحدٍّ / تمويل" },
};

const KIND_COLOR: Record<string, string> = {
  real: "#22c55e",
  demo: "#38bdf8",
  challenge: "#a78bfa",
  unknown: "#f59e0b",
};

const MT5_COMPATIBILITY_LABEL: Record<string, { en: string; ar: string }> = {
  mt5_outside_us: { en: "MT5 documented outside the US", ar: "MT5 موثق خارج الولايات المتحدة" },
  event_specific: { en: "event-specific; verify in the event", ar: "حسب الفعالية؛ تحقق من تفاصيلها" },
  unconfirmed: { en: "not confirmed for MT5", ar: "توافق MT5 غير مؤكد" },
  not_mt5: { en: "not an MT5 product", ar: "ليس منتج MT5" },
};

const REFUSAL_LABEL: Record<string, { en: string; ar: string }> = {
  challenge_requires_binding: {
    en: "A challenge account needs a recorded binding. A server name is not evidence.",
    ar: "حساب التحدّي يحتاج ربطاً مسجّلاً. اسم الخادم ليس دليلاً.",
  },
  challenge_requires_policy: {
    en: "The binding names a program with no policy in force, so its terms are unknown.",
    ar: "الربط يشير إلى برنامج بلا سياسة سارية، لذا شروطه غير معروفة.",
  },
};

const UNCERTAINTY_LABEL: Record<string, { en: string; ar: string }> = {
  probe_unavailable: { en: "No read-only probe ran", ar: "لم يُشغَّل فحص للقراءة فقط" },
  credentials_not_verified: { en: "Credentials were not verified", ar: "لم تُتحقَّق بيانات الاعتماد" },
  account_kind_unconfirmed: { en: "Account kind is declared, not confirmed", ar: "نوع الحساب مُعلَن وليس مؤكداً" },
  trade_permission_unknown: { en: "Trade permission is unknown", ar: "صلاحية التداول غير معروفة" },
  login_corrected_by_probe: { en: "The venue corrected the login", ar: "صحّحت المنصة رقم الحساب" },
  server_corrected_by_probe: { en: "The venue corrected the server", ar: "صحّحت المنصة اسم الخادم" },
  risk_rules_unknown: { en: "Risk rules are unknown", ar: "قواعد المخاطر غير معروفة" },
};

const TERM_LABEL: Record<string, { en: string; ar: string }> = {
  profit_target: { en: "profit target", ar: "هدف الربح" },
  daily_loss_limit: { en: "daily loss limit", ar: "حد الخسارة اليومي" },
  max_drawdown: { en: "max drawdown", ar: "أقصى تراجع" },
  minimum_trading_days: { en: "min trading days", ar: "أقل عدد أيام تداول" },
  max_leverage: { en: "max leverage", ar: "أقصى رافعة" },
  account_size: { en: "account size", ar: "حجم الحساب" },
  drawdown_type: { en: "drawdown type", ar: "نوع التراجع" },
  policy_version: { en: "policy version", ar: "إصدار السياسة" },
  server: { en: "policy server", ar: "خادم السياسة" },
};

// Machine vocabulary the backend returns as codes. The chip still shows the
// code's meaning in the reader's language, so an operator never has to know
// what "unverified" or "policy" means in English.
const VERIFICATION_LABEL: Record<string, { en: string; ar: string }> = {
  verified: { en: "VERIFIED", ar: "مُتحقَّق" },
  failed: { en: "VERIFICATION FAILED", ar: "فشل التحقق" },
  unverified: { en: "UNVERIFIED", ar: "غير مُتحقَّق" },
};

const CONFIDENCE_LABEL: Record<string, { en: string; ar: string }> = {
  verified: { en: "verified before", ar: "موثّق سابقاً" },
  policy: { en: "policy catalog", ar: "دليل السياسات" },
  registered: { en: "provider registry", ar: "سجل المزوّدين" },
};

const PERMISSION_LABEL: Record<string, { en: string; ar: string }> = {
  read: { en: "read", ar: "القراءة" },
  trade: { en: "trade", ar: "التداول" },
  withdraw: { en: "withdraw", ar: "السحب" },
};

const PERMISSION_VALUE_LABEL: Record<string, { en: string; ar: string }> = {
  verified: { en: "verified", ar: "مُتحقَّقة" },
  allowed_by_broker: { en: "allowed by broker", ar: "مسموحة من الوسيط" },
  allowed: { en: "allowed", ar: "مسموحة" },
  denied: { en: "denied", ar: "مرفوضة" },
  unknown: { en: "unknown", ar: "غير معروفة" },
  unverified: { en: "unverified", ar: "غير مُتحقَّقة" },
};

// Per-trade execution table (Mohamed's standing review requirement):
// for each closed trip of THIS account -- who executed it, which
// strategy, and which management manages it. Attribution comes from
// the device round-trips read; a trip without a strategy is named
// manual/unattributed, never claimed as system execution.
function AccountExecutionTable({ lang, accountId }: { lang: Language; accountId: string }) {
  const en = lang === "en";
  const [trips, setTrips] = useState<{ loading: boolean; rows: import("../../lib/api").DeviceRoundTrip[] }>(
    { loading: true, rows: [] },
  );
  useEffect(() => {
    let cancelled = false;
    setTrips({ loading: true, rows: [] });
    void api.getDeviceRoundTrips(accountId, 50).then((res) => {
      if (!cancelled) setTrips({ loading: false, rows: res.data?.round_trips ?? [] });
    });
    return () => { cancelled = true; };
  }, [accountId]);
  const rows = trips.rows;
  const executorLabel = (code?: string) =>
    code === "system_engine"
      ? en ? "System — account engine" : "النظام — محرك الحساب"
      : en ? "Manual / unattributed" : "يدوي / غير منسوب";
  const managementLabel = (code?: string) =>
    code === "governed_desk"
      ? en ? "Governed desk (risk + governance)" : "المكتب المحوكم (مخاطر وحوكمة)"
      : en ? "Manual management" : "إدارة يدوية";
  return (
    <Card className="glass-panel" style={{ marginBottom: "1rem" }}>
      <SectionLabel lang={lang}>
        {en ? "PER-TRADE EXECUTION — THIS ACCOUNT ONLY" : "جدول تنفيذ كل صفقة — هذا الحساب فقط"}
      </SectionLabel>
      {trips.loading ? (
        <LoadingState lang={lang} label={en ? "Loading trades…" : "جارٍ تحميل الصفقات…"} />
      ) : rows.length === 0 ? (
        <EmptyState
          lang={lang}
          title={en ? "No closed trades read for this account" : "لا صفقات مغلقة مقروءة لهذا الحساب"}
          hint={en
            ? "Trades are read live from the device per account and never combined; nothing is fabricated when the device cannot be reached."
            : "تُقرأ الصفقات مباشرة من الجهاز لكل حساب على حدة دون جمع؛ ولا يُختلق شيء عند تعذر الوصول إلى الجهاز."}
        />
      ) : (
        <div style={{ overflowX: "auto", marginTop: 10 }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.76rem", fontFamily: ff(lang) }}>
            <thead>
              <tr>
                {(en
                  ? ["Trade", "Symbol", "Side", "Qty", "Net", "Executor", "Strategy", "Management", "Closed"]
                  : ["الصفقة", "الرمز", "الاتجاه", "الحجم", "الصافي", "المنفذ", "الاستراتيجية", "الإدارة", "الإغلاق"]
                ).map((h) => (
                  <th key={h} style={{ textAlign: "start", padding: "6px 8px", borderBottom: "1px solid var(--border)", color: "var(--muted-foreground)", whiteSpace: "nowrap" }}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((trip) => (
                <tr key={trip.round_trip_id ?? trip.trip_number}>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)" }}>#{trip.trip_number}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)" }}>{trip.symbol}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)" }}>{trip.side}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)" }}>{trip.quantity ?? "—"}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)", color: (trip.net_true ?? 0) < 0 ? "#ef4444" : "#22c55e" }}>
                    {trip.net_true == null ? "—" : `${trip.net_true >= 0 ? "+" : ""}${trip.net_true.toFixed(2)}`}
                  </td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)", whiteSpace: "nowrap" }}>{executorLabel(trip.executor)}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)", whiteSpace: "nowrap" }}>{trip.strategy_id ?? (en ? "none — manual" : "لا استراتيجية — يدوية")}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)", whiteSpace: "nowrap" }}>{managementLabel(trip.management)}</td>
                  <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)", whiteSpace: "nowrap" }}>{trip.closed_at ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

// Operator-only Bybit TESTNET key enrolment. The status read is refused
// for non-operator sessions, so the form renders only for the allowlisted
// operator. Fields are masked (Field secret => password + autocomplete
// off), cleared immediately on submit, and never logged or echoed: the
// pair is stored encrypted cloud-side, pulled once by the device poll
// into the device vault, and the cloud copy is then erased. Enrolment
// grants no clearance, consent or execution.
const bybitCardStyle: React.CSSProperties = {
  marginBottom: "1.25rem",
  width: "100%",
  maxWidth: "100%",
  minWidth: 0,
  boxSizing: "border-box",
  overflow: "hidden",
};
const bybitStackStyle: React.CSSProperties = {
  display: "flex",
  flexDirection: "column",
  gap: 8,
  alignItems: "stretch",
  width: "100%",
  maxWidth: "100%",
  minWidth: 0,
  boxSizing: "border-box",
  marginTop: 10,
};
const bybitTextStyle: React.CSSProperties = {
  overflowWrap: "anywhere",
  minWidth: 0,
};


// Admin-only users/accounts + ban/unban + governance alerts. The admin
// read is refused for non-admin sessions, so this card renders only for
// the allowlisted admin. Ban blocks usage only: no account, clearance,
// consent or worker moves. Alerts name missing requirements and
// violations; they authorise nothing (live_effect none).
function AdminUsersCard({ lang }: { lang: Language }) {
  const en = lang === "en";
  const [users, setUsers] = useState<
    Awaited<ReturnType<typeof api.getAdminUsers>>["data"]["users"] | null
  >(null);
  const [alerts, setAlerts] = useState<
    Awaited<ReturnType<typeof api.getGovernanceAlerts>>["data"] | null
  >(null);
  const [reason, setReason] = useState("");
  const [note, setNote] = useState<string | null>(null);

  const load = async () => {
    const res = await api.getAdminUsers();
    if (res.ok && res.source === "live") setUsers(res.data.users);
    const al = await api.getGovernanceAlerts();
    if (al.ok && al.source === "live") setAlerts(al.data);
  };
  useEffect(() => {
    void load();
  }, []);

  if (!users) return null;

  const act = async (userId: string, banned: boolean) => {
    if (!banned && !reason.trim()) {
      setNote(en ? "A ban requires a written reason." : "الحظر يتطلب سبباً مكتوباً.");
      return;
    }
    const res = banned
      ? await api.unbanUser(userId)
      : await api.banUser(userId, reason.trim());
    setNote(
      res.ok
        ? en ? "Done." : "تم."
        : en ? `Refused: ${res.error ?? "unknown"}` : `رُفض: ${res.error ?? "غير معروف"}`,
    );
    await load();
  };

  return (
    <Card className="glass-panel" style={bybitCardStyle}>
      <SectionLabel lang={lang}>
        {en ? "ADMIN — USERS, ACCOUNTS & GOVERNANCE ALERTS" : "الأدمين — المستخدمون والحسابات وتنبيهات الحوكمة"}
      </SectionLabel>
      <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8, ...bybitTextStyle }}>
        {en
          ? "Admin only. Ban blocks sign-in and usage; it deletes nothing and moves no account, clearance, consent or worker."
          : "للأدمين فقط. الحظر يمنع الدخول والاستخدام؛ لا يحذف شيئاً ولا ينقل حساباً أو تصريحاً أو موافقة أو عاملاً."}
      </p>
      {alerts && alerts.missing_requirements.length > 0 && (
        <div style={bybitStackStyle}>
          {alerts.missing_requirements.map((a, i) => (
            <p key={i} style={{ fontSize: "0.74rem", color: "#f59e0b", fontFamily: ff(lang), ...bybitTextStyle }}>
              {en ? "Missing requirement: " : "متطلب ناقص: "}
              {en ? a.message_en : a.message_ar}
            </p>
          ))}
        </div>
      )}
      {alerts && alerts.recent_violations.length > 0 && (
        <p style={{ fontSize: "0.74rem", color: "#ef4444", fontFamily: ff(lang), marginTop: 8, ...bybitTextStyle }}>
          {en ? "Recent violations: " : "مخالفات حديثة: "}
          {alerts.recent_violations.map((v) => v.code).join(", ")}
        </p>
      )}
      <div style={bybitStackStyle}>
        <Field fullWidth lang={lang} label={en ? "Ban reason (required)" : "سبب الحظر (إلزامي)"} value={reason} onChange={setReason} />
        {users.map((u) => (
          <div key={u.user_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, flexWrap: "wrap", minWidth: 0 }}>
            <span style={{ fontSize: "0.8rem", fontFamily: ff(lang), ...bybitTextStyle }}>
              {u.display_name || u.email} — {u.plan} / {u.status}
              {u.banned ? (en ? " / BANNED" : " / محظور") : ""}
              {" · "}
              {u.accounts.length} {en ? "account(s)" : "حساب"}
              {u.accounts.map((a) => ` ${a.label ?? a.account_id}`).join(",")}
            </span>
            <Btn variant={u.banned ? "primary" : "ghost"} onClick={() => void act(u.user_id, u.banned)}>
              {u.banned ? (en ? "Unban" : "فك الحظر") : en ? "Ban" : "حظر"}
            </Btn>
          </div>
        ))}
      </div>
      {note && (
        <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8 }}>
          {note}
        </p>
      )}
    </Card>
  );
}

function BybitTestnetEnrolmentForm({ lang }: { lang: Language }) {
  const en = lang === "en";
  const [status, setStatus] = useState<
    Awaited<ReturnType<typeof api.getBybitTestnetEnrolmentStatus>>["data"] | null
  >(null);
  const [apiKey, setApiKey] = useState("");
  const [apiSecret, setApiSecret] = useState("");
  const [enrolling, setEnrolling] = useState(false);
  const [enrolNote, setEnrolNote] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void api.getBybitTestnetEnrolmentStatus().then((res) => {
      if (!cancelled && res.ok && res.source === "live") setStatus(res.data);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  if (!status) return null;

  const submit = async () => {
    const key = apiKey;
    const secret = apiSecret;
    setApiKey("");
    setApiSecret("");
    setEnrolling(true);
    setEnrolNote(null);
    const res = await api.submitBybitTestnetCredentials({
      api_key: key,
      api_secret: secret,
    });
    setEnrolling(false);
    if (res.ok) {
      setStatus(res.data);
      setEnrolNote(
        en
          ? "Stored encrypted and queued: the device pulls it into its vault on its next poll, then the cloud copy is erased. No clearance or execution is granted."
          : "حُفظ مشفراً وقُيّد للجهاز: يسحبه الجهاز إلى خزنته في دورته التالية ثم تُمحى نسخة السحابة. لا تصريح ولا تنفيذ.",
      );
    } else {
      setEnrolNote(
        en
          ? `Refused: ${res.error ?? "unknown error"}. Nothing was queued.`
          : `رُفض: ${res.error ?? "خطأ غير معروف"}. لم يُقيّد شيء.`,
      );
    }
  };

  return (
    <Card className="glass-panel" style={bybitCardStyle}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap", minWidth: 0 }}>
        <SectionLabel lang={lang}>
          {en ? "OPERATOR — BYBIT TESTNET KEYS" : "المشغّل — مفاتيح Bybit Testnet"}
        </SectionLabel>
        <StateChip
          label={
            status.pending_device_transfer
              ? en ? "QUEUED FOR DEVICE" : "بانتظار سحب الجهاز"
              : status.enrolled_at
                ? en ? "ENROLLED ON DEVICE" : "مسجلة على الجهاز"
                : en ? "NOT ENROLLED" : "غير مسجلة"
          }
          color={status.pending_device_transfer ? "#38bdf8" : status.enrolled_at ? "#22c55e" : "#f59e0b"}
        />
      </div>
      <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8, ...bybitTextStyle }}>
        {en
          ? "Testnet keys only (testnet.bybit.com, Spot Trade read-write, no wallet/withdraw/transfer). Masked entry; values are never shown again."
          : "مفاتيح Testnet فقط (testnet.bybit.com، Spot Trade قراءة وكتابة، دون محفظة أو سحب أو تحويل). إدخال مقنّع ولا تُعرض القيم مجدداً."}
      </p>
      {status.last_refusal && (
        <p style={{ fontSize: "0.74rem", color: "#f59e0b", fontFamily: ff(lang) }}>
          {en ? "Last device refusal: " : "آخر رفض من الجهاز: "}
          {status.last_refusal}
        </p>
      )}
      <div style={bybitStackStyle}>
        <Field fullWidth lang={lang} label={en ? "Testnet API key" : "مفتاح API التجريبي"} secret value={apiKey} onChange={setApiKey} />
        <Field fullWidth lang={lang} label={en ? "Testnet API secret" : "سر API التجريبي"} secret value={apiSecret} onChange={setApiSecret} />
        <Btn
          variant="primary"
          onClick={() => void submit()}
          disabled={enrolling || !apiKey || !apiSecret}
        >
          {enrolling
            ? en ? "Storing…" : "جارٍ الحفظ…"
            : en ? "Enrol testnet keys" : "تسجيل المفاتيح التجريبية"}
        </Btn>
      </div>
      {enrolNote && (
        <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8 }}>
          {enrolNote}
        </p>
      )}
    </Card>
  );
}

function BybitLiveEnrolmentForm({ lang }: { lang: Language }) {
  const en = lang === "en";
  const [status, setStatus] = useState<
    Awaited<ReturnType<typeof api.getBybitLiveEnrolmentStatus>>["data"] | null
  >(null);
  const [selectionId, setSelectionId] = useState("");
  const [acknowledgement, setAcknowledgement] = useState(false);
  const [oauthBusy, setOauthBusy] = useState(false);
  const [accessToken, setAccessToken] = useState("");
  const [note, setNote] = useState<string | null>(null);

  const load = async () => {
    const res = await api.getBybitLiveEnrolmentStatus();
    if (res.ok && res.source === "live") setStatus(res.data);
  };
  useEffect(() => {
    void load();
  }, []);

  if (!status) return null;
  const candidates = status.oauth?.candidates ?? [];

  const start = async () => {
    const popup = window.open("about:blank", "_blank");
    setOauthBusy(true);
    setNote(null);
    const res = await api.startBybitLiveOAuth();
    setOauthBusy(false);
    if (res.ok && res.data.authorization_url) {
      if (popup) popup.location.assign(res.data.authorization_url);
      else window.location.assign(res.data.authorization_url);
      setNote(
        en
          ? "Confirm on Bybit, then paste the displayed access token only into the masked field below. Never send it in chat."
          : "أكّد في Bybit، ثم الصق رمز الوصول الظاهر في الحقل المقنع أدناه فقط. لا ترسله في المحادثة أبداً.",
      );
    } else {
      popup?.close();
      setNote(en ? "OAuth start was refused." : "رُفض بدء OAuth.");
    }
  };
  const submitToken = async () => {
    const token = accessToken;
    setAccessToken("");
    setOauthBusy(true);
    setNote(null);
    const res = await api.submitBybitLiveOAuthToken({
      access_token: token,
    });
    setOauthBusy(false);
    if (res.ok) {
      await load();
      setNote(
        en
          ? "Token used once and not stored. Select the AI subaccount below."
          : "استُخدم الرمز مرة واحدة ولم يُحفظ. اختر الحساب الفرعي أدناه.",
      );
    } else {
      setNote(
        en
          ? "Token was refused or expired. Start again; do not send it in chat."
          : "رُفض الرمز أو انتهى. ابدأ من جديد ولا ترسله في المحادثة.",
      );
    }
  };
  const select = async () => {
    setOauthBusy(true);
    setNote(null);
    const res = await api.selectBybitLiveOAuth({
      selection_id: selectionId,
      acknowledgement,
    });
    setOauthBusy(false);
    setAcknowledgement(false);
    if (res.ok) {
      await load();
      setNote(
        en
          ? "Selected AI subaccount queued for the device vault. No clearance, consent or execution is granted."
          : "قُيّد حساب AI الفرعي المختار لخزنة الجهاز. لا تصريح ولا موافقة ولا تنفيذ.",
      );
    } else {
      setNote(en ? "Selection was refused." : "رُفض الاختيار.");
    }
  };
  const cancel = async () => {
    setOauthBusy(true);
    await api.cancelBybitLiveOAuth();
    setOauthBusy(false);
    setSelectionId("");
    await load();
  };

  return (
    <Card className="glass-panel" style={bybitCardStyle}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap", minWidth: 0 }}>
        <SectionLabel lang={lang}>
          {en ? "OPERATOR — BYBIT LIVE AI SUBACCOUNT" : "المشغّل — حساب Bybit AI الفرعي الحقيقي"}
        </SectionLabel>
        <StateChip
          label={
            status.pending_device_transfer
              ? en ? "QUEUED FOR DEVICE" : "بانتظار سحب الجهاز"
              : status.enrolled_at
                ? en ? "ENROLLED ON DEVICE" : "مسجل على الجهاز"
                : candidates.length
                  ? en ? "SELECT SUBACCOUNT" : "اختر الحساب الفرعي"
                  : en ? "NOT ENROLLED" : "غير مسجل"
          }
          color={status.pending_device_transfer ? "#38bdf8" : status.enrolled_at ? "#22c55e" : "#f59e0b"}
        />
      </div>
      <p style={{ fontSize: "0.74rem", color: "#f59e0b", fontFamily: ff(lang), marginTop: 8, ...bybitTextStyle }}>
        {en
          ? "OAuth PKCE to an isolated AI subaccount. Bybit shows a one-time access token for cloud use: paste it only in the masked field below; it is used once and never stored. Enrolment grants no clearance or live consent; execution remains triple-locked."
          : "OAuth PKCE إلى حساب AI فرعي معزول. يعرض Bybit رمز وصول لمرة واحدة للاستخدام السحابي: الصقه في الحقل المقنع أدناه فقط؛ يُستخدم مرة ولا يُحفظ. التسجيل لا يمنح تصريحاً ولا موافقة حية والتنفيذ مقفل ثلاثياً."}
      </p>
      {candidates.length > 0 ? (
        <div style={{ marginTop: 10 }}>
          {candidates.map((candidate) => (
            <label key={candidate.selection_id} style={{ display: "flex", gap: 8, alignItems: "center", fontSize: "0.78rem", fontFamily: ff(lang), marginBottom: 6 }}>
              <input
                type="radio"
                name="bybit-ai-subaccount"
                checked={selectionId === candidate.selection_id}
                onChange={() => setSelectionId(candidate.selection_id)}
              />
              <span>{candidate.name} · …{candidate.key_suffix}</span>
            </label>
          ))}
          <label style={{ display: "flex", gap: 8, alignItems: "flex-start", fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8 }}>
            <input
              type="checkbox"
              checked={acknowledgement}
              onChange={(event) => setAcknowledgement(event.target.checked)}
            />
            <span>
              {en
                ? "I understand enrolment grants no clearance, live consent or execution."
                : "أفهم أن التسجيل لا يمنح تصريحاً ولا موافقة حية ولا تنفيذاً."}
            </span>
          </label>
          <div style={bybitStackStyle}>
            <Btn variant="primary" onClick={() => void select()} disabled={oauthBusy || !selectionId || !acknowledgement}>
              {en ? "Enrol selected subaccount (locked)" : "تسجيل الحساب الفرعي المختار (مقفل)"}
            </Btn>
            <Btn onClick={() => void cancel()} disabled={oauthBusy}>
              {en ? "Cancel" : "إلغاء"}
            </Btn>
          </div>
        </div>
      ) : (
        <div style={{ marginTop: 10 }}>
          <Btn variant="primary" onClick={() => void start()} disabled={oauthBusy}>
            {oauthBusy
              ? en ? "Working…" : "جارٍ العمل…"
              : en ? "Connect Bybit AI subaccount" : "ربط حساب Bybit AI الفرعي"}
          </Btn>
          <div style={bybitStackStyle}>
            <input
              type="password"
              autoComplete="off"
              dir="ltr"
              value={accessToken}
              onChange={(event) => setAccessToken(event.target.value)}
              placeholder={en ? "One-time Bybit access token" : "رمز وصول Bybit لمرة واحدة"}
              style={{
                width: "100%",
                maxWidth: "100%",
                minWidth: 0,
                boxSizing: "border-box",
                padding: "8px 10px",
                borderRadius: 5,
                border: "1px solid var(--border)",
                background: "var(--muted)",
                color: "var(--foreground)",
                fontSize: "0.85rem",
              }}
            />
            <Btn
              variant="primary"
              onClick={() => void submitToken()}
              disabled={oauthBusy || accessToken.trim().length < 16}
            >
              {en ? "Use token once" : "استخدام الرمز مرة واحدة"}
            </Btn>
          </div>
        </div>
      )}
      {note && (
        <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8 }}>
          {note}
        </p>
      )}
    </Card>
  );
}

export default function AccountsPage({
  lang,
  onUpgrade,
}: {
  lang: Language;
  // Navigates to the plan/subscriber surface; the plan gate below
  // offers it before the form instead of letting a free/inactive
  // account fill a form that can only fail.
  onUpgrade?: () => void;
}) {
  const en = lang === "en";

  // Re-read the list after a successful mutation by bumping `version`; the
  // page never keeps a second copy of server state it might drift from.
  const [version, setVersion] = useState(0);
  const accounts = useData(async () => {
    const res = await api.getAccounts();
    if (!res.ok || res.source !== "live") return res;
    // The registry list carries the account rows but not their vault status --
    // credentials live in the vault, addressed per account, not in the row. So
    // each row's set-flags come from its own read, in parallel, and are merged
    // onto the row. Without this every account would render "missing" and the
    // one field an operator must trust would be a lie. The same parallel
    // reads attach the derived list state: live authorization (the trading
    // badge), the baseline (the balance column) and the risk-policy
    // override (the one-position guard badge) -- each optional, so a
    // failed read leaves the field absent instead of inventing a value.
    const withStatus = await Promise.all(
      res.data.map(async (row) => {
        const [status, authorization, liveTrading] = await Promise.all([
          api.getAccountCredentialStatus(row.account_id),
          api.getAccountLiveAuthorization(row.account_id),
          api.getLiveTradingSnapshot(row.account_id),
        ]);
        let next: AccountRow = {
          ...row,
          ...(status.ok ? { credentials: status.data } : {}),
          ...(authorization.ok
            ? { liveAuthorization: authorization.data }
            : {}),
          ...(liveTrading.ok ? { liveTrading: liveTrading.data } : {}),
        };
        if (venueKey(row.venue) === "mt5") {
          const [baseline, risk] = await Promise.all([
            api.getChallengeBaseline(row.account_id),
            api.getAccountRiskPolicy(row.account_id),
          ]);
          if (baseline.ok) {
            const raw = baseline.data as unknown as {
              baseline?: {
                has_baseline?: boolean;
                start_equity?: number | null;
                source?: string | null;
              };
            };
            if (raw.baseline) next = { ...next, baseline: raw.baseline };
          }
          if (risk.ok) next = { ...next, riskPolicy: risk.data };
        }
        return next;
      }),
    );
    return { ...res, data: withStatus };
  }, version);
  const challengePolicies = useData(
    () => api.getChallengePolicies("", ""),
    version,
  );
  const challengePrograms = useData(
    () => api.getChallengePrograms(),
    version,
  );
  const forTradersCatalog = useData(
    () => api.getForTradersAccountCatalog(),
    version,
  );

  // -- Smart Account Onboarding wizard ------------------------------------
  // Step 1 source/kind, step 2 details + discovery and registration mode,
  // step 3 evidence report, step 4 registration result. Secrets are only
  // collected for the read-only scan and are never sent by direct registration.
  const [step, setStep] = useState<0 | 1 | 2 | 3 | 4>(1);
  const [source, setSource] = useState<Source>("mt5");
  const [accountKind, setAccountKind] = useState<AccountKind>("real");
  const [cexVenue, setCexVenue] = useState<Venue>("binance");
  const [hint, setHint] = useState("For Traders");
  const [server, setServer] = useState("FTTrading-Server");
  const [login, setLogin] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [discovery, setDiscovery] = useState<OnboardingDiscovery | null>(null);
  const [scan, setScan] = useState<OnboardingScanView | null>(null);
  const [approved, setApproved] = useState<OnboardingApproval | null>(null);
  const [directRegistration, setDirectRegistration] =
    useState<AccountRegistrationResult | null>(null);
  const [acknowledge, setAcknowledge] = useState(false);
  const [canRegister, setCanRegister] = useState(false);
  const [ownerOverride, setOwnerOverride] = useState(false);
  const [registrationMode, setRegistrationMode] =
    useState<"verify" | "direct">("verify");
  const [wizardBusy, setWizardBusy] = useState(false);
  const [wizardError, setWizardError] = useState<string | null>(null);
  const [wizardNotice, setWizardNotice] = useState<string | null>(null);
  const [mt5ProbeEnabled, setMt5ProbeEnabled] = useState<boolean | null>(null);
  const [challengeProgram, setChallengeProgram] = useState(() =>
    monthlyClashNameFor(new Date()),
  );
  const [challengePolicyOptionKey, setChallengePolicyOptionKey] = useState("");
  const [challengeEnrollmentSource, setChallengeEnrollmentSource] = useState("");
  const [challengeSetupConfirmed, setChallengeSetupConfirmed] = useState(false);
  const [forTradersProductType, setForTradersProductType] = useState("");
  const [tournamentTemplateId, setTournamentTemplateId] = useState("");
  const [tournamentTemplates, setTournamentTemplates] = useState<
    OnboardingTournamentTemplate[]
  >([]);
  // The form's competition-type choice (monthly default). It decides the
  // program, policy and size server-side; the browser never types them.
  const [competitionType, setCompetitionType] =
    useState<CompetitionType>("monthly");
  // The unified form's account type: monthly / wednesday competitions
  // or an ordinary MT5 account at any broker. Competition types keep
  // their derived server; ordinary chooses its server below.
  const [accountType, setAccountType] = useState<Mt5AccountType>("monthly");
  const [ordinaryServer, setOrdinaryServer] = useState("");
  const [knownServers, setKnownServers] = useState<KnownMt5Server[]>([]);
  // Plan gate state, read from the entitlements surface: a
  // free/inactive account is told to activate its plan before the
  // form, with the upgrade path, instead of after a failed submit.
  const [entitlementsLoaded, setEntitlementsLoaded] = useState(false);
  const [subscriptionStatus, setSubscriptionStatus] =
    useState<string | null>(null);
  const [mt5Registration, setMt5Registration] =
    useState<Mt5RegistrationResult | null>(null);
  const [actorId, setActorId] = useState<string | null>(null);
  const [actorEmail, setActorEmail] = useState<string | null>(null);

  useEffect(() => {
    let mounted = true;
    api.onboardingPolicy().then((res) => {
      if (mounted && res.ok) {
        const enabled = res.data.probe_environment.mt5_enabled;
        setMt5ProbeEnabled(enabled);
        setTournamentTemplates(res.data.tournament_templates ?? []);
        if (!enabled) {
          setSecrets((current) => {
            const next = { ...current };
            delete next.password;
            return next;
          });
        }
      }
    });
    api.getMt5KnownServers().then((res) => {
      if (mounted && res.ok && res.source === "live") {
        setKnownServers(res.data.servers ?? []);
      }
    });
    api.getEntitlementsStatus().then((res) => {
      if (mounted && res.ok && res.source === "live") {
        setEntitlementsLoaded(true);
        setSubscriptionStatus(res.data?.subscription_status ?? null);
        const owner = res.data?.owner_override === true;
        setActorId(res.data?.actor ?? null);
        setActorEmail(res.data?.actor_email ?? null);
        setOwnerOverride(owner);
        setCanRegister(
          (owner || res.data?.subscription_status === "active") &&
            res.data?.entitlements?.can_trade === true,
        );
        setRegistrationMode(owner ? "direct" : "verify");
      }
    });
    return () => {
      mounted = false;
    };
  }, []);

  // Per-account credential editor: which account is open, and its draft.
  const [openId, setOpenId] = useState<string | null>(null);
  const [learningOpenId, setLearningOpenId] = useState<string | null>(null);
  const [deskOpenId, setDeskOpenId] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  // Per-account action messages, keyed by account_id: a message from
  // verifying/saving/deleting one account renders only on that
  // account's card, never on every registered account.
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [rowNotes, setRowNotes] = useState<Record<string, string>>({});
  const setRowError = (accountId: string, text: string | null) =>
    setRowErrors((prev) => {
      const next = { ...prev };
      if (text === null) delete next[accountId];
      else next[accountId] = text;
      return next;
    });
  const setRowNote = (accountId: string, text: string | null) =>
    setRowNotes((prev) => {
      const next = { ...prev };
      if (text === null) delete next[accountId];
      else next[accountId] = text;
      return next;
    });

  const sourceLabel = accounts.source;
  const rows = accounts.data ?? [];

  // -- Provider classification (Provider → Server → Account) --------------
  // The binding recorded for one MT5 account (login + server), if any.
  // Falls back to a login-only match when the row records no server, so a
  // binding is still found for a row whose server was never stored.
  const bindingFor = (row: AccountRow) => {
    if (venueKey(row.venue) !== "mt5" || challengePrograms.source !== "live") return undefined;
    const server = (row.venue_server ?? "").trim().toLowerCase();
    const bindings = challengePrograms.data?.bindings ?? [];
    const exact = bindings.find(
      (item) =>
        item.account_login === row.venue_login &&
        item.server.trim().toLowerCase() === server,
    );
    if (exact || server) return exact;
    return bindings.find((item) => item.account_login === row.venue_login);
  };

  // The program a row belongs to. The cloud stores `program` empty on
  // every account row (verified from the 2026-12-01 02:00 UTC cloud
  // backup), so the grouping below cannot read it off the row alone: when
  // the row's own program is empty, derive it from the recorded binding —
  // the same binding the card already shows as BOUND. A stored program is
  // never overridden: the binding is a fallback only.
  const programFor = (row: AccountRow): string =>
    effectiveProgram(row.program, bindingFor(row)?.program);

  // The policy window for one row (the policy covering its registration
  // date), from its latest registered version's window — never
  // hardcoded. Defined here, before the grouping below, because the
  // Wednesday grouping classifies rows by their cycle window.
  const programWindowFor = (row: AccountRow) => {
    if (venueKey(row.venue) !== "mt5") return null;
    const binding = bindingFor(row);
    // The program comes from the binding first, then the row itself.
    if (!(binding?.program ?? row.program ?? "").trim()) return null;
    if (
      challengePolicies.source === "loading" ||
      challengePrograms.source === "loading"
    ) {
      return { state: "loading" as const };
    }
    if (challengePolicies.source !== "live" || !challengePolicies.data) {
      return { state: "unavailable" as const };
    }

    const registrationDate = row.created_at.slice(0, 10);
    const server = (row.venue_server ?? "").trim().toLowerCase();
    const provider = binding?.provider ?? row.provider;
    const program = binding?.program ?? row.program;
    const candidates = challengePolicies.data.detail.filter((policy) => {
      if (policy.provider !== provider || policy.program !== program) {
        return false;
      }
      const policyServer = serverText(policy.server).toLowerCase();
      return !policyServer || policyServer === server;
    });
    const exactServer = candidates.filter(
      (policy) =>
        Boolean(server) && serverText(policy.server).toLowerCase() === server,
    );
    const serverCandidates = exactServer.length
      ? exactServer
      : candidates.filter((policy) => !serverText(policy.server));
    const covering = serverCandidates.filter((policy) => {
      const starts = policy.effective_from?.slice(0, 10);
      const ends = policy.effective_until?.slice(0, 10);
      return (
        (!registrationDate || !starts || starts <= registrationDate) &&
        (!registrationDate || !ends || ends >= registrationDate)
      );
    });
    const versionCandidates = covering.length ? covering : serverCandidates;
    // A closed window is the row's cycle window; an open-ended version is
    // the program's terms in force, not a cycle. Without this preference
    // the open-ended Wednesday v3 wins by version and the classification
    // falls back to the creation date — which misclassifies 1163774 (its
    // cloud created_at is Nov 26, a re-registration date).
    const selected = selectWindowPolicy(versionCandidates);
    if (!selected) return { state: "unmatched" as const };

    const today = new Date();
    const todayDate = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
    const starts = selected.effective_from?.slice(0, 10) ?? "";
    const ends = selected.effective_until?.slice(0, 10) ?? "";
    const state = ends && ends < todayDate
      ? "expired"
      : starts && starts > todayDate
        ? "upcoming"
        : !starts && !ends
          ? "undated"
          : "current";
    return { state, starts, ends };
  };

  // -- Accounts list, grouped by program/cycle, then owner (bundle S3) --
  // The program is the account's real identity (policy, symbols, size,
  // window and sequencing all derive from it); `accounts.status` is
  // "active" on every row and useless as a grouping key. Within a group
  // the viewer-operator sorts first, then other owners, then the login
  // ascending. The grouping lives here in the UI: GET /accounts sorts by
  // account_id and knows nothing of the project structure.
  const isWednesdayRow = (row: AccountRow): boolean =>
    isWednesdayProgram(programFor(row));
  const isMonthlyClashRow = (row: AccountRow): boolean =>
    isMonthlyClashProgram(programFor(row));
  const sortWithinGroup = (left: AccountRow, right: AccountRow): number => {
    const leftOwn = actorId !== null && left.owner_user_id === actorId ? 0 : 1;
    const rightOwn = actorId !== null && right.owner_user_id === actorId ? 0 : 1;
    return (
      leftOwn - rightOwn ||
      (left.owner_user_id ?? "").localeCompare(right.owner_user_id ?? "") ||
      (left.venue_login ?? "").localeCompare(right.venue_login ?? "")
    );
  };
  type ProgramGroup = {
    key: string;
    title: string;
    subtitle: string;
    accounts: AccountRow[];
    emptyNote?: string;
  };
  const programGroups = useMemo((): ProgramGroup[] => {
    // The current monthly cycle is always the current month's program:
    // until December registers, group 1 is the empty "December Clash —
    // awaiting registration" slot and November's rows sit in the
    // archive. Falling back to November as "current" would swallow
    // the empty slot (a group with rows never renders its emptyNote).
    const monthlyNow = monthlyClashNameFor(new Date());
    const currentMonthlyRows = rows
      .filter((row) => programFor(row) === monthlyNow)
      .sort(sortWithinGroup);
    // Wednesday: one 24-hour cycle per account (Wed 14:00 → Thu 14:00
    // EET). A Wednesday row is current only when its own cycle covers
    // the cycle in progress or coming; a row whose cycle already ended
    // (1163774, round 261125, Nov 25 → Nov 26) belongs in the archive.
    // The program name alone cannot tell cycles apart — every Wednesday
    // account is "Wednesday Clash" — so the cycle comes from the policy
    // window covering the row's registration date, falling back to the
    // creation date when no policy window is recorded. Showing the
    // latest Wednesday row as "current" would swallow the empty
    // "awaiting registration" slot for the coming Wednesday — the same
    // class of bug as the November/December monthly fallback.
    const wednesdayCycle = currentWednesdayCycleWindowFor(new Date());
    const wednesdayStartDate = wednesdayCycle.from.slice(0, 10);
    const wednesdayParts = wednesdayStartDate.split("-").map(Number);
    const wednesdayLabel = `${MONTH_NAMES[wednesdayParts[1] - 1]} ${wednesdayParts[2]}`;
    const wednesdayRows = rows
      .filter(isWednesdayRow)
      .map((row) => {
        const window = programWindowFor(row);
        return {
          row,
          cycle: classifyWednesdayCycle(
            window && "starts" in window
              ? { starts: window.starts, ends: window.ends }
              : null,
            row.created_at,
            wednesdayStartDate,
          ),
        };
      });
    const wednesdayCurrentRows = wednesdayRows
      .filter((item) => item.cycle !== "past")
      .map((item) => item.row)
      .sort(sortWithinGroup);
    const wednesdayPastRows = wednesdayRows
      .filter((item) => item.cycle === "past")
      .map((item) => item.row)
      .sort(sortWithinGroup);
    const wednesdayHasCurrent = wednesdayRows.some(
      (item) => item.cycle === "current",
    );
    const groups: ProgramGroup[] = [
      {
        key: `monthly:${monthlyNow}`,
        title: monthlyNow,
        subtitle: "Monthly Clash — current cycle",
        accounts: currentMonthlyRows,
        emptyNote: currentMonthlyRows.length === 0
          ? `${monthlyNow} — awaiting registration`
          : undefined,
      },
      {
        key: "wednesday",
        title: "Wednesday Clash",
        subtitle: `Weekly cycle — Forex only, 24 hours · ${wednesdayLabel} 14:00`,
        accounts: wednesdayCurrentRows,
        emptyNote: wednesdayHasCurrent
          ? undefined
          : `Wednesday Clash — awaiting registration (${wednesdayLabel})`,
      },
      {
        key: "archive-wednesday",
        title: "Past Wednesday cycles",
        subtitle: "Archive — expired 24-hour cycles",
        accounts: wednesdayPastRows,
      },
      {
        key: "archive",
        title: "Past monthly cycles",
        subtitle: "Archive — closed cycles",
        accounts: rows
          .filter((row) => isMonthlyClashRow(row) && programFor(row) !== monthlyNow)
          .sort(sortWithinGroup),
      },
      {
        key: "other",
        title: "Other venues",
        subtitle: "Monitoring only",
        accounts: rows
          .filter((row) => !isMonthlyClashRow(row) && !isWednesdayRow(row))
          .sort((a, b) =>
            (a.venue_login ?? "").localeCompare(b.venue_login ?? "")),
      },
    ];
    return groups.filter((group) => group.accounts.length > 0 || group.emptyNote);
  }, [rows, actorId, challengePolicies.data, challengePolicies.source, challengePrograms.data, challengePrograms.source]);

  // The latest registered policy for one row's program (for the balance,
  // symbols and window the row shows). Broker-neutral policies match any
  // server; a server-specific one matches its own server.
  const latestPolicyForRow = (row: AccountRow) => {
    const program = bindingFor(row)?.program ?? row.program ?? "";
    if (!program || challengePolicies.source !== "live" || !challengePolicies.data) return null;
    const server = (row.venue_server ?? "").trim().toLowerCase();
    const candidates = challengePolicies.data.detail.filter(
      (policy) => policy.program === program,
    );
    const exact = candidates.filter(
      (policy) => server && serverText(policy.server).toLowerCase() === server,
    );
    const pool = exact.length
      ? exact
      : candidates.filter((policy) => !serverText(policy.server));
    return [...pool].sort(
      (a, b) =>
        (b.effective_from ?? "").localeCompare(a.effective_from ?? "") ||
        b.policy_version.localeCompare(a.policy_version),
    )[0] ?? null;
  };

  // Balance, from data that exists: an observed baseline first; else the
  // program's policy size, labelled as a policy size and not an observed
  // balance; else nothing -- never an invented balance.
  const balanceLabelFor = (row: AccountRow): string => {
    if (venueKey(row.venue) !== "mt5") return "—";
    const start = row.baseline?.start_equity;
    if (row.baseline?.has_baseline && typeof start === "number") {
      return `$${start.toLocaleString("en-US")} starting balance`;
    }
    const policy = latestPolicyForRow(row);
    if (policy && typeof policy.account_size === "number" && policy.account_size > 0) {
      return `$${policy.account_size.toLocaleString("en-US")} policy size (not an observed balance)`;
    }
    return "—";
  };

  // Symbols, from the program's live policy: the monthly allow-list count
  // with the four classes; Wednesday is Forex-only with an empty
  // allow-list (fail-closed).
  const symbolsLabelFor = (row: AccountRow): string => {
    if (venueKey(row.venue) !== "mt5") return "—";
    const program = bindingFor(row)?.program ?? row.program ?? "";
    const policy = latestPolicyForRow(row);
    return derivedInstrumentsFor(
      program, en, policy?.instruments?.allowed_symbols?.length,
    );
  };

  // Strategies: how many bindings this login holds; the rest hold none.
  const strategiesLabelFor = (row: AccountRow): string => {
    if (venueKey(row.venue) !== "mt5" || challengePrograms.source !== "live") return "—";
    const count = (challengePrograms.data?.bindings ?? []).filter(
      (item) => item.account_login === row.venue_login,
    ).length;
    return count === 0 ? "No bindings" : `${count} bound`;
  };

  // Verification, from the binding source: a terminal-sourced binding is
  // verified (with its date when the source carries one); a tournament
  // card is a card; anything unverified says so.
  const verificationLabelFor = (row: AccountRow): string => {
    // Declared state first (entry unification step 2): it is the
    // persisted fact, not an inference from the binding source.
    const declared = row.verification?.status ?? "";
    if (declared === "stored_unverified") {
      // Step 5: say where device verification stands, from the
      // sync row the server attached -- never inferred.
      if (row.link_sync?.status === "pending") {
        return en
          ? "Stored unverified — device verification pending; consent and worker blocked"
          : "محفوظ غير متحقق منه — بانتظار تحقق الجهاز؛ الموافقة والعامل ممنوعان";
      }
      if (row.link_sync?.status === "refused") {
        return en
          ? `Stored unverified — device refused verification (${row.link_sync.reason || "no reason recorded"}); re-link to retry`
          : `محفوظ غير متحقق منه — رفض الجهاز التحقق (${row.link_sync.reason || "بلا سبب مسجل"})؛ أعد الربط للمحاولة`;
      }
      return en
        ? "Stored unverified — consent and worker blocked until re-verified"
        : "محفوظ غير متحقق منه — الموافقة والعامل ممنوعان حتى إعادة التحقق";
    }
    if (declared === "verified") {
      const at = row.verification?.verified_at?.slice(0, 10);
      return at
        ? en ? `Verified (${at})` : `متحقق منه (${at})`
        : en ? "Verified" : "متحقق منه";
    }
    const source = row.binding_source ?? "";
    const date = source.match(/\d{4}-\d{2}-\d{2}/)?.[0];
    if (/terminal/i.test(source)) {
      return date ? `Verified (terminal ${date})` : "Verified (terminal)";
    }
    if (/card/i.test(source)) return "Tournament card";
    if (/unverified/i.test(source)) return "Unverified confirmation";
    return bindingFor(row) ? "Bound" : "—";
  };

  // Owner: "You" for the acting principal, the recorded id otherwise.
  // No email is invented: the row carries an owner id, not an address.
  const ownerLabelFor = (row: AccountRow): string => {
    if (actorId !== null && row.owner_user_id === actorId) {
      return actorEmail ? `You (${actorEmail})` : "You";
    }
    // Operator read-only rows name the owner by display name, never email.
    return row.owner_display_name || row.owner_user_id || "—";
  };

  // Timeline status for one grouped competition policy, from the
  // closed-window selection (lib/timelineStatusForPolicies) — never
  // hardcoded, and never from the newest version alone: the Wednesday
  // policy's open-ended v3 would otherwise make a closed cycle look live
  // while the account card already shows ENDED.
  const todayDate = (() => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  })();
  const effectiveVenue: Venue = source === "mt5" ? "mt5" : cexVenue;
  // Which provider the quick-add panel shows as selected. An empty MT5
  // hint means the default: For Traders.
  const quickProviderKey =
    source === "mt5"
      ? accountType === "ordinary"
        ? "other"
        : isForTradersProvider(hint) || !hint.trim()
          ? "fortraders"
          : "other"
      : cexVenue;
  const selectedForTradersProduct = forTradersCatalog.data?.account_types.find(
    (item) => item.id === forTradersProductType,
  );
  const selectedTournamentTemplate = tournamentTemplates.find(
    (item) => item.id === tournamentTemplateId,
  );
  const challengePolicyOptions = useMemo(() => {
    if (challengePolicies.source !== "live" || !challengePolicies.data) return [];
    const groups = new Map<string, ChallengePolicyOption>();
    const enteredServer = server.trim().toLowerCase();
    for (const policy of challengePolicies.data.detail) {
      const provider = policy.provider.trim();
      const program = policy.program.trim();
      const policyServer = serverText(policy.server);
      const serverKey = policyServer.toLowerCase();
      if (!provider || !program || (enteredServer && serverKey
        && serverKey !== enteredServer)) continue;
      const key = JSON.stringify([
        provider.toLowerCase(), program.toLowerCase(), serverKey,
      ]);
      const option = groups.get(key) ?? {
        key,
        provider,
        program,
        server: policyServer,
        policies: [],
      };
      option.policies.push(policy);
      groups.set(key, option);
    }
    return [...groups.values()]
      .map((option) => ({
        ...option,
        policies: [...option.policies].sort((left, right) =>
          (right.effective_from ?? "").localeCompare(left.effective_from ?? "")
          || right.policy_version.localeCompare(left.policy_version)),
      }))
      .sort((left, right) =>
        left.provider.localeCompare(right.provider)
        || left.program.localeCompare(right.program)
        || left.server.localeCompare(right.server));
  }, [challengePolicies.data, challengePolicies.source, server]);
  const selectedChallengePolicyOption = challengePolicyOptions.find((option) =>
    option.key === challengePolicyOptionKey
    && option.provider.toLowerCase() === hint.trim().toLowerCase()
    && option.program.toLowerCase() === challengeProgram.trim().toLowerCase());
  const mt5ProbeDisabled = mt5ProbeEnabled === false;

  // The quick-add panel always asks for the MT5 login and password: the
  // single submit needs both in every mode (when the probe is disabled the
  // endpoint stores the credentials unverified and says so, instead of
  // hiding the field). Its heading says so honestly.
  const quickAddShowsPassword = source === "mt5";
  // True while the derived program is still the monthly default (no
  // registered policy selected yet) — the derived box marks it as such.
  const isDefaultMonthlyProgram =
    challengeProgram.trim() === monthlyClashNameFor(new Date());

  // Default the competition to the monthly Clash (the user's explicit
  // default). When a registered policy exists for that program, select its
  // option so the default is a real policy; otherwise the monthly name
  // itself stays as the default and the user can still pick another
  // competition (e.g. Wednesday Clash → Forex only) in the details step.
  useEffect(() => {
    if (challengePolicyOptionKey || !challengePolicyOptions.length) return;
    const monthly = monthlyClashNameFor(new Date());
    if (challengeProgram.trim() !== monthly) return;
    const option = challengePolicyOptions.find(
      (item) =>
        item.program.toLowerCase() === monthly.toLowerCase() &&
        isForTradersProvider(item.provider),
    );
    if (!option) return;
    setChallengePolicyOptionKey(option.key);
    setHint(option.provider);
  }, [challengePolicyOptions, challengeProgram, challengePolicyOptionKey]);
  // Free/inactive plan: no MT5 linking at all. Said explicitly
  // before the form, with the upgrade path -- never discovered by
  // filling the form and failing. The owner override and an active
  // subscription pass; an unloaded entitlements read never flashes
  // the gate.
  const planInactive =
    entitlementsLoaded &&
    !ownerOverride &&
    subscriptionStatus !== "active";
  const registrationGateMessage = ownerOverride
    ? en
      ? "Permanent owner access removes the subscription requirement. CAN_TRADE is still required."
      : "يلغي وصول المالك الدائم شرط الاشتراك، مع بقاء استحقاق CAN_TRADE مطلوباً."
    : en
      ? "Account registration requires an active subscription and CAN_TRADE."
      : "يتطلب تسجيل الحساب اشتراكاً نشطاً واستحقاق CAN_TRADE.";

  const resetWizard = () => {
    setStep(1);
    setSource("mt5");
    setAccountKind("real");
    setCexVenue("binance");
    setHint("For Traders");
    setServer("FTTrading-Server");
    setLogin("");
    setDisplayName("");
    setSecrets({});
    setDiscovery(null);
    setScan(null);
    setApproved(null);
    setDirectRegistration(null);
    setAcknowledge(false);
    setRegistrationMode(ownerOverride ? "direct" : "verify");
    setWizardError(null);
    setWizardNotice(null);
    setChallengeProgram(monthlyClashNameFor(new Date()));
    setCompetitionType("monthly");
    setAccountType("monthly");
    setOrdinaryServer("");
    setMt5Registration(null);
    setChallengePolicyOptionKey("");
    setChallengeEnrollmentSource("");
    setChallengeSetupConfirmed(false);
    setForTradersProductType("");
    setTournamentTemplateId("");
  };

  const applyCandidate = (candidate: OnboardingCandidate) => {
    if (candidate.provider) {
      setHint(candidate.provider);
      if (!isForTradersProvider(candidate.provider)) {
        setForTradersProductType("");
        setTournamentTemplateId("");
      }
      setChallengePolicyOptionKey("");
      setChallengeProgram("");
      setChallengeEnrollmentSource("");
      setChallengeSetupConfirmed(false);
    }
    if (candidate.server) {
      setServer(candidate.server);
      setChallengeSetupConfirmed(false);
    }
    if (source === "cex" && (VENUES as readonly string[]).includes(candidate.venue)) {
      setCexVenue(candidate.venue as Venue);
    }
  };

  const runDiscover = async () => {
    if (source === "mt5") {
      setWizardError(
        en
          ? "MT5 accounts link only through the unified entry above."
          : "حسابات MT5 تُربط فقط عبر المدخل الموحّد أعلاه.",
      );
      return;
    }
    setWizardBusy(true);
    setWizardError(null);
    setWizardNotice(null);
    const res = await api.onboardingDiscover({
      source,
      account_kind: accountKind,
      hint: hint.trim(),
      venue: source === "cex" ? cexVenue : "",
    });
    setWizardBusy(false);
    if (!res.ok) {
      setWizardError(res.error ?? (en ? "Discovery refused" : "رُفض الاكتشاف"));
      return;
    }
    setDiscovery(res.data);
    const prefill = res.data.questions.find((q) => q.field === "server")?.prefill;
    if (prefill && !server) setServer(prefill);
    setStep(2);
  };

  const scanCredentials = (): Record<string, string> => {
    if (source === "mt5") {
      const credentials: Record<string, string> = {
        login: login.trim(),
        server: server.trim(),
      };
      if (!mt5ProbeDisabled) {
        credentials.password = secrets.password ?? "";
      }
      return credentials;
    }
    const out: Record<string, string> = {
      api_key: secrets.api_key ?? "",
      api_secret: secrets.api_secret ?? "",
    };
    if (cexVenue === "okx") out.passphrase = secrets.passphrase ?? "";
    return out;
  };

  const missingScanFields = (): string[] => {
    const missing: string[] = [];
    if (!login.trim()) missing.push("login");
    if (source === "mt5") {
      if (!server.trim()) missing.push("server");
      if (!mt5ProbeDisabled && !secrets.password?.trim()) {
        missing.push("password");
      }
    } else {
      if (!secrets.api_key?.trim()) missing.push("api_key");
      if (!secrets.api_secret?.trim()) missing.push("api_secret");
      if (cexVenue === "okx" && !secrets.passphrase?.trim()) missing.push("passphrase");
    }
    return missing;
  };

  const prepareChallengeProgram = async (): Promise<boolean> => {
    if (accountKind !== "challenge") return true;
    if (source !== "mt5") {
      setWizardError(en ? "Challenge programs require an MT5 account." : "برامج التحدّي تتطلب حساب MT5.");
      return false;
    }

    const provider = hint.trim();
    const program = challengeProgram.trim();
    const serverName = server.trim();
    if (
      !challengeSetupConfirmed ||
      !provider ||
      !program ||
      !serverName ||
      !challengeEnrollmentSource.trim()
    ) {
      setWizardError(
        en
          ? "Confirm the enrollment and provide its source. Register the event policy in Competition Management first."
          : "أكّد التسجيل وأدخل مصدره. سجّل سياسة الفعالية أولاً في إدارة المسابقات.",
      );
      return false;
    }

    const policyList = await api.getChallengePolicies(provider, program);
    if (!policyList.ok || policyList.source !== "live") {
      setWizardError(policyList.error ?? (en ? "Could not read challenge policies." : "تعذّرت قراءة سياسات التحدّي."));
      return false;
    }

    const policyExists = policyList.data.detail.some(
      (row) => (row.server ?? "").trim().toLowerCase() === serverName.toLowerCase(),
    );
    if (!policyExists) {
      setWizardError(
        en
          ? "No policy is registered for this provider, program, and MT5 server. Add a sourced version in Competition Management first."
          : "لا توجد سياسة مسجلة لهذا المزوّد والبرنامج وخادم MT5. أضف إصداراً موثقاً أولاً في إدارة المسابقات.",
      );
      return false;
    }

    const programState = await api.getChallengePrograms();
    if (!programState.ok || programState.source !== "live") {
      setWizardError(programState.error ?? (en ? "Could not read program bindings." : "تعذّرت قراءة روابط البرامج."));
      return false;
    }

    const existingBinding = programState.data.bindings.find(
      (row) =>
        row.account_login.trim() === login.trim() &&
        row.server.trim().toLowerCase() === serverName.toLowerCase(),
    );
    if (existingBinding) {
      if (existingBinding.provider !== provider || existingBinding.program !== program) {
        setWizardError(
          en
            ? "This login and server are already bound to another program. No binding was changed."
            : "هذا الحساب والخادم مرتبطان ببرنامج آخر. لم يتم تغيير الربط.",
        );
        return false;
      }
    }
    // Binding now requires the registered account's id and is applied after the
    // account is created, so pre-scan validation stops here.
    return true;
  };

  const runScan = async () => {
    if (source === "mt5") {
      setWizardError(
        en
          ? "MT5 accounts link only through the unified entry above."
          : "حسابات MT5 تُربط فقط عبر المدخل الموحّد أعلاه.",
      );
      return;
    }
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    const missing = missingScanFields();
    if (missing.length > 0) {
      setWizardError(
        en
          ? `Missing: ${missing.join(", ")}`
          : `الناقص: ${missing.join(", ")}`,
      );
      return;
    }
    setWizardBusy(true);
    setWizardError(null);
    setWizardNotice(null);
    const challengeReady = await prepareChallengeProgram();
    if (!challengeReady) {
      setWizardBusy(false);
      return;
    }
    const res = await api.onboardingScan({
      source,
      account_kind: accountKind,
      venue: effectiveVenue,
      provider: hint.trim(),
      login: login.trim(),
      server: "",
      display_name: displayName.trim(),
      credentials: scanCredentials(),
      provider_product_type: forTradersProductType,
      tournament_template_id: tournamentTemplateId,
    });
    if (!res.ok) {
      setWizardBusy(false);
      setWizardError(res.error ?? (en ? "Scan refused" : "رُفض الفحص"));
      return;
    }
    setScan(res.data);
    setAcknowledge(false);
    setStep(3);
    setWizardBusy(false);
  };

  const runApprove = async () => {
    if (source === "mt5") {
      setWizardError(
        en
          ? "MT5 accounts link only through the unified entry above."
          : "حسابات MT5 تُربط فقط عبر المدخل الموحّد أعلاه.",
      );
      return;
    }
    if (!scan) return;
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    setWizardBusy(true);
    setWizardError(null);
    const res = await api.onboardingApprove({
      scan_id: scan.scan_id,
      acknowledge_unverified: acknowledge,
      display_name: displayName.trim(),
    });
    if (!res.ok) {
      setWizardBusy(false);
      setWizardError(res.error ?? (en ? "Approval refused" : "رُفض الاعتماد"));
      return;
    }
    setWizardBusy(false);
    setApproved(res.data);
    setStep(4);
    setVersion((v) => v + 1);
  };

  const runDirectRegister = async () => {
    if (source === "mt5") {
      setWizardError(
        en
          ? "MT5 accounts link only through the unified entry above."
          : "حسابات MT5 تُربط فقط عبر المدخل الموحّد أعلاه.",
      );
      return;
    }
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    if (accountKind === "challenge" && !challengeSetupConfirmed) {
      setWizardError(
        en
          ? "Confirm that this login is enrolled in the challenge program and uses its existing binding and policy."
          : "أكّد تسجيل هذا الحساب في برنامج التحدي واستخدام الربط والسياسة المسجلين مسبقاً.",
      );
      return;
    }
    if (!login.trim()) {
      setWizardError(
        en
          ? "Enter the account login and, for MT5, its server."
          : "أدخل رقم الحساب وخادمه في MT5.",
      );
      return;
    }

    setWizardBusy(true);
    setWizardError(null);
    const res = await api.registerAccount({
      venue: effectiveVenue,
      venue_login: login.trim(),
      venue_server: "",
      account_kind: accountKind,
      provider: hint.trim(),
      provider_product_type: forTradersProductType,
      tournament_template_id: tournamentTemplateId,
      display_name: displayName.trim(),
    });
    if (!res.ok || res.source !== "live") {
      setWizardBusy(false);
      setWizardError(res.error ?? (en ? "Registration refused" : "رُفض التسجيل"));
      return;
    }
    setWizardBusy(false);
    setDirectRegistration(res.data);
    setSecrets({});
    setVersion((v) => v + 1);
    setStep(4);
  };

  // The form's single submit: one call to the orchestrated endpoint with
  // login + password + competition type + derived window. The server derives
  // the server, provider, program, policy and size, and performs the whole
  // registration. Never grants live consent, binds a strategy, or starts an
  // engine: the account stays monitoring-only until those separate,
  // governed steps happen.
  const submitMt5Registration = async () => {
    setWizardError(null);
    setWizardNotice(null);
    if (!canRegister) {
      setWizardError(registrationGateMessage);
      return;
    }
    const submittedLogin = login.trim();
    const submittedPassword = secrets.password ?? "";
    if (!submittedLogin || !submittedPassword.trim()) {
      setWizardError(
        en
          ? "Enter the MT5 login and password."
          : "أدخل رقم حساب MT5 وكلمة المرور.",
      );
      return;
    }
    const ordinary = accountType === "ordinary";
    const submittedServer = ordinaryServer.trim();
    if (ordinary && !submittedServer) {
      setWizardError(
        en
          ? "Choose a known server or write the broker's MT5 server name."
          : "اختر خادماً معروفاً أو اكتب اسم خادم MT5 لدى الوسيط.",
      );
      return;
    }
    const window = ordinary
      ? null
      : competitionWindowFor(competitionType, new Date());
    setWizardBusy(true);
    const res = await api.registerMt5Account({
      login: submittedLogin,
      password: submittedPassword,
      account_type: accountType,
      ...(ordinary
        ? { server: submittedServer }
        : {
            effective_from: window?.from,
            effective_until: window?.until,
          }),
    });
    setWizardBusy(false);
    if (!res.ok || res.source !== "live") {
      setWizardError(res.error ?? (en ? "Registration refused" : "رُفض التسجيل"));
      return;
    }
    setMt5Registration(res.data);
    setLogin("");
    setSecrets({});
    setVersion((v) => v + 1);
    const flags: string[] = [];
    if (res.data.server?.status === "pending_hub_credentials") {
      flags.push(
        en ? "server pending Hub credentials" : "الخادم بانتظار بيانات الـ Hub",
      );
    }
    if (res.data.server?.status === "free_text") {
      flags.push(
        en
          ? "free-text server, verified server-side"
          : "خادم مكتوب يدوياً، تم التحقق منه خادمياً",
      );
    }
    if (res.data.verification === "stored_unverified_probe_disabled") {
      flags.push(
        en
          ? "credentials stored unverified (probe disabled)"
          : "البيانات محفوظة غير متحقق منها (الفحص معطّل)",
      );
    }
    if (res.data.link_sync?.state === "pending_device_verification") {
      flags.push(
        en
          ? "queued for device verification; the cloud credential is erased once the device confirms"
          : "في قائمة تحقق الجهاز؛ تُمحى بيانات السحابة بعد تأكيد الجهاز",
      );
    }
    if (res.data.ea_question) {
      flags.push(en ? "EA question pending in writing" : "سؤال الـ EA معلّق كتابياً");
    }
    const registeredLabel =
      res.data.program ||
      (en ? "Ordinary MT5 account" : "حساب MT5 عادي");
    setWizardNotice(
      en
        ? `Registered ${registeredLabel} ${submittedLogin} — monitoring only.${flags.length ? ` ${flags.join("; ")}.` : ""}`
        : `تم تسجيل ${registeredLabel} ${submittedLogin} — مراقبة فقط.${flags.length ? ` ${flags.join("؛ ")}.` : ""}`,
    );
  };

  const vaultPayload = (): Record<string, string> => {
    if (source === "mt5") {
      return { login: login.trim(), password: secrets.password ?? "", server: server.trim() };
    }
    const out: Record<string, string> = {
      api_key: secrets.api_key ?? "",
      api_secret: secrets.api_secret ?? "",
    };
    if (cexVenue === "okx") out.passphrase = secrets.passphrase ?? "";
    return out;
  };

  const finishWizard = async (storeCredentials: boolean) => {
    setWizardError(null);
    if (storeCredentials && source === "mt5" && mt5ProbeDisabled) {
      setWizardError(
        en
          ? "MT5 credential verification is disabled on this deployment. Credentials were not sent or stored; retry after the operator enables the read-only MT5 probe."
          : "التحقق من بيانات MT5 معطّل في هذا النشر. لم تُرسل بيانات الاعتماد أو تُحفظ؛ أعد المحاولة بعد أن يفعّل المشغّل فاحص MT5 للقراءة فقط.",
      );
      return;
    }
    if (storeCredentials && approved?.account?.account_id) {
      setWizardBusy(true);
      const res = await api.setAccountCredentials(
        approved.account.account_id,
        vaultPayload(),
      );
      setWizardBusy(false);
      if (!res.ok) {
        setWizardError(
          res.error ??
            (en
              ? "The account was added, but the credentials were refused. Use Manage to retry."
              : "أُضيف الحساب لكن رُفضت البيانات. استخدم إدارة للمحاولة."),
        );
        return;
      }
    }
    resetWizard();
    setVersion((v) => v + 1);
  };


  // -- existing account management ---------------------------------------
  const openEditor = (row: AccountRow) => {
    if (openId === row.account_id) {
      setOpenId(null);
      return;
    }
    setOpenId(row.account_id);
    setDraft({});
    setRowError(row.account_id, null);
    setRowNote(row.account_id, null);
  };

  const saveCredentials = async (row: AccountRow) => {
    setRowError(row.account_id, null);
    setRowNote(row.account_id, null);
    if (venueKey(row.venue) === "mt5" && mt5ProbeDisabled) {
      setRowError(row.account_id,
        en
          ? "MT5 credential verification is disabled on this deployment; credentials were not sent."
          : "التحقق من بيانات MT5 معطّل في هذا النشر؛ لم تُرسل بيانات الاعتماد.",
      );
      return;
    }
    const fields = VENUE_FIELDS[(venueKey(row.venue) as Venue)] ?? [];
    const payload: Record<string, string> = {};
    for (const f of fields) {
      const val = draft[f.key];
      if (val !== undefined && val.trim() !== "") payload[f.key] = val.trim();
    }
    if (Object.keys(payload).length === 0) {
      setRowError(row.account_id, en ? "Enter at least one field" : "أدخل حقلاً واحداً على الأقل");
      return;
    }
    setBusy(true);
    const res = await api.setAccountCredentials(row.account_id, payload);
    setBusy(false);
    if (!res.ok) {
      // The backend refuses a partial submission whole, so the message it sends
      // (e.g. "password is required") is the most honest thing to show.
      setRowError(row.account_id, res.error ?? (en ? "Credentials refused" : "رُفضت البيانات"));
      return;
    }
    setDraft({});
    setRowNote(row.account_id,
      res.data?.complete
        ? en ? "All credentials set" : "اكتملت جميع البيانات"
        : en ? `Saved — still missing: ${(res.data?.missing ?? []).join(", ")}` : `حُفظ — الناقص: ${(res.data?.missing ?? []).join(", ")}`,
    );
    setVersion((v) => v + 1);
  };

  const removeAccount = async (row: AccountRow) => {
    setRowError(row.account_id, null);
    setRowNote(row.account_id, null);
    setBusy(true);
    const res = await api.deleteAccount(row.account_id);
    setBusy(false);
    if (!res.ok) {
      setRowError(row.account_id, res.error ?? (en ? "Delete refused" : "رُفض الحذف"));
      return;
    }
    setOpenId(null);
    setVersion((v) => v + 1);
  };

  // Re-verify a stored_unverified account through the device probe:
  // the exit path from the declared state. Grants no consent and
  // starts no worker; the list re-reads the flipped state.
  const reverifyAccount = async (row: AccountRow) => {
    setRowError(row.account_id, null);
    setRowNote(row.account_id, null);
    setBusy(true);
    const res = await api.verifyAccountIdentity(row.account_id);
    setBusy(false);
    if (!res.ok) {
      const reentry = (res.error ?? "").includes("re-link the account");
      setRowError(row.account_id,
        reentry
          ? en
            ? "No stored credential for device verification — re-link the account through the MT5 form above (same login, password and server); it will queue device verification automatically"
            : "لا اعتماد محفوظ لتحقق الجهاز — أعد ربط الحساب من نموذج MT5 أعلاه (نفس الرقم وكلمة المرور والخادم) وسيُدرج في قائمة تحقق الجهاز تلقائياً"
          : res.error ??
            (en
              ? "Re-verification refused; account stays unverified"
              : "رُفضت إعادة التحقق؛ يبقى الحساب غير متحقق منه"),
      );
      return;
    }
    const queued =
      (res.data as { link_sync?: { state?: string } }).link_sync?.state ===
      "pending_device_verification";
    setRowNote(row.account_id,
      queued
        ? en
          ? "Queued for device verification; the account stays unverified until the device confirms"
          : "أُدرج في قائمة تحقق الجهاز؛ يبقى الحساب غير متحقق حتى يؤكد الجهاز"
        : en
          ? "Identity verified on the device"
          : "تم التحقق من الهوية على الجهاز",
    );
    setVersion((v) => v + 1);
  };

  // -- Accounts rearrangement (approved prototype) -----------------------
  // Compact list first; the linking wizard is an independent view opened
  // by its button; one account opens its own page with six tabs over the
  // existing panels. No linking/verification/consent logic changes: the
  // tabs only open the same editor/learning/desk panels as before.
  const [accountsView, setAccountsView] =
    useState<"list" | "wizard" | "account">("list");
  const [selectedAccountId, setSelectedAccountId] = useState<string | null>(null);
  const [accountTab, setAccountTab] = useState<
    "overview" | "trades" | "desk" | "risk" | "learning" | "settings"
  >("overview");
  // Competitions timeline/management are operator work: same local
  // operator-mode flag the shell toggle writes, read at mount.
  const operatorMode =
    typeof window !== "undefined" &&
    window.localStorage.getItem("taig-operator-mode") === "1";
  const selectedRow = rows.find((row) => row.account_id === selectedAccountId) ?? null;
  const applyAccountTab = (
    row: AccountRow,
    tab: "overview" | "trades" | "desk" | "risk" | "learning" | "settings",
  ) => {
    setAccountTab(tab);
    setLearningOpenId(tab === "learning" ? row.account_id : null);
    setDeskOpenId(tab === "desk" || tab === "risk" ? row.account_id : null);
    if (tab === "settings") {
      setOpenId(row.account_id);
      setDraft({});
    } else {
      setOpenId(null);
    }
  };
  const openAccount = (row: AccountRow) => {
    setSelectedAccountId(row.account_id);
    setAccountsView("account");
    applyAccountTab(row, "overview");
  };
  const ACCOUNT_TABS = [
    { id: "overview", ar: "نظرة عامة", en: "Overview" },
    { id: "trades", ar: "التوصيات والصفقات", en: "Recommendations & trades" },
    { id: "desk", ar: "الاستراتيجية والمكتب", en: "Strategy & desk" },
    { id: "risk", ar: "المخاطر والتفويض", en: "Risk & authorization" },
    { id: "learning", ar: "التعلم", en: "Learning" },
    { id: "settings", ar: "الإعدادات", en: "Settings" },
  ] as const;

  return (
    <div>
      <PageHeader
        title={en ? "My Accounts" : "حساباتي"}
        subtitle={
          en
            ? "One entry point: MT5 login + password, and the server, program, policy and size are derived. Registration never creates a baseline or arms live trading."
            : "مدخل واحد: رقم MT5 وكلمة المرور، والخادم والبرنامج والسياسة والحجم مشتقة. التسجيل لا ينشئ خط أساس ولا يفعّل التداول الحي."
        }
        lang={lang}
        actions={
          <StateChip
            label={sourceLabel === "live" ? "● LIVE" : sourceLabel === "loading" ? (en ? "● LOADING" : "● تحميل") : en ? "● DOWN" : "● متوقف"}
            color={sourceLabel === "live" ? "#22c55e" : "#f59e0b"}
          />
        }
      />

      <AdminUsersCard lang={lang} />
      <BybitTestnetEnrolmentForm lang={lang} />
      <BybitLiveEnrolmentForm lang={lang} />

      {/* Rearranged accounts: compact list first, wizard independent,
          one account page with six tabs. */}
      {accountsView === "list" && (
        <div>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap", marginBottom: "1rem" }}>
            <SectionLabel lang={lang}>{en ? "MY ACCOUNTS" : "حساباتي"}</SectionLabel>
            <Btn variant="primary" onClick={() => setAccountsView("wizard")}>
              {en ? "Link a new account" : "ربط حساب جديد"}
            </Btn>
          </div>
          {sourceLabel !== "live" && (
            <Card>
              {sourceLabel === "loading" ? (
                <LoadingState lang={lang} label={en ? "Loading accounts…" : "جارٍ تحميل الحسابات…"} />
              ) : (
                <UnreachableState
                  lang={lang}
                  hint={
                    en
                      ? "Your accounts are read live. The API could not be reached, so none are shown — nothing is fabricated."
                      : "تُقرأ حساباتك مباشرةً. تعذّر الوصول إلى الواجهة، لذا لا يُعرض أي منها — لا يُختلق شيء."
                  }
                />
              )}
            </Card>
          )}
          {sourceLabel === "live" && rows.length === 0 && (
            <EmptyState
              lang={lang}
              title={en ? "No accounts yet" : "لا حسابات بعد"}
              hint={en ? "Use Link a new account to add your first account." : "استخدم ربط حساب جديد لإضافة أول حساب."}
            />
          )}
          {sourceLabel === "live" && rows.length > 0 && (
            <Card className="glass-panel" style={{ marginBottom: "1.25rem" }}>
              {rows.map((row) => (
                <button
                  key={row.account_id}
                  type="button"
                  onClick={() => openAccount(row)}
                  style={{
                    display: "flex", justifyContent: "space-between", alignItems: "center",
                    gap: 12, flexWrap: "wrap", width: "100%", textAlign: "start",
                    background: "transparent", border: "none",
                    borderBottom: "1px solid var(--border)", padding: "10px 4px",
                    cursor: "pointer", color: "inherit", fontFamily: ff(lang),
                  }}
                >
                  <span>
                    <strong style={{ fontFamily: fd(lang), fontSize: "0.92rem" }}>
                      {row.display_name || `${VENUE_LABEL[venueKey(row.venue)] ?? row.venue} ${row.venue_login}`}
                    </strong>
                    <span style={{ display: "block", fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", marginTop: 2 }}>
                      {row.venue_server || VENUE_LABEL[venueKey(row.venue)] || row.venue}
                      {" · "}{en ? "Owner: " : "المالك: "}{ownerLabelFor(row)}
                    </span>
                  </span>
                  <span style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <span style={{ fontSize: "0.74rem", color: "var(--muted-foreground)" }}>{balanceLabelFor(row)}</span>
                    <StateChip
                      label={
                        row.liveAuthorization?.authorized
                          ? en ? "LIVE-AUTHORIZED" : "مخوّل حياً"
                          : row.verification?.status === "stored_unverified"
                            ? en ? "UNVERIFIED" : "غير متحقق منه"
                            : en ? "MONITORING ONLY" : "مراقبة فقط"
                      }
                      color={row.liveAuthorization?.authorized ? "#22c55e" : "#f59e0b"}
                    />
                  </span>
                </button>
              ))}
            </Card>
          )}
        </div>
      )}
      {accountsView === "wizard" && (
        <div style={{ marginBottom: "0.75rem" }}>
          <Btn variant="ghost" onClick={() => setAccountsView("list")}>
            {en ? "← Back to my accounts" : "عودة إلى حساباتي ←"}
          </Btn>
        </div>
      )}
      {accountsView === "account" && selectedRow && (
        <div style={{ marginBottom: "1rem" }}>
          <Btn variant="ghost" onClick={() => setAccountsView("list")}>
            {en ? "← Back to my accounts" : "عودة إلى حساباتي ←"}
          </Btn>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 12 }} role="tablist">
            {ACCOUNT_TABS.map((tab) => (
              <Btn
                key={tab.id}
                variant={accountTab === tab.id ? "primary" : "ghost"}
                onClick={() => applyAccountTab(selectedRow, tab.id)}
              >
                {en ? tab.en : tab.ar}
              </Btn>
            ))}
          </div>
          {accountTab === "trades" && (
            <div style={{ marginTop: 12 }}>
              <AccountExecutionTable lang={lang} accountId={selectedRow.account_id} />
              <Suspense fallback={<LoadingState lang={lang} label={en ? "Loading execution…" : "جارٍ تحميل التنفيذ…"} />}>
                <ExecutionCenterPage lang={lang} embedded accountLogin={selectedRow.venue_login} />
              </Suspense>
            </div>
          )}
          {accountTab === "desk" && (
            <div style={{ marginTop: 12 }}>
              <Suspense fallback={<LoadingState lang={lang} label={en ? "Loading paper desk…" : "جارٍ تحميل مكتب الورق…"} />}>
                <PaperWorkflowPage lang={lang} embedded />
              </Suspense>
            </div>
          )}
        </div>
      )}

      {/* Smart Account Onboarding wizard — independent view */}
      {accountsView === "wizard" && (
      <Card className="glass-panel" style={{ marginBottom: "1.25rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
          <SectionLabel lang={lang}>{en ? "LINK A NEW ACCOUNT" : "ربط حساب جديد"}</SectionLabel>
          {step !== 1 && (
            <Btn variant="ghost" onClick={resetWizard} disabled={wizardBusy}>
              {en ? "Start over" : "البدء من جديد"}
            </Btn>
          )}
        </div>

        <StepBar step={step} lang={lang} direct={registrationMode === "direct"} />
        {ownerOverride && (
          <div style={{ ...hintStyle(en, lang), color: "#22c55e", marginTop: 10 }}>
            {en
              ? "Permanent owner service access: no subscription renewal is required to add an account. MT5 accounts link only through the unified entry above; CAN_TRADE is still required."
              : "وصول المالك للخدمات دائم: لا يلزم تجديد اشتراك لإضافة حساب. حسابات MT5 تُربط فقط عبر المدخل الموحّد أعلاه؛ ويظل استحقاق CAN_TRADE مطلوباً."}
          </div>
        )}
        {planInactive ? (
          <div
            role="status"
            style={{
              marginTop: 14,
              padding: 14,
              border: "1px solid var(--border)",
              borderRadius: 8,
              display: "grid",
              gap: 8,
              fontFamily: ff(lang),
            }}
          >
            <div style={{ fontSize: "0.9rem", fontWeight: 600 }}>
              {en
                ? "An active plan is required to link an MT5 account — plans are launch pending"
                : "يلزم خطة نشطة لربط حساب MT5 — الخطط قيد الإطلاق"}
            </div>
            <div style={{ fontSize: "0.78rem", color: "var(--muted-foreground)" }}>
              {en
                ? "Linking an MT5 account requires an active plan. Your account is free/inactive, so the linking form is not shown."
                : "يتطلب ربط حساب MT5 خطة مفعّلة. حسابك مجاني/غير مفعّل، لذا لا يظهر نموذج الربط."}
            </div>
            {onUpgrade && (
              <div>
                <Btn variant="primary" onClick={onUpgrade}>
                  {en ? "Plans — launch pending" : "الخطط — قيد الإطلاق"}
                </Btn>
              </div>
            )}
          </div>
        ) : (
          !canRegister && (
            <div style={{ ...hintStyle(en, lang), color: "#f59e0b", marginTop: 10 }}>
              {registrationGateMessage}
            </div>
          )
        )}

        {/* Quick add — the first thing shown: provider, login + password,
            everything else derived. The step machine behind it is unchanged. */}
        {step === 1 && !planInactive && (
          <div className="glass-panel registry-glass-card" style={{ marginTop: 14 }}>
            <SectionLabel lang={lang}>
              {source === "mt5"
                ? quickAddShowsPassword
                  ? en ? "QUICK ADD — LOGIN & PASSWORD" : "إضافة سريعة — رقم الحساب وكلمة المرور"
                  : en ? "QUICK ADD — ACCOUNT NUMBER" : "إضافة سريعة — رقم الحساب"
                : en ? "QUICK ADD — UID & API KEYS" : "إضافة سريعة — المعرّف ومفاتيح API"}
            </SectionLabel>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              <Btn
                variant={quickProviderKey === "fortraders" ? "primary" : "ghost"}
                onClick={() => {
                  setSource("mt5");
                  setAccountType("monthly");
                  setCompetitionType("monthly");
                  setChallengeProgram(monthlyClashNameFor(new Date()));
                  setHint("For Traders");
                  setServer("FTTrading-Server");
                  setDiscovery(null);
                  setScan(null);
                  setChallengeSetupConfirmed(false);
                  setWizardNotice(null);
                }}
              >
                For Traders
              </Btn>
              {(["okx", "binance", "bybit"] as Venue[]).map((v) => (
                <Btn
                  key={v}
                  variant={quickProviderKey === v ? "primary" : "ghost"}
                  onClick={() => {
                    setSource("cex");
                    setCexVenue(v);
                    setHint(VENUE_LABEL[v]);
                    setServer("");
                    setDiscovery(null);
                    setScan(null);
                    setChallengeSetupConfirmed(false);
                    setWizardNotice(null);
                  }}
                >
                  {VENUE_LABEL[v]}
                </Btn>
              ))}
            </div>
            {source === "mt5" && (
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
                {(["monthly", "wednesday", "ordinary"] as Mt5AccountType[]).map((type) => (
                  <Btn
                    key={type}
                    variant={accountType === type ? "primary" : "ghost"}
                    onClick={() => {
                      setAccountType(type);
                      setWizardNotice(null);
                      if (type === "ordinary") {
                        setHint("");
                        setServer("");
                      } else {
                        setCompetitionType(type);
                        setChallengeProgram(competitionProgramFor(type, new Date()));
                        setHint("For Traders");
                        setServer("FTTrading-Server");
                      }
                    }}
                  >
                    {type === "monthly"
                      ? en ? "Monthly Clash" : "المسابقة الشهرية"
                      : type === "wednesday"
                        ? en ? "Wednesday Clash" : "مسابقة الأربعاء"
                        : en ? "Ordinary MT5 account" : "حساب MT5 عادي"}
                  </Btn>
                ))}
              </div>
            )}
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
              {source === "mt5" ? (
                <>
                  <Field
                    lang={lang}
                    label={en ? "MT5 login" : "رقم حساب MT5"}
                    value={login}
                    onChange={(value) => {
                      setLogin(value);
                      setChallengeEnrollmentSource("");
                      setChallengeSetupConfirmed(false);
                    }}
                  />
                  <Field
                    lang={lang}
                    label="password"
                    secret
                    value={secrets.password ?? ""}
                    onChange={(v) => setSecrets((s) => ({ ...s, password: v }))}
                  />
                  {accountType === "ordinary" ? (
                    <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.04em" }}>
                        {en ? "MT5 server" : "خادم MT5"}
                      </span>
                      <input
                        type="text"
                        list="mt5-known-servers"
                        value={ordinaryServer}
                        placeholder={
                          en
                            ? "known server or broker server name"
                            : "خادم معروف أو اسم خادم الوسيط"
                        }
                        onChange={(e) => setOrdinaryServer(e.target.value)}
                        autoComplete="off"
                        style={{
                          padding: "6px 9px",
                          borderRadius: 5,
                          border: "1px solid var(--border)",
                          background: "var(--muted)",
                          color: "var(--foreground)",
                          fontSize: "0.78rem",
                          fontFamily: "var(--font-body)",
                          minWidth: 220,
                        }}
                      />
                      <datalist id="mt5-known-servers">
                        {knownServers.map((item) => (
                          <option key={item.server} value={item.server}>
                            {item.provider}
                          </option>
                        ))}
                      </datalist>
                      <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                        {en
                          ? "Choose a known server or write the broker's server; it is verified server-side before anything is stored."
                          : "اختر خادماً معروفاً أو اكتب خادم الوسيط؛ يتم التحقق منه خادمياً قبل حفظ أي شيء."}
                      </span>
                    </label>
                  ) : (
                    <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang), paddingBottom: 6 }}>
                      {en ? "Server (auto-derived): " : "الخادم (مشتق تلقائياً): "}
                      {server || "FTTrading-Server"}
                    </div>
                  )}
                </>
              ) : (
                <>
                  <Field
                    lang={lang}
                    label={en ? "account UID" : "معرّف الحساب"}
                    value={login}
                    onChange={(value) => {
                      setLogin(value);
                      setChallengeEnrollmentSource("");
                      setChallengeSetupConfirmed(false);
                    }}
                  />
                  <Field
                    lang={lang}
                    label="api_key"
                    value={secrets.api_key ?? ""}
                    onChange={(v) => setSecrets((s) => ({ ...s, api_key: v }))}
                  />
                  <Field
                    lang={lang}
                    label="api_secret"
                    secret
                    value={secrets.api_secret ?? ""}
                    onChange={(v) => setSecrets((s) => ({ ...s, api_secret: v }))}
                  />
                  {cexVenue === "okx" && (
                    <Field
                      lang={lang}
                      label="passphrase"
                      secret
                      value={secrets.passphrase ?? ""}
                      onChange={(v) => setSecrets((s) => ({ ...s, passphrase: v }))}
                    />
                  )}
                </>
              )}
            </div>
            <div style={{ display: "grid", gap: 4, marginTop: 12, padding: 10, border: "1px solid var(--border)", borderRadius: 8, fontSize: "0.72rem", fontFamily: ff(lang) }}>
              <div>
                <span style={{ color: "var(--muted-foreground)" }}>{en ? "Program (derived): " : "البرنامج (مشتق): "}</span>
                {accountType === "ordinary"
                  ? en
                    ? "none — ordinary MT5 account, monitoring only"
                    : "لا يوجد — حساب MT5 عادي، مراقبة فقط"
                  : (selectedChallengePolicyOption?.program || challengeProgram.trim()) ||
                    (en ? "choose a competition in the details step below" : "اختر مسابقة في خطوة التفاصيل أدناه")}
                {accountType !== "ordinary" && !selectedChallengePolicyOption && isDefaultMonthlyProgram && (
                  <span style={{ color: "var(--muted-foreground)" }}>
                    {en ? " (default)" : " (افتراضي)"}
                  </span>
                )}
              </div>
              <div>
                <span style={{ color: "var(--muted-foreground)" }}>{en ? "Instruments (derived): " : "الأدوات (مشتقة): "}</span>
                {accountType === "ordinary"
                  ? en
                    ? "none — no competition policy"
                    : "لا يوجد — بلا سياسة مسابقة"
                  : (selectedChallengePolicyOption?.program || challengeProgram.trim())
                  ? derivedInstrumentsFor(
                      selectedChallengePolicyOption?.program || challengeProgram.trim(),
                      en,
                      selectedChallengePolicyOption?.policies[0]?.instruments?.allowed_symbols?.length,
                    )
                  : derivedInstrumentsFor(competitionProgramFor(competitionType, new Date()), en)}
              </div>
              <div>
                <span style={{ color: "var(--muted-foreground)" }}>{en ? "Position sizing (derived): " : "حجم المركز (مشتق): "}</span>
                {accountType === "ordinary"
                  ? en
                    ? "none — no policy, monitoring only"
                    : "لا يوجد — بلا سياسة، مراقبة فقط"
                  : en
                    ? "6% of equity — pilot cap"
                    : "٦٪ من رأس المال — سقف تجريبي"}
              </div>
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
              {source === "mt5" && (
                <Btn variant="primary" onClick={submitMt5Registration} disabled={wizardBusy || !canRegister}>
                  {wizardBusy
                    ? en ? "Registering…" : "جارٍ التسجيل…"
                    : en ? "Register account" : "تسجيل الحساب"}
                </Btn>
              )}
              {source === "cex" && (
                <Btn variant="primary" onClick={runDiscover} disabled={wizardBusy}>
                  {wizardBusy
                    ? en ? "Searching…" : "جارٍ البحث…"
                    : en ? "Continue to details & scan" : "متابعة إلى التفاصيل والفحص"}
                </Btn>
              )}
            </div>
            {mt5Registration && (
              <div role="status" style={{ display: "grid", gap: 4, marginTop: 12, padding: 10, border: "1px solid var(--border)", borderRadius: 8, fontSize: "0.72rem", fontFamily: ff(lang) }}>
                <div>
                  <span style={{ color: "var(--muted-foreground)" }}>{en ? "Registered: " : "تم التسجيل: "}</span>
                  {mt5Registration.program ||
                    (en ? "Ordinary MT5 account" : "حساب MT5 عادي")}{" "}
                  {mt5Registration.account?.venue_login ?? ""}
                </div>
                <div>
                  <span style={{ color: "var(--muted-foreground)" }}>{en ? "Verification: " : "التحقق: "}</span>
                  {mt5Registration.verification}
                </div>
                <div>
                  <span style={{ color: "var(--muted-foreground)" }}>{en ? "Server: " : "الخادم: "}</span>
                  {mt5Registration.server?.resolved
                    ? mt5Registration.server.server
                    : en ? "pending Hub credentials" : "بانتظار بيانات الـ Hub"}
                </div>
                <div>
                  <span style={{ color: "var(--muted-foreground)" }}>{en ? "Baseline: " : "خط الأساس: "}</span>
                  {en ? "pending terminal capture" : "بانتظار التقاط الطرفية"}
                </div>
                <div>
                  <span style={{ color: "var(--muted-foreground)" }}>{en ? "Trading: " : "التداول: "}</span>
                  {en ? "monitoring only — no live consent granted" : "مراقبة فقط — بلا موافقة حية"}
                </div>
                {mt5Registration.ea_question && (
                  <div style={{ color: "#f59e0b" }}>
                    {en ? "EA question pending in writing." : "سؤال الـ EA معلّق كتابياً."}
                  </div>
                )}
              </div>
            )}
            <div style={hintStyle(en, lang)}>
              {en
                ? "Discovery is read-only. Program, instruments and sizing are derived from the competition — they are shown, not typed."
                : "الاكتشاف للقراءة فقط. البرنامج والأدوات والحجم مشتقة من المسابقة — تُعرض ولا تُكتب."}
            </div>
          </div>
        )}

        {step === 1 && !planInactive && source === "cex" && (
          <div style={{ marginTop: 12 }}>
            <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em", marginBottom: 8 }}>
              {en ? "SETUP DETAILS — SOURCE, TYPE & DISCOVERY" : "تفاصيل الإعداد — المصدر والنوع والاكتشاف"}
            </div>
            <div style={labelStyle}>{en ? "1 · SOURCE" : "١ · المصدر"}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              {(["mt5", "cex"] as Source[]).map((s) => (
                <Btn
                  key={s}
                  variant={s === source ? "primary" : "ghost"}
                  onClick={() => {
                    setSource(s);
                    if (s !== "mt5") setForTradersProductType("");
                    if (s !== "mt5") setTournamentTemplateId("");
                    setDiscovery(null);
                    setScan(null);
                    setChallengeSetupConfirmed(false);
                    setWizardNotice(null);
                  }}
                >
                  {en ? SOURCE_LABEL[s].en : SOURCE_LABEL[s].ar}
                </Btn>
              ))}
            </div>

            <div style={labelStyle}>{en ? "2 · ACCOUNT TYPE" : "٢ · نوع الحساب"}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
              {(["challenge", "real", "demo"] as AccountKind[]).map((k) => (
                <Btn
                  key={k}
                  variant={k === accountKind ? "primary" : "ghost"}
                  onClick={() => {
                    setAccountKind(k);
                    if (k !== "demo") setTournamentTemplateId("");
                    setDiscovery(null);
                    setScan(null);
                    setChallengeSetupConfirmed(false);
                    setWizardNotice(null);
                  }}
                >
                  {en ? KIND_LABEL[k].en : KIND_LABEL[k].ar}
                </Btn>
              ))}
            </div>

            {source === "cex" && (
              <>
                <div style={labelStyle}>{en ? "3 · EXCHANGE" : "٣ · المنصة"}</div>
                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 12 }}>
                  {(["binance", "okx", "bybit"] as Venue[]).map((v) => (
                    <Btn
                      key={v}
                      variant={v === cexVenue ? "primary" : "ghost"}
                      onClick={() => setCexVenue(v)}
                    >
                      {VENUE_LABEL[v]}
                    </Btn>
                  ))}
                </div>
              </>
            )}

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end", marginBottom: 10 }}>
              <Field
                lang={lang}
                label={
                  en
                    ? "provider / firm / exchange name (optional)"
                    : "اسم الوسيط أو شركة التمويل أو المنصة (اختياري)"
                }
                value={hint}
                onChange={(value) => {
                  setHint(value);
                  if (forTradersProductType && !isForTradersProvider(value)) {
                    setForTradersProductType("");
                  }
                  if (tournamentTemplateId && !isForTradersProvider(value)) {
                    setTournamentTemplateId("");
                  }
                  setChallengePolicyOptionKey("");
                  setChallengeProgram("");
                  setChallengeEnrollmentSource("");
                  setChallengeSetupConfirmed(false);
                }}
              />
              <Btn variant="primary" onClick={runDiscover} disabled={wizardBusy}>
                {wizardBusy
                  ? en ? "Searching…" : "جارٍ البحث…"
                  : en ? "Discover provider & server" : "اكتشاف المزوّد والخادم"}
              </Btn>
            </div>

            <div style={hintStyle(en, lang)}>
              {en
                ? "Discovery is read-only and asks for no credential. It searches verified provider/server memory first; you only add what it cannot find."
                : "الاكتشاف للقراءة فقط ولا يطلب أي بيانات اعتماد. يبحث أولاً في ذاكرة المزوّدين والخوادم الموثّقة؛ ولا تضيف إلا ما لا يجده."}
            </div>
          </div>
        )}

        {step === 2 && (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              <StateChip
                label={source === "mt5" ? "MT5" : VENUE_LABEL[cexVenue]}
                color="#38bdf8"
              />
              <StateChip
                label={(en ? KIND_LABEL[accountKind].en : KIND_LABEL[accountKind].ar).toUpperCase()}
                color={KIND_COLOR[accountKind] ?? "#f59e0b"}
              />
              {discovery?.connector && (
                <StateChip
                  label={`${discovery.connector.id} · ${en ? "READ-ONLY" : "للقراءة فقط"}`}
                  color="#a78bfa"
                />
              )}
            </div>

            <div style={labelStyle}>{en ? "REGISTRATION METHOD" : "طريقة التسجيل"}</div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 10 }}>
              <Btn
                variant={registrationMode === "verify" ? "primary" : "ghost"}
                onClick={() => setRegistrationMode("verify")}
              >
                {en ? "Read-only verification" : "تحقق للقراءة فقط"}
              </Btn>
              {canRegister && (
                <Btn
                  variant={registrationMode === "direct" ? "primary" : "ghost"}
                  onClick={() => {
                    setRegistrationMode("direct");
                    setSecrets({});
                    setScan(null);
                  }}
                >
                  {en ? "Direct · unverified" : "مباشر · غير متحقق"}
                </Btn>
              )}
            </div>

            {discovery && discovery.candidates.length > 0 && (
              <div style={{ marginBottom: 12 }}>
                <div style={labelStyle}>{en ? "CANDIDATES" : "المرشّحون"}</div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {discovery.candidates.slice(0, 6).map((c, idx) => (
                    <Btn
                      key={`${c.provider}-${c.server}-${idx}`}
                      variant="ghost"
                      onClick={() => applyCandidate(c)}
                    >
                      {(c.provider || c.venue || "?")}
                      {c.server ? ` · ${c.server}` : ""}
                      {` · ${(en ? CONFIDENCE_LABEL[c.confidence]?.en : CONFIDENCE_LABEL[c.confidence]?.ar) ?? c.confidence}`}
                    </Btn>
                  ))}
                </div>
              </div>
            )}

            {source === "mt5" && (
              <div style={{ marginBottom: 12, padding: 12, border: "1px solid var(--border)", borderRadius: 8 }}>
                <div style={labelStyle}>
                  {en ? "FORTRADERS · MT5 PRODUCT CHANNEL" : "قناة منتجات ForTraders · MT5"}
                </div>
                <label style={{ display: "flex", flexDirection: "column", gap: 5, marginTop: 8 }}>
                  <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {en ? "monthly tournament model (optional)" : "نموذج المسابقة الشهرية (اختياري)"}
                  </span>
                  <select
                    value={tournamentTemplateId}
                    disabled={accountKind !== "demo" || tournamentTemplates.length === 0}
                    onChange={(event) => {
                      const templateId = event.target.value;
                      setTournamentTemplateId(templateId);
                      if (templateId) setHint("For Traders");
                    }}
                    style={{
                      padding: "6px 9px",
                      borderRadius: 5,
                      border: "1px solid var(--border)",
                      background: "var(--muted)",
                      color: "var(--foreground)",
                      fontSize: "0.78rem",
                      fontFamily: "var(--font-body)",
                      minWidth: 250,
                    }}
                  >
                    <option value="">
                      {tournamentTemplates.length
                        ? (en ? "No tournament template" : "بدون نموذج مسابقة")
                        : (en ? "Template catalog unavailable" : "دليل النماذج غير متاح")}
                    </option>
                    {tournamentTemplates.map((template) => (
                      <option key={template.id} value={template.id}>
                        {en ? template.label_en : template.label_ar}
                      </option>
                    ))}
                  </select>
                </label>
                {accountKind !== "demo" && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 6 }}>
                    {en ? "Select Demo account type to use this template." : "اختر نوع الحساب التجريبي لاستخدام هذا النموذج."}
                  </div>
                )}
                {selectedTournamentTemplate && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 6 }}>
                    {en
                      ? "This versioned template records the monthly MT5 Demo model only. It does not prove event enrollment or fee, import event rules, create an event binding or baseline, or authorize trading."
                      : "يسجل هذا النموذج ذو الإصدار نموذج MT5 التجريبي الشهري فقط. لا يثبت التسجيل في فعالية أو رسومها، ولا يستورد قواعد نسخة، ولا ينشئ ربط فعالية أو خط أساس، ولا يمنح إذن تداول."}
                  </div>
                )}
                <label style={{ display: "flex", flexDirection: "column", gap: 5, marginTop: 8 }}>
                  <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {en ? "optional account / tournament product type" : "نوع منتج الحساب / المسابقة (اختياري)"}
                  </span>
                  <select
                    value={forTradersProductType}
                    disabled={forTradersCatalog.source !== "live"}
                    onChange={(event) => {
                      const typeId = event.target.value;
                      setForTradersProductType(typeId);
                      if (typeId && !isForTradersProvider(hint)) {
                        setHint("For Traders");
                      }
                    }}
                    style={{
                      padding: "6px 9px",
                      borderRadius: 5,
                      border: "1px solid var(--border)",
                      background: "var(--muted)",
                      color: "var(--foreground)",
                      fontSize: "0.78rem",
                      fontFamily: "var(--font-body)",
                      minWidth: 250,
                    }}
                  >
                    <option value="">
                      {forTradersCatalog.source === "loading"
                        ? (en ? "Loading curated product catalog…" : "جارٍ تحميل دليل المنتجات...")
                        : forTradersCatalog.source !== "live"
                          ? (en ? "Live catalog unavailable" : "الدليل الحي غير متاح")
                          : (en ? "No ForTraders product label" : "بدون تصنيف منتج ForTraders")}
                    </option>
                    {[...new Set(forTradersCatalog.data?.account_types.map((item) => item.group) ?? [])]
                      .map((group) => (
                        <optgroup key={group} label={group}>
                          {forTradersCatalog.data?.account_types
                            .filter((item) => item.group === group)
                            .map((item) => (
                              <option
                                key={item.id}
                                value={item.id}
                                disabled={!item.selection_enabled}
                              >
                                {en ? item.label_en : item.label_ar}
                              </option>
                            ))}
                        </optgroup>
                      ))}
                  </select>
                </label>
                <div style={{ ...hintStyle(en, lang), marginTop: 8 }}>
                  {en
                    ? `Curated public catalog reviewed ${forTradersCatalog.data?.reviewed_at || "—"}; not a live offer or price feed. This selection is an unverified label only: it does not prove purchase, enrollment, event fee, account kind, policy, or trading permission.`
                    : `دليل عام مُراجع بتاريخ ${forTradersCatalog.data?.reviewed_at || "—"}؛ وليس عروضاً أو أسعاراً مباشرة. هذا الاختيار تصنيف غير متحقق فقط؛ لا يثبت الشراء أو التسجيل أو رسوم الفعالية أو نوع الحساب أو السياسة أو صلاحية التداول.`}
                </div>
                {selectedForTradersProduct && (
                  <div style={{ marginTop: 8, fontSize: "0.7rem" }}>
                    <div>
                      {en ? "Catalog class" : "تصنيف الدليل"}:{" "}
                      {en
                        ? PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].en
                        : PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].ar}
                      {" · "}
                      {en
                        ? selectedForTradersProduct.fee_model_en
                        : selectedForTradersProduct.fee_model_ar}
                      {" · "}
                      {en
                        ? `MT5 status: ${MT5_COMPATIBILITY_LABEL[selectedForTradersProduct.mt5_compatibility]?.en
                          ?? selectedForTradersProduct.mt5_compatibility}`
                        : `حالة MT5: ${MT5_COMPATIBILITY_LABEL[selectedForTradersProduct.mt5_compatibility]?.ar
                          ?? selectedForTradersProduct.mt5_compatibility}`}
                    </div>
                    <a
                      href={selectedForTradersProduct.source_url}
                      target="_blank"
                      rel="noreferrer"
                      style={{ color: "var(--primary)", overflowWrap: "anywhere" }}
                    >
                      {en ? "Open product source" : "فتح مصدر المنتج"}
                    </a>
                  </div>
                )}
                {forTradersProductType && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 8 }}>
                    {en
                      ? "For a selected For Traders type, a successful MT5 identity and account-kind check automatically registers the account. Credentials and worker startup remain a separate explicit action; no program is bound and no trading is armed."
                      : "عند اختيار نوع For Traders، يؤدي نجاح تحقق MT5 من الهوية ونوع الحساب إلى تسجيل الحساب تلقائياً. يبقى حفظ الاعتماد وبدء العامل إجراءً صريحاً منفصلاً؛ ولا يُربط برنامج ولا يُفعّل التداول."}
                  </div>
                )}
                {tournamentTemplateId && (
                  <div style={{ ...hintStyle(en, lang), marginTop: 8 }}>
                    {en
                      ? "A successful read-only MT5 verification automatically registers this selected monthly-template account. Credential storage and monitoring remain separate explicit actions."
                      : "يؤدي نجاح تحقق MT5 للقراءة فقط إلى تسجيل هذا الحساب المختار وفق النموذج الشهري تلقائياً. يظل حفظ بيانات الاعتماد وبدء المراقبة إجراءين منفصلين وصريحين."}
                  </div>
                )}
              </div>
            )}

            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
              {source === "mt5" && (
                <Field
                  lang={lang}
                  label={en ? "MT5 server" : "خادم MT5"}
                  value={server}
                  onChange={(value) => {
                    setServer(value);
                    setChallengeEnrollmentSource("");
                    setChallengeSetupConfirmed(false);
                  }}
                  placeholder={discovery?.questions.find((q) => q.field === "server")?.prefill ?? ""}
                />
              )}
              <Field
                lang={lang}
                label={source === "mt5" ? (en ? "login" : "رقم الحساب") : en ? "account UID" : "معرّف الحساب"}
                value={login}
                onChange={(value) => {
                  setLogin(value);
                  setChallengeEnrollmentSource("");
                  setChallengeSetupConfirmed(false);
                }}
              />
              {source === "mt5" ? (
                registrationMode === "direct" || mt5ProbeDisabled ? null : (
                  <Field
                    lang={lang}
                    label="password"
                    secret
                    value={secrets.password ?? ""}
                    onChange={(v) => setSecrets((s) => ({ ...s, password: v }))}
                  />
                )
              ) : (
                registrationMode === "direct" ? null : (
                  <>
                    <Field
                      lang={lang}
                      label="api_key"
                      value={secrets.api_key ?? ""}
                      onChange={(v) => setSecrets((s) => ({ ...s, api_key: v }))}
                    />
                    <Field
                      lang={lang}
                      label="api_secret"
                      secret
                      value={secrets.api_secret ?? ""}
                      onChange={(v) => setSecrets((s) => ({ ...s, api_secret: v }))}
                    />
                    {cexVenue === "okx" && (
                      <Field
                        lang={lang}
                        label="passphrase"
                        secret
                        value={secrets.passphrase ?? ""}
                        onChange={(v) => setSecrets((s) => ({ ...s, passphrase: v }))}
                      />
                    )}
                  </>
                )
              )}
              <Field
                lang={lang}
                label={en ? "display name (optional)" : "الاسم المعروض (اختياري)"}
                value={displayName}
                onChange={setDisplayName}
              />
            </div>

            {source === "mt5" && accountKind === "challenge" && (
              <div style={{ marginTop: 12, padding: 12, border: "1px solid var(--border)", borderRadius: 8 }}>
                <div style={labelStyle}>
                  {registrationMode === "direct"
                    ? (en ? "REGISTERED COMPETITION POLICY" : "سياسة المسابقة المسجلة")
                    : (en ? "COMPETITION ENROLLMENT" : "تسجيل المسابقة")}
                </div>
                <label style={{ display: "flex", flexDirection: "column", gap: 3, marginTop: 8 }}>
                  <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {en ? "registered competition policy option" : "خيار سياسة مسابقة مسجل"}
                  </span>
                  <select
                    value={selectedChallengePolicyOption?.key ?? ""}
                    disabled={challengePolicies.source !== "live" || challengePolicyOptions.length === 0}
                    onChange={(event) => {
                      const option = challengePolicyOptions.find(
                        (row) => row.key === event.target.value,
                      );
                      setChallengePolicyOptionKey(option?.key ?? "");
                      setChallengeSetupConfirmed(false);
                      setChallengeEnrollmentSource("");
                      if (option) {
                        setHint(option.provider);
                        setChallengeProgram(option.program);
                      }
                    }}
                    style={{
                      padding: "6px 9px",
                      borderRadius: 5,
                      border: "1px solid var(--border)",
                      background: "var(--muted)",
                      color: "var(--foreground)",
                      fontSize: "0.78rem",
                      fontFamily: "var(--font-body)",
                      minWidth: 150,
                    }}
                  >
                    <option value="">
                      {challengePolicies.source === "loading"
                        ? (en ? "Loading registered policies…" : "جارٍ تحميل السياسات المسجلة…")
                        : challengePolicies.source !== "live"
                          ? (en ? "Live policy registry unavailable" : "سجل السياسات الحي غير متاح")
                          : challengePolicyOptions.length === 0
                            ? (en ? "No matching registered policy" : "لا توجد سياسة مسجلة مطابقة")
                            : (en ? "Choose a registered competition" : "اختر مسابقة مسجلة")}
                    </option>
                    {challengePolicyOptions.map((option) => (
                      <option key={option.key} value={option.key}>
                        {option.provider} · {option.program} ·
                        {" "}{option.server || (en ? "all MT5 servers" : "كل خوادم MT5")} ·
                        {" "}{option.policies.map((policy) => policy.policy_version).join(", ")}
                      </option>
                    ))}
                  </select>
                </label>
                {selectedChallengePolicyOption?.policies.map((policy) => {
                  const drawdown = policy.max_drawdown;
                  const windowOffsetText = serverText(policy.window_utc_offset_hours);
                  const drawdownLabel = drawdown?.status === "known"
                    && typeof drawdown.value === "number"
                    ? `${drawdown.value * 100}%`
                    : drawdown?.status === "not_applicable"
                      ? (en ? "not applicable" : "لا ينطبق")
                      : (en ? "unknown" : "غير معروف");
                  return (
                    <div key={policy.policy_version} style={{ marginTop: 8, paddingTop: 8, borderTop: "1px solid var(--border)", fontSize: "0.7rem" }}>
                      <div>
                        {en ? "Version" : "الإصدار"} {policy.policy_version}
                        {" · "}
                        {policy.is_fully_resolved
                          ? (en ? "resolved" : "مكتمل")
                          : (en ? "incomplete · restrictive" : "ناقص · مقيّد")}
                      </div>
                      <div>{en ? "Starting balance" : "رصيد البداية"}: {policy.account_size}</div>
                      <div>{en ? "Maximum drawdown" : "أقصى تراجع"}: {drawdownLabel}</div>
                      <div>
                        {en ? "Window" : "الفترة"}: {policy.effective_from || "—"}
                        {" → "}{policy.effective_until || "—"}
                        {" · "}{windowOffsetText
                          ? `UTC${Number(windowOffsetText) >= 0 ? "+" : ""}${windowOffsetText}`
                          : (en ? "UTC offset unknown" : "إزاحة UTC مجهولة")}
                      </div>
                      <div style={{ overflowWrap: "anywhere", color: "var(--muted-foreground)" }}>
                        {en ? "Size source" : "مصدر الرصيد"}: {policy.account_size_source || (en ? "not recorded" : "غير مسجل")}
                      </div>
                      <div style={{ overflowWrap: "anywhere", color: "var(--muted-foreground)" }}>
                        {en ? "Drawdown source" : "مصدر التراجع"}: {drawdown?.source || (en ? "not recorded" : "غير مسجل")}
                      </div>
                      <div style={{ overflowWrap: "anywhere", color: "var(--muted-foreground)" }}>
                        {en ? "Window source" : "مصدر الفترة"}: {policy.effective_window_source || (en ? "not recorded" : "غير مسجل")}
                        {" · "}{policy.window_utc_offset_source || (en ? "offset source not recorded" : "مصدر الإزاحة غير مسجل")}
                      </div>
                      {(policy.missing_rules?.length ?? 0) > 0 && (
                        <div style={{ color: "#f59e0b" }}>
                          {en ? "Still unresolved; trading remains restrictive:" : "لا تزال غير محسومة؛ يبقى التداول مقيّداً:"}
                          {" "}{policy.missing_rules?.join(", ")}
                        </div>
                      )}
                    </div>
                  );
                })}
                <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
                  {registrationMode === "direct"
                    ? (en
                      ? "Choose only a policy already recorded for this provider/program. Direct registration uses the existing binding and policy; it does not create, change, or prove either."
                      : "اختر سياسة مسجلة مسبقاً لهذا المزوّد والبرنامج فقط. يستخدم التسجيل المباشر الربط والسياسة القائمين؛ ولا ينشئهما أو يغيّرهما أو يثبت التسجيل.")
                    : (en
                      ? "Choose a registered sourced policy, then provide the enrollment source and confirm. This scan step records only the login/server binding; it creates no baseline and does not enable trading."
                      : "اختر سياسة موثقة مسجلة، ثم أدخل مصدر التسجيل وأكّد الالتحاق. تسجّل خطوة الفحص ربط الدخول والخادم فقط؛ ولا تنشئ خط أساس ولا تفعّل التداول.")}
                </div>
                {registrationMode !== "direct" && (
                  <>
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "end" }}>
                      <Field
                        lang={lang}
                        label={en ? "tournament / program" : "البطولة / البرنامج"}
                        value={challengeProgram}
                        onChange={(value) => {
                          setChallengeProgram(value);
                          setChallengePolicyOptionKey("");
                          setChallengeEnrollmentSource("");
                          setChallengeSetupConfirmed(false);
                        }}
                      />
                      <Field
                        lang={lang}
                        label={en ? "account enrollment source" : "مصدر تسجيل الحساب في الفعالية"}
                        value={challengeEnrollmentSource}
                        onChange={(value) => {
                          setChallengeEnrollmentSource(value);
                          setChallengeSetupConfirmed(false);
                        }}
                      />
                    </div>
                    <label style={{ display: "flex", gap: 8, alignItems: "flex-start", marginTop: 10, fontSize: "0.72rem", fontFamily: ff(lang) }}>
                      <input
                        type="checkbox"
                        checked={challengeSetupConfirmed}
                        onChange={(event) => setChallengeSetupConfirmed(event.target.checked)}
                        style={{ marginTop: 2 }}
                      />
                      <span>
                        {en
                          ? `I confirm MT5 login ${login || "—"} on ${server || "this server"} is enrolled in ${challengeProgram || "this competition"}.`
                          : `أؤكد أن حساب MT5 ${login || "—"} على ${server || "هذا الخادم"} مسجل في ${challengeProgram || "هذه المسابقة"}.`}
                      </span>
                    </label>
                  </>
                )}
              </div>
            )}

            {source === "mt5" && accountKind === "challenge" &&
              registrationMode === "direct" && (
                <div style={{ ...hintStyle(en, lang), marginTop: 12 }}>
                  <label style={{ display: "flex", gap: 8, alignItems: "flex-start", fontSize: "0.72rem", fontFamily: ff(lang) }}>
                    <input
                      type="checkbox"
                      checked={challengeSetupConfirmed}
                      onChange={(event) => setChallengeSetupConfirmed(event.target.checked)}
                      style={{ marginTop: 2 }}
                    />
                    <span>
                      {en
                        ? "I understand direct registration requires a previously recorded matching competition binding and policy; it will not create or change them."
                        : "أفهم أن التسجيل المباشر يتطلب ربطاً وسياسة مسجلين مسبقاً للمسابقة؛ ولن ينشئهما أو يغيّرهما."}
                    </span>
                  </label>
                </div>
              )}

            {registrationMode === "direct" ? (
              <div style={{ ...hintStyle(en, lang), color: "#f59e0b" }}>
                {en
                  ? "No probe or credentials are used. The account stays explicitly unverified; no baseline or trading authorization is created. Challenge accounts still require a matching binding and in-force policy."
                  : "لن يُجرى فحص ولن تُستخدم بيانات اعتماد. سيظل الحساب غير متحقق صراحةً؛ ولن يُنشأ خط أساس أو تفويض تداول. ما زالت حسابات التحدي تتطلب ربطاً مطابقاً وسياسة سارية."}
              </div>
            ) : source === "mt5" && mt5ProbeDisabled ? (
              <div style={{ ...hintStyle(en, lang), color: "#f59e0b" }}>
                {en
                  ? "The MT5 read-only probe is disabled. No password is needed; the account remains explicitly unverified."
                  : "فحص MT5 للقراءة فقط معطّل. لا حاجة لكلمة مرور؛ سيظل الحساب غير مُتحقَّق صراحةً."}
              </div>
            ) : null}

            <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
              {registrationMode === "direct" ? (
                <Btn
                  variant="primary"
                  onClick={runDirectRegister}
                  disabled={wizardBusy || !canRegister}
                >
                  {wizardBusy
                    ? en ? "Registering…" : "جارٍ التسجيل…"
                    : en ? "Register without verification" : "تسجيل دون تحقق"}
                </Btn>
              ) : (
                <Btn
                  variant="primary"
                  onClick={runScan}
                  disabled={wizardBusy || !canRegister}
                >
                  {wizardBusy
                    ? source === "mt5" && mt5ProbeDisabled
                      ? en ? "Preparing…" : "جارٍ الإعداد…"
                      : en ? "Verifying…" : "جارٍ التحقق…"
                    : source === "mt5" && mt5ProbeDisabled
                      ? en ? "Prepare unverified report" : "إعداد تقرير غير متحقق"
                      : forTradersProductType || tournamentTemplateId
                        ? en ? "Verify & add automatically" : "تحقّق وأضف تلقائياً"
                        : en ? "Scan this account" : "فحص هذا الحساب"}
                </Btn>
              )}
              <Btn variant="ghost" onClick={() => setStep(1)} disabled={wizardBusy}>
                {en ? "Back" : "رجوع"}
              </Btn>
            </div>
            <div style={hintStyle(en, lang)}>
              {registrationMode === "direct"
                ? en
                  ? "The direct request sends only venue identity, declared account kind, and display details. It sends no password or API secret."
                  : "يرسل التسجيل المباشر هوية المنصة ونوع الحساب المعلن وبيانات العرض فقط؛ ولا يرسل كلمة مرور أو مفتاح API."
                : source === "mt5" && mt5ProbeDisabled
                ? en
                  ? "No MT5 password is requested or sent. You must acknowledge the unverified report before approval."
                  : "لن تُطلب كلمة مرور MT5 أو تُرسل. يجب الإقرار بالتقرير غير المتحقق قبل الاعتماد."
                : en
                  ? "Credentials are used for this read-only probe only. They are not written to the scan report, and they are not stored until you approve the account and choose to enroll them."
                  : "تُستخدم بيانات الاعتماد لهذا الفحص للقراءة فقط. لا تُكتب في تقرير الفحص، ولا تُحفظ حتى تعتمد الحساب وتختار تسجيلها."}
            </div>
          </div>
        )}

        {step === 3 && scan && (
          <div style={{ marginTop: 12 }}>
            <ScanReport
              scan={scan}
              lang={lang}
              forTradersTypes={forTradersCatalog.data?.account_types ?? []}
            />

            {scan.report.approval.requires_acknowledgement && (
              <label style={{ display: "flex", gap: 8, alignItems: "flex-start", marginTop: 12, fontSize: "0.75rem", fontFamily: ff(lang), color: "#f59e0b" }}>
                <input
                  type="checkbox"
                  checked={acknowledge}
                  onChange={(e) => setAcknowledge(e.target.checked)}
                  style={{ marginTop: 2 }}
                />
                <span>
                  {en
                    ? "I understand this account was not fully verified and I approve it anyway. Approval still does not arm live trading."
                    : "أفهم أن هذا الحساب لم يُتحقَّق منه بالكامل وأعتمده رغم ذلك. الاعتماد لا يشغّل التداول الحي."}
                </span>
              </label>
            )}

            <div style={{ display: "flex", gap: 8, marginTop: 14, flexWrap: "wrap" }}>
              <Btn
                variant="primary"
                onClick={runApprove}
                disabled={
                  wizardBusy ||
                  !canRegister ||
                  !scan.report.approval.allowed ||
                  (scan.report.approval.requires_acknowledgement && !acknowledge)
                }
              >
                {wizardBusy
                  ? en ? "Approving…" : "جارٍ الاعتماد…"
                  : en ? "Approve account" : "اعتماد الحساب"}
              </Btn>
              <Btn
                variant="ghost"
                onClick={() => {
                  setScan(null);
                  setStep(2);
                }}
                disabled={wizardBusy}
              >
                {en ? "Scan again" : "إعادة الفحص"}
              </Btn>
            </div>
          </div>
        )}

        {step === 4 && directRegistration && (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              <StateChip
                label={en ? "REGISTERED · UNVERIFIED" : "مُسجّل · غير متحقق"}
                color="#f59e0b"
              />
              <StateChip
                label={en ? "TRADING NOT ARMED" : "التداول غير مُفعّل"}
                color="#38bdf8"
              />
            </div>
            <div style={{ fontFamily: fd(lang), fontSize: "0.9rem", marginBottom: 4 }}>
              {directRegistration.account.display_name ||
                `${VENUE_LABEL[venueKey(directRegistration.account.venue)] ?? directRegistration.account.venue} ${directRegistration.account.venue_login}`}
            </div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
              {directRegistration.account.venue}
              {directRegistration.account.venue_server
                ? ` · ${directRegistration.account.venue_server}`
                : ""}
              {directRegistration.account.program
                ? ` · ${directRegistration.account.program}`
                : ""}
            </div>
            {directRegistration.account.provider_product_type && (
              <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                {en ? "ForTraders type · unverified: " : "نوع ForTraders · غير متحقق: "}
                {forTradersCatalog.data?.account_types.find(
                  (item) => item.id === directRegistration.account.provider_product_type,
                )?.[en ? "label_en" : "label_ar"]
                  ?? directRegistration.account.provider_product_type}
              </div>
            )}
            {directRegistration.account.tournament_template_id && (
              <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                {en ? "Tournament model · not event enrollment: " : "نموذج المسابقة · ليس تسجيلاً في فعالية: "}
                {tournamentTemplates.find(
                  (template) => template.id === directRegistration.account.tournament_template_id,
                )?.[en ? "label_en" : "label_ar"]
                  ?? directRegistration.account.tournament_template_id}
              </div>
            )}
            <div style={hintStyle(en, lang)}>
              {en
                ? "The account identity was registered as an assertion. No probe, credentials, or baseline were used or created; this did not authorize or start trading. Add credentials separately if permitted, then complete the Risk Governor gates."
                : "سُجلت هوية الحساب كإقرار. لم يُجرَ فحص ولم تُستخدم بيانات اعتماد ولم يُنشأ خط أساس؛ ولم يمنح ذلك تفويضاً أو يشغّل التداول. أضف بيانات الاعتماد بشكل منفصل إن كان مسموحاً، ثم استوفِ بوابات حاكم المخاطر."}
            </div>
            <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
              <Btn variant="ghost" onClick={resetWizard}>
                {en ? "Done" : "إنهاء"}
              </Btn>
            </div>
          </div>
        )}

        {step === 4 && approved && (
          <div style={{ marginTop: 12 }}>
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
              <StateChip label={en ? "APPROVED" : "مُعتمد"} color="#22c55e" />
              <StateChip
                label={[
                  (en ? KIND_LABEL[approved.account_kind as AccountKind]?.en : KIND_LABEL[approved.account_kind as AccountKind]?.ar) ??
                    approved.account_kind.toUpperCase(),
                  (en ? VERIFICATION_LABEL[approved.verification]?.en : VERIFICATION_LABEL[approved.verification]?.ar) ??
                    approved.verification.toUpperCase(),
                ].join(" · ")}
                color={KIND_COLOR[approved.account_kind] ?? "#f59e0b"}
              />
              <StateChip label={en ? "TRADING NOT ARMED" : "التداول غير مُفعّل"} color="#38bdf8" />
            </div>
            <div style={{ fontFamily: fd(lang), fontSize: "0.9rem", marginBottom: 4 }}>
              {approved.account.display_name ||
                `${VENUE_LABEL[venueKey(approved.account.venue)] ?? approved.account.venue} ${approved.account.venue_login}`}
            </div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
              {approved.account.venue}
              {approved.account.venue_server ? ` · ${approved.account.venue_server}` : ""}
              {approved.account.program ? ` · ${approved.account.program}` : ""}
            </div>
            {approved.account.provider_product_type && (
              <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                {en ? "ForTraders type · unverified: " : "نوع ForTraders · غير متحقق: "}
                {forTradersCatalog.data?.account_types.find(
                  (item) => item.id === approved.account.provider_product_type,
                )?.[en ? "label_en" : "label_ar"]
                  ?? approved.account.provider_product_type}
                {selectedForTradersProduct && (
                  <>
                    {" · "}
                    {en
                      ? PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].en
                      : PROGRAM_TYPE_LABEL[selectedForTradersProduct.program_type].ar}
                  </>
                )}
                {approved.account.tournament_template_id && (
                  <div style={{ fontSize: "0.68rem", marginBottom: 8 }}>
                    {en ? "Tournament model · not event enrollment: " : "نموذج المسابقة · ليس تسجيلاً في فعالية: "}
                    {tournamentTemplates.find(
                      (template) => template.id === approved.account.tournament_template_id,
                    )?.[en ? "label_en" : "label_ar"]
                      ?? approved.account.tournament_template_id}
                  </div>
                )}
              </div>
            )}
            <div style={hintStyle(en, lang)}>
              {en
                ? "The account is added. Live trading stays off until its provider/program binding, sourced policy, baseline, and all Risk Governor gates are satisfied. Store the MT5 credentials below to finish registration; the Host starts the account worker once the account is enrolled. This does not start the decision desk or place trades."
                : "أُضيف الحساب. يبقى التداول الحي متوقفاً حتى استيفاء ربط المزوّد/البرنامج والسياسة الموثقة وخط الأساس وكل بوابات حاكم المخاطر. احفظ بيانات MT5 أدناه لإنهاء التسجيل؛ ويبدأ الـ Host عامل الحساب متى سُجّل الحساب. ولا يشغّل ذلك مكتب القرارات أو يرسل أوامر."}
            </div>
            {source === "mt5" && mt5ProbeDisabled && (
              <div style={{ ...hintStyle(en, lang), color: "#f59e0b", marginTop: 8 }}>
                {en
                  ? "Credential saving is blocked because the deployment's MT5 verifier is disabled. Credentials are not sent; ask the operator to enable the read-only verifier."
                  : "حفظ بيانات الاعتماد متوقف لأن فاحص MT5 معطّل في هذا النشر. لن تُرسل البيانات؛ اطلب من المشغّل تفعيل الفاحص للقراءة فقط."}
              </div>
            )}
            <div style={{ display: "flex", gap: 8, marginTop: 12, flexWrap: "wrap" }}>
              <Btn
                variant="primary"
                onClick={() => finishWizard(true)}
                disabled={wizardBusy || (source === "mt5" && mt5ProbeDisabled)}
              >
                {wizardBusy
                  ? en ? "Storing…" : "جارٍ الحفظ…"
                  : en ? "Store credentials & finish" : "حفظ البيانات والانتهاء"}
              </Btn>
              <Btn variant="ghost" onClick={() => finishWizard(false)} disabled={wizardBusy}>
                {en ? "Finish without storing" : "الانتهاء دون حفظ"}
              </Btn>
            </div>
          </div>
        )}

        {wizardError && (
          <div style={{ marginTop: 10, fontSize: "0.74rem", color: "#f87171", fontFamily: ff(lang) }}>
            {wizardError}
          </div>
        )}
        {wizardNotice && (
          <div style={{ marginTop: 10, fontSize: "0.74rem", color: "#38bdf8", fontFamily: ff(lang) }}>
            {wizardNotice}
          </div>
        )}
      </Card>
      )}

      {/* Registry — the selected account's page (detail view only) */}
      {accountsView === "account" && (<>
      <div style={{ marginTop: "0.5rem" }}>
        <SectionLabel lang={lang}>{en ? "ACCOUNTS REGISTRY" : "سجل الحسابات"}</SectionLabel>
        <div className="registry-gold-rule" />
        <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", marginBottom: "1rem", fontFamily: ff(lang) }}>
          {en
            ? "Grouped by program and cycle, then owner. The login is the account's identity; the trading badge is derived from live authorization, never from the record status."
            : "مجمّعة حسب البرنامج والدورة ثم المالك. الرقم هو هوية الحساب؛ وشارة التداول مشتقة من الموافقة الحية لا من حالة السجل."}
        </div>
      </div>

      {/* List */}
      {sourceLabel !== "live" && (
        <Card>
          {sourceLabel === "loading" ? (
            <LoadingState lang={lang} label={en ? "Loading accounts…" : "جارٍ تحميل الحسابات…"} />
          ) : (
            <UnreachableState
              lang={lang}
              hint={
                en
                  ? "Your accounts and their credential status are read live. The API could not be reached, so none are shown — nothing is fabricated."
                  : "تُقرأ حساباتك وحالة بياناتها مباشرةً. تعذّر الوصول إلى الواجهة، لذا لا يُعرض أي منها — لا يُختلق شيء."
              }
            />
          )}
        </Card>
      )}

      {sourceLabel === "live" && rows.length === 0 && (
        <EmptyState
          lang={lang}
          title={en ? "No accounts yet" : "لا حسابات بعد"}
          hint={
            en ? "Use Link a new account to add your first account." : "استخدم ربط حساب جديد لإضافة أول حساب."
          }
        />
      )}

      {sourceLabel === "live" &&
        programGroups
          .map((group) => ({
            ...group,
            accounts: group.accounts.filter(
              (row) => row.account_id === selectedAccountId,
            ),
          }))
          .filter((group) => group.accounts.length > 0)
          .map((group) => (
          <div key={group.key} style={{ marginBottom: "1.5rem" }}>
            <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap" }}>
              <h2 style={{ fontFamily: fd(lang), fontSize: "1.05rem", fontWeight: 600, margin: 0 }}>
                {group.title}
              </h2>
              <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
                {group.subtitle}
              </span>
              <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "var(--muted-foreground)" }}>
                {group.accounts.length}{" "}
                {group.accounts.length === 1
                  ? en ? "account" : "حساب"
                  : en ? "accounts" : "حسابات"}
              </span>
            </div>
            <div className="registry-gold-rule" />
            {group.accounts.length === 0 && group.emptyNote && (
              <div className="glass-panel registry-glass-card" style={{ borderStyle: "dashed", opacity: 0.7 }}>
                <div style={{ fontFamily: fd(lang), fontWeight: 600, fontSize: "0.9rem" }}>
                  {group.emptyNote}
                </div>
              </div>
            )}
            {group.accounts.map((row) => {
          const creds = row.credentials;
          const complete = creds?.complete ?? false;
          const fields = VENUE_FIELDS[venueKey(row.venue) as Venue] ?? [];
          const open = openId === row.account_id;
          const programWindow = programWindowFor(row);
          const binding = bindingFor(row);
          return (
            <Card key={row.account_id} className="glass-panel" style={{ marginBottom: "0.85rem" }}>
              <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                <div>
                  <div style={{ fontFamily: fd(lang), fontWeight: 600, fontSize: "0.95rem" }}>
                    {row.display_name ||
                      ((binding?.program ?? row.program)
                        ? `${binding?.program ?? row.program} ${row.venue_login}`
                        : `${VENUE_LABEL[venueKey(row.venue)] ?? row.venue} ${row.venue_login}`)}
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.7rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                    {VENUE_LABEL[venueKey(row.venue)] ?? row.venue}
                    {row.venue_login ? ` · ${row.venue_login}` : ""}
                    {row.venue_server ? ` · ${row.venue_server}` : ""}
                    {row.venue_currency ? ` · ${row.venue_currency}` : ""}
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.64rem", color: "var(--muted-foreground)", marginTop: 2 }}>
                    {en ? "Owner: " : "المالك: "}{ownerLabelFor(row)}
                    {row.provider ? ` · ${row.provider}` : ""}
                  </div>
                  {venueKey(row.venue) === "mt5" && (binding || row.program) ? (
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginTop: 6 }}>
                      <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                        {en ? "Competition:" : "المسابقة:"}
                      </span>
                      <strong style={{ fontSize: "0.72rem", fontFamily: fd(lang) }}>
                        {binding?.program ?? row.program}
                      </strong>
                      {programWindow && programWindow.state !== "loading" && programWindow.state !== "unavailable" && programWindow.state !== "unmatched" && (
                        <StateChip
                          label={
                            programWindow.state === "current"
                              ? en ? "LIVE" : "حية"
                              : programWindow.state === "upcoming"
                                ? en ? "UPCOMING" : "قادمة"
                                : programWindow.state === "expired"
                                  ? en ? "ENDED" : "منتهية"
                                  : en ? "UNDATED" : "بلا تواريخ"
                          }
                          color={
                            programWindow.state === "current"
                              ? "#22c55e"
                              : programWindow.state === "upcoming"
                                ? "#38bdf8"
                                : "#f59e0b"
                          }
                        />
                      )}
                      <StateChip
                        label={binding ? (en ? "BOUND" : "مرتبط") : (en ? "UNBOUND" : "غير مرتبط")}
                        color={binding ? "#22c55e" : "#f59e0b"}
                      />
                      <StateChip
                        label={`${en ? "RECORD" : "السجل"} · ${(row.status || "—").toUpperCase()}`}
                        color="#94a3b8"
                      />
                    </div>
                  ) : venueKey(row.venue) !== "mt5" ? (
                    <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", marginTop: 6, fontFamily: ff(lang) }}>
                      {en ? "CEX — no competition" : "منصة عملات — بلا مسابقة"}
                    </div>
                  ) : null}
                  <div style={{ display: "grid", gap: 2, marginTop: 6, fontSize: "0.68rem", fontFamily: ff(lang) }}>
                    <div>
                      <span style={{ color: "var(--muted-foreground)" }}>{en ? "Balance: " : "الرصيد: "}</span>
                      {balanceLabelFor(row)}
                    </div>
                    <div>
                      <span style={{ color: "var(--muted-foreground)" }}>{en ? "Symbols: " : "الرموز: "}</span>
                      {symbolsLabelFor(row)}
                    </div>
                    <div>
                      <span style={{ color: "var(--muted-foreground)" }}>{en ? "Strategies: " : "الاستراتيجيات: "}</span>
                      {strategiesLabelFor(row)}
                    </div>
                    <div>
                      <span style={{ color: "var(--muted-foreground)" }}>{en ? "Verification: " : "التحقق: "}</span>
                      {verificationLabelFor(row)}
                    </div>
                  </div>
                  {row.provider_product_type && (
                    <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                      {en ? "ForTraders type · unverified: " : "نوع ForTraders · غير متحقق: "}
                      {forTradersCatalog.data?.account_types.find(
                        (item) => item.id === row.provider_product_type,
                      )?.[en ? "label_en" : "label_ar"]
                        ?? row.provider_product_type}
                    </div>
                  )}
                  {row.tournament_template_id && (
                    <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", marginTop: 3 }}>
                      {en ? "Tournament model · not event enrollment: " : "نموذج المسابقة · ليس تسجيلاً في فعالية: "}
                      {tournamentTemplates.find(
                        (template) => template.id === row.tournament_template_id,
                      )?.[en ? "label_en" : "label_ar"]
                        ?? row.tournament_template_id}
                    </div>
                  )}
                </div>
                <div style={{ display: "flex", gap: 6, alignItems: "flex-start", flexWrap: "wrap" }}>
                  {venueKey(row.venue) === "mt5" && row.liveTrading ? (
                    row.liveTrading.state === "fresh" ? (
                      <StateChip
                        label={
                          row.liveTrading.snapshot?.authorized
                            ? en ? "LIVE-AUTHORIZED" : "مخوّل حياً"
                            : en ? "MONITORING ONLY" : "مراقبة فقط"
                        }
                        color={row.liveTrading.snapshot?.authorized ? "#22c55e" : "#f59e0b"}
                      />
                    ) : (
                      <StateChip
                        label={en ? "UNKNOWN" : "غير معروف"}
                        color="#94a3b8"
                      />
                    )
                  ) : (
                    <StateChip
                      label={
                        row.liveAuthorization?.authorized
                          ? en ? "LIVE-AUTHORIZED" : "مخوّل حياً"
                          : en ? "MONITORING ONLY" : "مراقبة فقط"
                      }
                      color={row.liveAuthorization?.authorized ? "#22c55e" : "#f59e0b"}
                    />
                  )}
                  {venueKey(row.venue) !== "mt5" &&
                    /live/i.test(row.venue_login ?? "") &&
                    !row.liveAuthorization?.authorized && (
                      <StateChip
                        label={en ? "NO LIVE CONSENT" : "بلا موافقة حية"}
                        color="#ef4444"
                      />
                    )}
                  {(row.verification?.status === "stored_unverified" ||
                    row.binding_source?.includes("unverified")) && (
                    <StateChip
                      label={en ? "UNVERIFIED" : "غير متحقق منه"}
                      color="#f59e0b"
                    />
                  )}
                  {row.link_sync?.status === "pending" && (
                    <StateChip
                      label={
                        en
                          ? "DEVICE VERIFICATION PENDING"
                          : "بانتظار تحقق الجهاز"
                      }
                      color="#38bdf8"
                    />
                  )}
                  {row.link_sync?.status === "refused" && (
                    <StateChip
                      label={
                        en
                          ? "DEVICE VERIFICATION REFUSED"
                          : "رفض الجهاز التحقق"
                      }
                      color="#ef4444"
                    />
                  )}
                  {venueKey(row.venue) === "mt5" &&
                    row.verification?.status === "stored_unverified" && (
                      <Btn
                        variant="ghost"
                        onClick={() => void reverifyAccount(row)}
                      >
                        {en ? "Re-verify identity" : "إعادة التحقق"}
                      </Btn>
                    )}
                  <StateChip
                    label={
                      complete
                        ? en ? "CREDENTIALS OK" : "البيانات كاملة"
                        : en ? "CREDENTIALS MISSING" : "بيانات ناقصة"
                    }
                    color={complete ? "#22c55e" : "#f59e0b"}
                  />
                  {complete && creds?.verified === false && (
                    <StateChip
                      label={en ? "UNVERIFIED" : "غير متحقق"}
                      color="#f59e0b"
                    />
                  )}
                  {row.visibility === "operator_read_only" && (
                    <StateChip
                      label={en ? "OPERATOR — READ ONLY" : "مشغّل — قراءة فقط"}
                      color="#c9a227"
                    />
                  )}
                  {accountsView !== "account" &&
                    row.visibility !== "operator_read_only" && (<>
                  <Btn onClick={() => openEditor(row)}>
                    {open ? (en ? "Close" : "إغلاق") : en ? "Manage" : "إدارة"}
                  </Btn>
                  <Btn
                    variant="ghost"
                    onClick={() =>
                      setLearningOpenId((current) =>
                        current === row.account_id ? null : row.account_id,
                      )
                    }
                  >
                    {learningOpenId === row.account_id
                      ? en ? "Hide learning" : "إخفاء التعلم"
                      : en ? "Learning history" : "سجل التعلم"}
                  </Btn>
                  {venueKey(row.venue) === "mt5" && (
                    <Btn
                      variant="ghost"
                      onClick={() =>
                        setDeskOpenId((current) =>
                          current === row.account_id ? null : row.account_id,
                        )
                      }
                    >
                      {deskOpenId === row.account_id
                        ? en ? "Hide strategy & desk" : "إخفاء الاستراتيجية والمكتب"
                        : en ? "Strategy & desk" : "الاستراتيجية والمكتب"}
                    </Btn>
                  )}
                  </>)}
                </div>
              </div>

              {programWindow && (
                <div
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: "0.66rem",
                    color:
                      programWindow.state === "expired"
                        ? "#f59e0b"
                        : programWindow.state === "current"
                          ? "#22c55e"
                          : "var(--muted-foreground)",
                    marginTop: 8,
                  }}
                >
                  {en ? "GOVERNANCE PROGRAM PERIOD" : "مدة برنامج الحوكمة"} ·{" "}
                  {programWindow.state === "unavailable"
                    ? en
                      ? "unavailable"
                      : "غير متاحة"
                    : programWindow.state === "loading"
                      ? en
                        ? "loading"
                        : "جارٍ التحميل"
                    : programWindow.state === "unmatched"
                      ? en
                        ? "no matching period for the account registration date"
                        : "لا توجد مدة مطابقة لتاريخ تسجيل الحساب"
                      : programWindow.state === "expired"
                        ? en
                          ? `expired · ended ${programWindow.ends}`
                          : `منتهية · انتهت ${programWindow.ends}`
                        : programWindow.state === "upcoming"
                          ? en
                            ? `starts ${programWindow.starts}${programWindow.ends ? ` · ends ${programWindow.ends}` : ""}`
                            : `تبدأ ${programWindow.starts}${programWindow.ends ? ` · تنتهي ${programWindow.ends}` : ""}`
                          : programWindow.state === "undated"
                            ? en
                              ? "no dates recorded"
                              : "لا توجد تواريخ مسجلة"
                            : en
                              ? `${programWindow.starts || "open"} → ${programWindow.ends || "open"}`
                              : `${programWindow.starts || "مفتوح"} ← ${programWindow.ends || "مفتوح"}`}
                  {en
                    ? " · program timing only; this does not grant service or trading permission"
                    : " · مدة البرنامج فقط؛ ولا تمنح صلاحية خدمة أو تداول"}
                </div>
              )}

              {learningOpenId === row.account_id && (
                <AccountLearningPanel
                  accountId={row.account_id}
                  lang={lang}
                  version={version}
                />
              )}

              {deskOpenId === row.account_id && venueKey(row.venue) === "mt5" && (
                <AccountDecisionDeskPanel
                  accountId={row.account_id}
                  lang={lang}
                  version={version}
                />
              )}

              {!complete && creds && creds.missing.length > 0 && (
                <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#f59e0b", fontFamily: ff(lang) }}>
                  {en ? `Missing: ${creds.missing.join(", ")}` : `الناقص: ${creds.missing.join(", ")}`}
                </div>
              )}
              {rowErrors[row.account_id] && (
                <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#f87171", fontFamily: ff(lang) }}>{rowErrors[row.account_id]}</div>
              )}
              {rowNotes[row.account_id] && (
                <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#22c55e", fontFamily: ff(lang) }}>{rowNotes[row.account_id]}</div>
              )}

              {open && (
                <div style={{ marginTop: 12, borderTop: "1px solid var(--border)", paddingTop: 12 }}>
                  <SectionLabel lang={lang}>
                    {en ? "CREDENTIALS — STORED IN THE VAULT, NEVER SHOWN BACK" : "بيانات الاعتماد — تُحفظ في الخزنة ولا تُعرض أبداً"}
                  </SectionLabel>
                  <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", marginBottom: 10, fontFamily: ff(lang) }}>
                    {en
                      ? "Enter the full set; a partial submission is refused whole. Values you leave blank keep their current secret."
                      : "أدخل المجموعة كاملةً؛ يُرفض الإدخال الجزئي بالكامل. الحقول الفارغة تُبقي السر الحالي."}
                  </div>
                  {venueKey(row.venue) === "mt5" && mt5ProbeDisabled && (
                    <div style={{ ...hintStyle(en, lang), color: "#f59e0b", marginBottom: 10 }}>
                      {en
                        ? "The deployment's read-only MT5 verifier is disabled. Save is blocked here; ask the operator to enable it before entering credentials."
                        : "فاحص MT5 للقراءة فقط معطّل في هذا النشر. تم إيقاف الحفظ هنا؛ اطلب من المشغّل تفعيله قبل إدخال بيانات الاعتماد."}
                    </div>
                  )}
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    {fields.map((f) => (
                      <Field
                        key={f.key}
                        lang={lang}
                        label={f.key}
                        secret={f.secret}
                        placeholder={creds?.fields?.[f.key] ? (en ? "set" : "مضبوط") : ""}
                        value={draft[f.key] ?? ""}
                        onChange={(val) => setDraft((s) => ({ ...s, [f.key]: val }))}
                      />
                    ))}
                    <Btn
                      variant="primary"
                      onClick={() => saveCredentials(row)}
                      disabled={busy || (venueKey(row.venue) === "mt5" && mt5ProbeDisabled)}
                    >
                      {en ? "Save credentials" : "حفظ البيانات"}
                    </Btn>
                    <Btn variant="danger" onClick={() => removeAccount(row)} disabled={busy}>
                      {en ? "Delete account" : "حذف الحساب"}
                    </Btn>
                  </div>
                </div>
              )}
            </Card>
          );
        })}
          </div>
        ))}

      </>)}

      {/* Competitions timeline/management — operator mode only */}
      {operatorMode && accountsView === "list" && (<>
      <div style={{ marginTop: "0.5rem" }}>
        <SectionLabel lang={lang}>{en ? "COMPETITIONS TIMELINE" : "الخط الزمني للمسابقات"}</SectionLabel>
        <div className="registry-gold-rule" />
        {challengePolicies.source === "live" && challengePolicyOptions.length > 0 ? (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: 12, marginBottom: "1rem" }}>
            {challengePolicyOptions.map((option) => {
              const latest = option.policies[0];
              // Window, status and unresolved rules come from the
              // closed-window selection; the starting balance stays on the
              // newest version (the program's size, identical across
              // versions in practice).
              const windowPolicy =
                selectWindowPolicy(option.policies) ?? latest;
              const status = timelineStatusForPolicies(
                option.policies,
                todayDate,
              );
              const boundCount =
                challengePrograms.source === "live"
                  ? (challengePrograms.data?.bindings.filter(
                      (b) => b.provider === option.provider && b.program === option.program,
                    ).length ?? 0)
                  : 0;
              return (
                <div key={option.key} className="glass-panel registry-glass-card">
                  <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap", alignItems: "flex-start" }}>
                    <div style={{ fontFamily: fd(lang), fontWeight: 600, fontSize: "0.95rem" }}>
                      {option.program}
                    </div>
                    <StateChip
                      label={
                        status === "live"
                          ? en ? "LIVE" : "حية"
                          : status === "restricting"
                            ? en ? "RESTRICTING" : "مقيّدة"
                            : status === "ended"
                              ? en ? "ENDED" : "منتهية"
                              : en ? "UPCOMING" : "قادمة"
                      }
                      color={
                        status === "live"
                          ? "#22c55e"
                          : status === "restricting"
                            ? "#f59e0b"
                            : status === "ended"
                              ? "#f59e0b"
                              : "#38bdf8"
                      }
                    />
                  </div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", marginTop: 4 }}>
                    {option.provider} · {option.server || (en ? "all MT5 servers" : "كل خوادم MT5")}
                  </div>
                  <div style={{ fontSize: "0.72rem", marginTop: 8, fontFamily: ff(lang) }}>
                    {en ? "Window" : "الفترة"}: {windowPolicy?.effective_from?.slice(0, 10) || "—"}
                    {" → "}{windowPolicy?.effective_until?.slice(0, 10) || "—"}
                  </div>
                  <div style={{ fontSize: "0.72rem", marginTop: 4, fontFamily: ff(lang) }}>
                    {en ? "Starting balance" : "رصيد البداية"}: {latest?.account_size ?? "—"}
                  </div>
                  {(windowPolicy?.missing_rules?.length ?? 0) > 0 && (
                    <div style={{ fontSize: "0.7rem", color: "#f59e0b", marginTop: 6, fontFamily: ff(lang) }}>
                      {en ? "Unresolved" : "غير محسوم"}: {windowPolicy?.missing_rules?.join(", ")}
                    </div>
                  )}
                  <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", marginTop: 6, fontFamily: ff(lang) }}>
                    {en ? `Bound accounts: ${boundCount}` : `الحسابات المرتبطة: ${boundCount}`}
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", marginBottom: "1rem", fontFamily: ff(lang) }}>
            {challengePolicies.source === "loading"
              ? en ? "Loading competition policies…" : "جارٍ تحميل سياسات المسابقات…"
              : en ? "Competition policies are unavailable — the timeline shows only registered policies." : "سياسات المسابقات غير متاحة — يعرض الخط الزمني السياسات المسجلة فقط."}
          </div>
        )}
      </div>
      <div style={{ marginTop: "1.5rem" }}>
        <SectionLabel lang={lang}>{en ? "Competition Management" : "إدارة المسابقات"}</SectionLabel>
        <ChallengeManager
          lang={lang}
          accounts={rows}
          accountsSource={accounts.source}
          accountsError={accounts.error}
          onChanged={() => setVersion((current) => current + 1)}
        />
      </div>
      </>)}

    </div>
  );
}

function AccountDecisionDeskPanel({
  accountId,
  lang,
  version,
}: {
  accountId: string;
  lang: Language;
  version: number;
}) {
  const en = lang === "en";
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [selectedStrategy, setSelectedStrategy] = useState("");
  const [symbolsInput, setSymbolsInput] = useState("");
  const [timeframe, setTimeframe] = useState("M15");
  const [intervalInput, setIntervalInput] = useState("30");
  const [deskPaper, setDeskPaper] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const desk = useData(
    () => api.getAccountDecisionDesk(accountId),
    version + refreshVersion,
  );
  const strategyState = useData(() => api.getStrategies(), version);

  const bindings = desk.data?.bindings.bindings ?? [];
  const bindableStrategies =
    strategyState.source === "live"
      ? (strategyState.data ?? []).filter((strategy) =>
          ["validated", "paper", "production"].includes(strategy.stage),
        )
      : [];
  const selected = bindableStrategies.find(
    (strategy) => strategy.id === selectedStrategy,
  );
  const selectedAlreadyEnabled = Boolean(
    selected &&
      bindings.some(
        (binding) =>
          binding.strategy_id === selected.id &&
          binding.status === "enabled" &&
          (!selected.variantHash ||
            binding.variant_hash === selected.variantHash),
      ),
  );
  const worker = desk.data?.worker;
  const workerReady = worker?.connected === true;
  const hasEnabledBinding =
    strategyState.source === "live" &&
    bindings.some((binding) => {
      if (
        binding.status !== "enabled" ||
        !binding.in_registry ||
        !["validated", "paper", "production"].includes(
          binding.registry_stage ?? "",
        )
      ) {
        return false;
      }
      const current = strategyState.data?.find(
        (strategy) => strategy.id === binding.strategy_id,
      );
      return Boolean(
        current &&
          ["validated", "paper", "production"].includes(current.stage) &&
          (!current.variantHash ||
            current.variantHash === binding.variant_hash),
      );
    });
  const interval = Number(intervalInput);
  const symbols = symbolsInput
    .split(",")
    .map((symbol) => symbol.trim())
    .filter(Boolean);

  async function mutate<T>(
    key: string,
    request: () => Promise<{
      ok: boolean;
      data: T;
      source: "live" | "mock";
      error?: string;
    }>,
    success: string,
  ): Promise<T | null> {
    setBusy(key);
    setActionError(null);
    setActionNote(null);
    try {
      const result = await request();
      if (!result.ok || result.source !== "live") {
        setActionError(
          result.error ??
            (en ? "The API did not confirm the action." : "لم تؤكد الواجهة تنفيذ الإجراء."),
        );
        return null;
      }
      setActionNote(success);
      setRefreshVersion((current) => current + 1);
      return result.data;
    } catch (error) {
      setActionError(String(error));
      return null;
    } finally {
      setBusy(null);
    }
  }

  async function bindSelectedStrategy() {
    if (!selected || selectedAlreadyEnabled) return;
    await mutate(
      "bind",
      () => api.bindAccountStrategy(accountId, selected.id),
      en ? "Current registry version bound to this account." : "رُبط إصدار السجل الحالي بهذا الحساب.",
    );
  }

  async function removeBinding(binding: (typeof bindings)[number]) {
    const confirmed = window.confirm(
      en
        ? `Remove ${binding.strategy_id} from this account? This changes the account's strategy selection.`
        : `إزالة ${binding.strategy_id} من هذا الحساب؟ سيغيّر ذلك اختيار استراتيجيات الحساب.`,
    );
    if (!confirmed) return;
    await mutate(
      `unbind:${binding.strategy_id}`,
      () =>
        api.unbindAccountStrategy(
          accountId,
          binding.strategy_id,
          binding.variant_hash,
        ),
      en ? "Account strategy binding removed." : "أُزيل ربط الاستراتيجية بالحساب.",
    );
  }

  async function startDesk() {
    if (
      !desk.data ||
      desk.data.running ||
      !workerReady ||
      !hasEnabledBinding ||
      symbols.length === 0 ||
      !timeframe.trim() ||
      !Number.isFinite(interval) ||
      interval <= 0
    ) {
      setActionError(
        en
          ? "A live worker, an enabled binding, symbols, a timeframe, and a positive interval are required."
          : "يلزم عامل حي وربط مفعّل ورموز وإطار زمني وفترة موجبة.",
      );
      return;
    }
    const confirmed = window.confirm(
      deskPaper
        ? en
          ? "Start this account desk in paper-only mode? It will not construct a live venue order or flip MT5_LIVE_TRADING."
          : "تشغيل مكتب الحساب في وضع الورق فقط؟ لن ينشئ أمر سوق حياً ولا يغيّر MT5_LIVE_TRADING."
        : en
          ? "Starting live mode is operational. If the live rail is armed and every server gate passes, it may reach governed live execution. The Risk Governor remains authoritative. Continue?"
          : "تشغيل الوضع الحي إجراء تشغيلي. إذا كان مسار التداول الحي مفعّلاً واجتازت بوابات الخادم، فقد يصل إلى تنفيذ حي محكوم. يظل حاكم المخاطر صاحب القرار. هل تريد المتابعة؟",
    );
    if (!confirmed) return;
    const result = await mutate(
      "start",
      () =>
        api.startAccountDecisionDesk(accountId, {
          symbols,
          timeframe: timeframe.trim(),
          interval,
          paper: deskPaper,
        }),
      en ? "Account decision desk started." : "بدأ مكتب قرارات الحساب.",
    );
    if (result && !result.running) {
      setActionError(
        en
          ? "The API responded, but the desk is not running."
          : "استجابت الواجهة، لكن مكتب الحساب ليس قيد التشغيل.",
      );
      setActionNote(null);
    }
  }

  async function stopDesk() {
    if (!desk.data?.running) return;
    const confirmed = window.confirm(
      en
        ? "Stop this account's decision loop? Open positions are not closed by this action."
        : "إيقاف حلقة قرارات هذا الحساب؟ لن يُغلق هذا الإجراء المراكز المفتوحة.",
    );
    if (!confirmed) return;
    const result = await mutate(
      "stop",
      () => api.stopAccountDecisionDesk(accountId),
      en ? "Account decision desk stopped; open positions were not closed." : "أُوقف مكتب الحساب؛ ولم تُغلق المراكز المفتوحة.",
    );
    if (result?.running) {
      setActionError(
        en
          ? "The API responded, but the desk still reports running."
          : "استجابت الواجهة، لكن المكتب ما زال يبلّغ عن التشغيل.",
      );
      setActionNote(null);
    }
  }

  const statusLabel = (status: AccountDecisionDeskView["status"]) => {
    if (status === "running") return en ? "RUNNING" : "يعمل";
    if (status === "stopped") return en ? "STOPPED" : "متوقف";
    return en ? "NOT STARTED" : "لم يبدأ";
  };
  const workerLabel =
    worker?.connected === true
      ? en
        ? "Connected"
        : "متصل"
      : worker?.connected === false
        ? en
          ? "Worker is running; terminal is not attached"
          : "العامل يعمل؛ الطرفية غير متصلة"
        : worker?.health_error
          ? en
            ? "Worker health check failed"
            : "فشل فحص صحة العامل"
          : worker?.process_alive === true
            ? en
              ? "Process alive; terminal attachment not confirmed"
              : "العملية حية؛ لم يُؤكّد اتصال الطرفية"
            : worker?.process_alive === false
              ? en
                ? "Worker process is not alive"
                : "عملية العامل غير حيّة"
              : worker?.known_connection === true &&
                  worker.pid == null &&
                  worker.status === "disconnected"
                ? en
                  ? "No worker process is recorded"
                  : "لا توجد عملية عامل مسجّلة"
                : worker?.known_connection === false
                  ? en
                    ? "No worker runtime is recorded"
                    : "لا يوجد تشغيل عامل مسجّل"
                  : en
                    ? "Worker state unavailable"
                    : "حالة العامل غير متاحة";

  return (
    <div
      style={{
        marginTop: 12,
        borderTop: "1px solid var(--border)",
        paddingTop: 12,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 8,
          marginBottom: 8,
        }}
      >
        <SectionLabel lang={lang}>
          {en ? "STRATEGY & ACCOUNT DECISION DESK" : "الاستراتيجية ومكتب قرارات الحساب"}
        </SectionLabel>
        <StateChip
          label={
            desk.source === "live" && desk.data
              ? statusLabel(desk.data.status)
              : desk.source === "loading"
                ? en ? "LOADING" : "جارٍ التحميل"
                : en ? "UNAVAILABLE" : "غير متاح"
          }
          color={
            desk.source === "live" && desk.data?.running
              ? "#22c55e"
              : desk.source === "live"
                ? "#f59e0b"
                : "var(--muted-foreground)"
          }
        />
      </div>
      <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
        {en
          ? "Bindings select an eligible research version; they do not authorize trades. Starting the desk is operational and the server rechecks all account, worker, entitlement, challenge, policy, and Risk Governor gates. The worker runtime is a separate rail."
          : "تختار الروابط إصداراً بحثياً مؤهلاً ولا تمنح صلاحية التداول. تشغيل المكتب إجراء تشغيلي، ويعيد الخادم فحص الحساب والعامل والاستحقاقات والتحدي والسياسة وبوابات حاكم المخاطر. تشغيل العامل مسار منفصل."}
      </div>

      {desk.source === "loading" ? (
        <LoadingState
          label={en ? "Reading account desk…" : "جارٍ قراءة مكتب الحساب…"}
          lang={lang}
        />
      ) : desk.source !== "live" || !desk.data ? (
        <ErrorState
          title={en ? "Account desk unavailable" : "مكتب الحساب غير متاح"}
          hint={
            desk.error ??
            (en
              ? "The owner-scoped decision-desk route could not be read."
              : "تعذّرت قراءة مسار مكتب الحساب المقيّد بالمالك.")
          }
          lang={lang}
        />
      ) : (
        <>
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: 8,
              marginBottom: 10,
              fontSize: "0.7rem",
              color: "var(--muted-foreground)",
              fontFamily: ff(lang),
            }}
          >
            <span>
              {en ? "Worker" : "العامل"}: {workerLabel}
              {worker?.port ? ` · ${worker.port}` : ""}
            </span>
            <span>
              {en ? "Cycles" : "الدورات"}: {desk.data.cycles}
            </span>
            <span>
              {en ? "Open positions" : "المراكز المفتوحة"}:{" "}
              {desk.data.positions_open ?? "—"}
            </span>
            {desk.data.running && (
              <span>
                {desk.data.symbols.join(", ") || "—"} · {desk.data.timeframe || "—"}
              </span>
            )}
          </div>
          {desk.data.last_error && (
            <div
              role="alert"
              style={{
                color: "#f59e0b",
                fontSize: "0.72rem",
                marginBottom: 8,
                fontFamily: ff(lang),
              }}
            >
              {en ? "Desk / worker issue: " : "مشكلة في المكتب / العامل: "}
              {desk.data.last_error}
            </div>
          )}

          <div style={{ marginBottom: 12, padding: "10px", border: "1px solid var(--border)", borderRadius: 6 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8 }}>
              <SectionLabel lang={lang}>
                {en ? "MT5 LIVE READINESS" : "جاهزية تداول MT5 الحي"}
              </SectionLabel>
              <StateChip
                label={
                  desk.data.execution_readiness.status === "LIVE"
                    ? (en ? "LIVE" : "مباشر")
                    : (en ? "BLOCKED" : "محجوب")
                }
                color={desk.data.execution_readiness.ready
                  ? toneColors.ok
                  : toneColors.danger}
              />
            </div>
            {desk.data.execution_readiness.blockers.length === 0 ? (
              <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)" }}>
                {en ? "No readiness blocker is reported." : "لا توجد عوائق جاهزية معلن عنها."}
              </div>
            ) : (
              <div style={{ display: "grid", gap: 6, fontSize: "0.72rem", color: "var(--muted-foreground)" }}>
                {desk.data.execution_readiness.blockers.map((blocker) => (
                  <div key={blocker.code}>
                    <strong>{blocker.code}</strong>
                    {blocker.detail ? ` — ${blocker.detail}` : ""}
                    {blocker.missing_rules?.length
                      ? `: ${blocker.missing_rules.join(", ")}`
                      : ""}
                    {typeof blocker.enabled_binding_count === "number"
                      ? ` (${en ? "enabled" : "مفعّلة"} ${blocker.enabled_binding_count}`
                      : ""}
                    {typeof blocker.paper_stage_count === "number"
                      ? `, ${en ? "paper" : "ورقي"} ${blocker.paper_stage_count})`
                      : typeof blocker.enabled_binding_count === "number"
                        ? ")"
                        : ""}
                  </div>
                ))}
              </div>
            )}
          </div>

          <AccountGovernancePanel
            accountId={accountId}
            lang={lang}
            version={version + refreshVersion}
          />

          <div style={{ marginBottom: 12 }}>
            <SectionLabel lang={lang}>
              {en ? "ACCOUNT BINDINGS" : "روابط الحساب"}
            </SectionLabel>
            {bindings.length === 0 ? (
              <EmptyState
                title={en ? "No strategies are bound" : "لا توجد استراتيجيات مرتبطة"}
                hint={
                  en
                    ? "Only registry strategies at validated, paper, or production stage may be bound."
                    : "لا يُربط إلا ما بلغ مرحلة validated أو paper أو production في السجل."
                }
                lang={lang}
              />
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {bindings.map((binding) => (
                  <div
                    key={`${binding.strategy_id}:${binding.variant_hash}`}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      flexWrap: "wrap",
                      border: "1px solid var(--border)",
                      borderRadius: 6,
                      padding: "0.5rem 0.6rem",
                      fontSize: "0.7rem",
                      fontFamily: ff(lang),
                    }}
                  >
                    <span>
                      {binding.strategy_id} · {binding.status.toUpperCase()} ·{" "}
                      {binding.registry_stage ?? (en ? "unknown stage" : "مرحلة غير معروفة")}
                      {!binding.in_registry
                        ? en ? " · missing from registry" : " · غير موجودة في السجل"
                        : ""}
                      {binding.variant_hash
                        ? ` · ${binding.variant_hash.slice(0, 12)}`
                        : ""}
                    </span>
                    <Btn
                      variant="danger"
                      disabled={busy !== null}
                      onClick={() => removeBinding(binding)}
                    >
                      {en ? "Remove binding" : "إزالة الربط"}
                    </Btn>
                  </div>
                ))}
              </div>
            )}

            {strategyState.source === "loading" ? (
              <LoadingState
                label={en ? "Reading the live strategy registry…" : "جارٍ قراءة سجل الاستراتيجيات الحي…"}
                lang={lang}
              />
            ) : strategyState.source !== "live" ? (
              <ErrorState
                title={en ? "Strategy registry unavailable" : "سجل الاستراتيجيات غير متاح"}
                hint={
                  strategyState.error ??
                  (en
                    ? "Eligible strategies cannot be offered without the live registry."
                    : "لا يمكن عرض استراتيجيات مؤهلة دون السجل الحي.")
                }
                lang={lang}
              />
            ) : bindableStrategies.length === 0 ? (
              <EmptyState
                title={en ? "No bindable strategy versions" : "لا توجد إصدارات قابلة للربط"}
                hint={en ? "Source: live /strategies registry." : "المصدر: سجل /strategies الحي."}
                lang={lang}
              />
            ) : (
              <div
                style={{
                  display: "flex",
                  gap: 8,
                  alignItems: "center",
                  flexWrap: "wrap",
                  marginTop: 8,
                }}
              >
                <label
                  style={{
                    display: "flex",
                    flexDirection: "column",
                    gap: 4,
                    color: "var(--muted-foreground)",
                    fontSize: "0.68rem",
                    fontFamily: ff(lang),
                  }}
                >
                  {en ? "Validated strategy version" : "إصدار استراتيجية مُتحقق"}
                  <select
                    aria-label={en ? "Validated strategy version" : "إصدار استراتيجية مُتحقق"}
                    value={selectedStrategy}
                    onChange={(event) => setSelectedStrategy(event.target.value)}
                    style={{
                      minWidth: 240,
                      color: "var(--foreground)",
                      background: "var(--background)",
                      border: "1px solid var(--border)",
                      borderRadius: 6,
                      padding: "0.45rem 0.55rem",
                    }}
                  >
                    <option value="">
                      {en ? "Select from live registry" : "اختر من السجل الحي"}
                    </option>
                    {bindableStrategies.map((strategy) => (
                      <option
                        key={`${strategy.id}:${strategy.variantHash ?? ""}`}
                        value={strategy.id}
                      >
                        {strategy.name} · {strategy.stage} ·{" "}
                        {strategy.id.slice(0, 8)} ·{" "}
                        {strategy.variantHash?.slice(0, 12) ??
                          (en ? "unversioned" : "بلا بصمة إصدار")}
                      </option>
                    ))}
                  </select>
                </label>
                <Btn
                  variant="primary"
                  disabled={
                    busy !== null ||
                    !selected ||
                    selectedAlreadyEnabled ||
                    strategyState.source !== "live"
                  }
                  onClick={bindSelectedStrategy}
                >
                  {busy === "bind"
                    ? en ? "Binding…" : "جارٍ الربط…"
                    : selectedAlreadyEnabled
                      ? en ? "Current version already bound" : "الإصدار الحالي مرتبط"
                      : en ? "Bind current version" : "ربط الإصدار الحالي"}
                </Btn>
              </div>
            )}
          </div>

          <div
            style={{
              borderTop: "1px solid var(--border)",
              paddingTop: 10,
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <SectionLabel lang={lang}>
              {en ? "DECISION DESK" : "مكتب القرارات"}
            </SectionLabel>
            {!workerReady && !desk.data.running && (
              <div
                role="status"
                style={{
                  color: "#f59e0b",
                  fontSize: "0.72rem",
                  fontFamily: ff(lang),
                }}
              >
                {en
                  ? "The account worker is started by the Host once the account is enrolled; worker lifecycle is not controlled from here. Runtime status is read-only."
                  : "يبدأ الـ Host عامل الحساب متى سُجّل الحساب؛ ولا تُدار دورة حياة العامل من هنا. حالة التشغيل للقراءة فقط."}
              </div>
            )}
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <label
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  color: "var(--muted-foreground)",
                  fontSize: "0.68rem",
                  fontFamily: ff(lang),
                }}
              >
                {en ? "Symbols (comma-separated)" : "الرموز (افصل بينها بفواصل)"}
                <input
                  aria-label={en ? "Symbols (comma-separated)" : "الرموز (افصل بينها بفواصل)"}
                  value={symbolsInput}
                  onChange={(event) => setSymbolsInput(event.target.value)}
                  placeholder={en ? "e.g. a registered symbol" : "مثال: رمز مسجّل"}
                  style={{
                    color: "var(--foreground)",
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.45rem 0.55rem",
                  }}
                />
              </label>
              <label
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  color: "var(--muted-foreground)",
                  fontSize: "0.68rem",
                  fontFamily: ff(lang),
                }}
              >
                {en ? "Timeframe" : "الإطار الزمني"}
                <input
                  aria-label={en ? "Timeframe" : "الإطار الزمني"}
                  value={timeframe}
                  onChange={(event) => setTimeframe(event.target.value)}
                  style={{
                    color: "var(--foreground)",
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.45rem 0.55rem",
                  }}
                />
              </label>
              <label
                style={{
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  color: "var(--muted-foreground)",
                  fontSize: "0.68rem",
                  fontFamily: ff(lang),
                }}
              >
                {en ? "Cycle interval (seconds)" : "فترة الدورة (ثوانٍ)"}
                <input
                  aria-label={en ? "Cycle interval (seconds)" : "فترة الدورة (ثوانٍ)"}
                  type="number"
                  min="1"
                  step="1"
                  value={intervalInput}
                  onChange={(event) => setIntervalInput(event.target.value)}
                  style={{
                    color: "var(--foreground)",
                    background: "var(--background)",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.45rem 0.55rem",
                    width: 130,
                  }}
                />
              </label>
              <label style={{
                display: "flex",
                alignItems: "center",
                gap: 8,
                marginBottom: 8,
                fontSize: "0.72rem",
                color: "var(--muted-foreground)",
              }}>
                <input
                  type="checkbox"
                  checked={deskPaper}
                  onChange={(event) => setDeskPaper(event.target.checked)}
                />
                {en
                  ? "Paper-only desk (no live venue orders)"
                  : "مكتب ورقي فقط (لا أوامر سوق حية)"}
              </label>
              <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
                <Btn
                  variant="primary"
                  disabled={
                    busy !== null ||
                    desk.data.running ||
                    !workerReady ||
                    !hasEnabledBinding ||
                    symbols.length === 0 ||
                    !timeframe.trim() ||
                    !Number.isFinite(interval) ||
                    interval <= 0
                  }
                  onClick={startDesk}
                >
                  {busy === "start"
                    ? en ? "Starting…" : "جارٍ التشغيل…"
                    : en ? "Start decision desk" : "تشغيل مكتب القرارات"}
                </Btn>
                <Btn
                  variant="danger"
                  disabled={busy !== null || !desk.data.running}
                  onClick={stopDesk}
                >
                  {busy === "stop"
                    ? en ? "Stopping…" : "جارٍ الإيقاف…"
                    : en ? "Stop decision desk" : "إيقاف مكتب القرارات"}
                </Btn>
              </div>
            </div>
          </div>
        </>
      )}
      {actionError && (
        <div
          role="alert"
          style={{
            color: "#f87171",
            fontSize: "0.72rem",
            marginTop: 8,
            fontFamily: ff(lang),
          }}
        >
          {actionError}
        </div>
      )}
      {actionNote && (
        <div
          role="status"
          style={{
            color: "#22c55e",
            fontSize: "0.72rem",
            marginTop: 8,
            fontFamily: ff(lang),
          }}
        >
          {actionNote}
        </div>
      )}
    </div>
  );
}

function AccountGovernancePanel({
  accountId,
  lang,
  version,
}: {
  accountId: string;
  lang: Language;
  version: number;
}) {
  const en = lang === "en";
  const [refreshVersion, setRefreshVersion] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNote, setActionNote] = useState<string | null>(null);
  const [riskDraft, setRiskDraft] = useState<AccountRiskPolicyLimits | null>(null);
  const risk = useData(
    () => api.getAccountRiskPolicy(accountId),
    version + refreshVersion,
  );
  const [windowsDraft, setWindowsDraft] =
    useState<AccountTradingWindows | null>(null);
  const tradingWindows = useData(
    () => api.getAccountTradingWindows(accountId),
    version + refreshVersion,
  );
  useEffect(() => {
    if (tradingWindows.source === "live" && tradingWindows.data) {
      setWindowsDraft(tradingWindows.data.trading_windows);
    }
  }, [tradingWindows.data, tradingWindows.source]);
  // Live-trading state comes from the DEVICE snapshot (bundle §3),
  // never from the cloud's own authorization row: the cloud row does
  // not carry the device's live consent.
  const liveSnapshot = useData(
    () => api.getLiveTradingSnapshot(accountId),
    version + refreshVersion,
  );
  const grantRequests = useData(
    () => api.getLiveAuthorizationRequests(accountId),
    version + refreshVersion,
  );

  useEffect(() => {
    if (risk.source === "live" && risk.data) {
      setRiskDraft(risk.data.policy);
    }
  }, [risk.data, risk.source]);

  const numericFields: {
    key: Exclude<
      keyof AccountRiskPolicyLimits,
      "require_stop_loss" | "one_position_only"
    >;
    label: { en: string; ar: string };
  }[] = [
    { key: "max_risk_per_trade", label: { en: "Max risk per trade", ar: "أقصى مخاطر للصفقة" } },
    { key: "max_daily_loss", label: { en: "Max daily loss", ar: "أقصى خسارة يومية" } },
    { key: "max_drawdown", label: { en: "Max drawdown", ar: "أقصى تراجع" } },
    { key: "max_open_positions", label: { en: "Max open positions", ar: "أقصى مراكز مفتوحة" } },
    { key: "max_leverage", label: { en: "Max leverage", ar: "أقصى رافعة" } },
  ];

  async function mutate<T>(
    request: () => Promise<{
      ok: boolean;
      data: T;
      source: "live" | "mock";
      error?: string;
    }>,
    success: string,
  ): Promise<T | null> {
    setBusy("action");
    setActionError(null);
    setActionNote(null);
    try {
      const result = await request();
      if (!result.ok || result.source !== "live") {
        setActionError(
          result.error ??
            (en ? "The API did not confirm the action." : "لم تؤكد الواجهة تنفيذ الإجراء."),
        );
        return null;
      }
      setActionNote(success);
      setRefreshVersion((current) => current + 1);
      return result.data;
    } catch (error) {
      setActionError(String(error));
      return null;
    } finally {
      setBusy(null);
    }
  }

  function changedRiskPolicy(): Partial<AccountRiskPolicyLimits> {
    if (!risk.data || !riskDraft) return {};
    return diffRiskPolicyLimits(riskDraft, risk.data.policy);
  }

  async function saveRiskPolicy() {
    const changes = changedRiskPolicy();
    if (Object.keys(changes).length === 0) return;
    const result = await mutate(
      () => api.updateAccountRiskPolicy(accountId, changes),
      en
        ? "Account risk limits updated. The Risk Governor still controls every execution."
        : "حُدّثت حدود مخاطر الحساب. يظل حاكم المخاطر متحكماً في كل تنفيذ.",
    );
    if (
      result &&
      (result.account_id !== accountId ||
        result.is_authorisation !== false ||
        result.authoritative_body !== "risk/governor.py")
    ) {
      setActionError(
        en
          ? "The API response did not confirm the account risk profile."
          : "لم تؤكد استجابة الواجهة ملف مخاطر الحساب.",
      );
      setActionNote(null);
    }
  }

  async function saveTradingWindows() {
    if (!windowsDraft || !tradingWindows.data) return;
    const current = tradingWindows.data.trading_windows;
    const changes: Partial<Omit<AccountTradingWindows, "mode">> = {};
    (Object.keys(windowsDraft) as (keyof AccountTradingWindows)[]).forEach(
      (key) => {
        if (key !== "mode" && windowsDraft[key] !== current[key]) {
          (changes as Record<string, unknown>)[key] = windowsDraft[key];
        }
      },
    );
    if (Object.keys(changes).length === 0) return;
    await mutate(
      () => api.updateAccountTradingWindows(accountId, changes),
      en
        ? "Trading-window toggles saved (shadow only)."
        : "حُفظت مفاتيح نوافذ التداول (ظلياً فقط).",
    );
  }

  async function resetRiskPolicy() {
    if (!risk.data || Object.keys(risk.data.override).length === 0) return;
    const confirmed = window.confirm(
      en
        ? "Remove all account-specific risk overrides and inherit the owner's limits?"
        : "إزالة جميع تجاوزات المخاطر الخاصة بالحساب والعودة إلى حدود المالك؟",
    );
    if (!confirmed) return;
    // The one-position guard survives a reset unless
    // the operator confirms dropping it explicitly (decided 2026-12-03).
    // Declining the second prompt still resets the other overrides
    // and keeps the guard on.
    const dropsGuard = riskPolicyResetDropsOnePosition(risk.data.override);
    const confirmDrop = dropsGuard
      ? window.confirm(
          en
            ? "The one-position guard is ON for this account. Drop the guard as well? Cancel keeps the guard on; the other overrides are still removed."
            : "حارس الموضع الواحد مفعّل لهذا الحساب. هل تسقط الحارس أيضاً؟ الإلغاء يُبقي الحارس مفعّلاً؛ وتُزال التجاوزات الأخرى.",
        )
      : false;
    const keptGuard = dropsGuard && !confirmDrop;
    await mutate(
      () => api.resetAccountRiskPolicy(accountId, confirmDrop),
      en
        ? keptGuard
          ? "Account overrides removed; owner risk limits are inherited. The one-position guard stays on."
          : "Account overrides removed; owner risk limits are inherited."
        : keptGuard
          ? "أُزيلت تجاوزات الحساب؛ يجري توريث حدود مخاطر المالك. حارس الموضع الواحد يبقى مفعّلاً."
          : "أُزيلت تجاوزات الحساب؛ يجري توريث حدود مخاطر المالك.",
    );
  }

  // Deferred grant/revoke (bundle §5.3): the site only RECORDS the
  // request. The device verifies MT5 identity through its probe + grant
  // path and reports the outcome back; a grant never completes without
  // the device probe, and a revoke stops the engine first (§5.7).
  async function requestLiveAuthorization(kind: "grant" | "revoke") {
    const confirmed = window.confirm(
      kind === "grant"
        ? en
          ? "Record a request for this account's explicit live-trading authorization? The device verifies MT5 identity and grants or refuses with a reason; nothing is granted here."
          : "تسجيل طلب لتفويض التداول الحي الصريح لهذا الحساب؟ يتحقق الجهاز من هوية MT5 ويمنح أو يرفض مع سبب؛ لا يُمنح شيء هنا."
        : en
          ? "Record a request to revoke this account's live-trading authorization? The device stops the engine first, then clears the record. Existing broker positions are not closed by revocation."
          : "تسجيل طلب لإلغاء تفويض التداول الحي لهذا الحساب؟ يوقف الجهاز المحرك أولاً ثم يمسح السجل. لا يؤدي الإلغاء إلى إغلاق مراكز الوسيط المفتوحة.",
    );
    if (!confirmed) return;
    const result = await mutate(
      () => api.requestLiveAuthorization(accountId, kind),
      en
        ? kind === "grant"
          ? "Live-authorization request recorded. The device verifies MT5 identity and reports the outcome here."
          : "Live-authorization revoke request recorded. The device stops the engine first and reports the outcome here."
        : kind === "grant"
          ? "سُجّل طلب التفويض الحي. يتحقق الجهاز من هوية MT5 ويبلّغ بالنتيجة هنا."
          : "سُجّل طلب إلغاء التفويض الحي. يوقف الجهاز المحرك أولاً ويبلّغ بالنتيجة هنا.",
    );
    if (result && result.account_id !== accountId) {
      setActionError(
        en
          ? "The API did not confirm the request."
          : "لم تؤكد الواجهة الطلب.",
      );
      setActionNote(null);
    }
  }

  const riskChanges = changedRiskPolicy();
  const latestRequest = latestGrantRequest(
    grantRequests.data?.requests ?? [],
  );

  return (
    <div style={{ marginBottom: 12, padding: 10, border: "1px solid var(--border)", borderRadius: 6 }}>
      <SectionLabel lang={lang}>
        {en ? "ACCOUNT RISK & LIVE AUTHORIZATION" : "مخاطر الحساب والتفويض الحي"}
      </SectionLabel>
      <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
        {en
          ? "Risk overrides can only tighten inherited limits. Risk values are fractions (0.004 = 0.4%); positions are a count and leverage is a multiple. Live authorization never starts execution."
          : "لا يمكن لتجاوزات المخاطر إلا تشديد الحدود الموروثة. قيم المخاطر كسور (0.004 = 0.4٪)، والمراكز عدد والرافعة مضاعف. التفويض الحي لا يبدأ التنفيذ."}
      </div>

      {risk.source === "loading" ? (
        <LoadingState label={en ? "Reading account risk limits…" : "جارٍ قراءة حدود مخاطر الحساب…"} lang={lang} />
      ) : risk.source !== "live" || !risk.data ? (
        <ErrorState
          title={en ? "Account risk policy unavailable" : "سياسة مخاطر الحساب غير متاحة"}
          hint={risk.error ?? (en ? "The live owner-scoped policy could not be read." : "تعذّرت قراءة السياسة الحية المقيّدة بالمالك.")}
          lang={lang}
        />
      ) : (
        <>
          <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
            {en ? "Effective limits inherited from " : "الحدود الفعلية موروثة من "}
            {risk.data.source === "owner"
              ? en ? "owner policy" : "سياسة المالك"
              : en ? "account policy" : "سياسة الحساب"}
            {risk.data.authoritative_body
              ? ` · ${en ? "authority" : "المرجعية"}: ${risk.data.authoritative_body}`
              : ""}
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
            {numericFields.map((field) => (
              <label
                key={field.key}
                style={{ display: "flex", flexDirection: "column", gap: 4, color: "var(--muted-foreground)", fontSize: "0.68rem", fontFamily: ff(lang) }}
              >
                {field.label[en ? "en" : "ar"]}
                <input
                  aria-label={field.label[en ? "en" : "ar"]}
                  type="number"
                  min={field.key === "max_open_positions" ? "1" : "0.001"}
                  step={field.key === "max_open_positions" ? "1" : "any"}
                  value={
                    riskDraft?.[field.key] ??
                    risk.data?.policy[field.key] ??
                    ""
                  }
                  onChange={(event) => {
                    const value = Number(event.target.value);
                    setRiskDraft((current) =>
                      current ? { ...current, [field.key]: value } : current,
                    );
                  }}
                  style={{ width: 130, color: "var(--foreground)", background: "var(--background)", border: "1px solid var(--border)", borderRadius: 6, padding: "0.45rem 0.55rem" }}
                />
              </label>
            ))}
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
              <input
                type="checkbox"
                checked={riskDraft?.require_stop_loss ?? risk.data.policy.require_stop_loss}
                onChange={(event) =>
                  setRiskDraft((current) =>
                    current
                      ? { ...current, require_stop_loss: event.target.checked }
                      : current,
                  )
                }
              />
              {en ? "Require stop loss" : "اشتراط وقف الخسارة"}
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
              <input
                type="checkbox"
                checked={riskDraft?.one_position_only ?? risk.data.policy.one_position_only}
                onChange={(event) =>
                  setRiskDraft((current) =>
                    current
                      ? { ...current, one_position_only: event.target.checked }
                      : current,
                  )
                }
              />
              {en ? "One position only" : "موضع واحد فقط"}
            </label>
            <Btn
              variant="primary"
              disabled={busy !== null || Object.keys(riskChanges).length === 0}
              onClick={saveRiskPolicy}
            >
              {busy === "action"
                ? en ? "Saving…" : "جارٍ الحفظ…"
                : en ? "Save risk limits" : "حفظ حدود المخاطر"}
            </Btn>
            <Btn
              variant="ghost"
              disabled={
                busy !== null ||
                Object.keys(risk.data?.override ?? {}).length === 0
              }
              onClick={resetRiskPolicy}
            >
              {en ? "Inherit owner limits" : "توريث حدود المالك"}
            </Btn>
          </div>
        </>
      )}

      <div style={{ borderTop: "1px solid var(--border)", marginTop: 12, paddingTop: 10 }}>
        <strong style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>
          {en ? "News / weekend entry windows — shadow" : "نوافذ الدخول وقت الأخبار والعطلة — ظلي"}
        </strong>
        <div style={{ ...hintStyle(en, lang), margin: "6px 0" }}>
          {en
            ? "New entries only, 5 minutes before/after high-impact news; existing positions are never closed. Crypto is excluded from the weekend guard. Shadow only: nothing is blocked yet."
            : "دخول جديد فقط، 5 دقائق قبل/بعد الخبر عالي التأثير؛ الصفقات القائمة لا تُغلق. الكريبتو مستثنى من حارس العطلة. ظلي فقط: لا منع بعد."}
        </div>
        {tradingWindows.source === "loading" ? (
          <LoadingState label={en ? "Reading trading windows…" : "جارٍ قراءة نوافذ التداول…"} lang={lang} />
        ) : tradingWindows.source !== "live" || !tradingWindows.data ? (
          <ErrorState
            title={en ? "Trading windows unavailable" : "نوافذ التداول غير متاحة"}
            hint={tradingWindows.error ?? "/accounts/{id}/trading-windows"}
            lang={lang}
          />
        ) : (
          <div style={{ display: "flex", gap: 14, flexWrap: "wrap", alignItems: "center" }}>
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
              <input
                type="checkbox"
                checked={windowsDraft?.news_guard_enabled ?? tradingWindows.data.trading_windows.news_guard_enabled}
                onChange={(event) =>
                  setWindowsDraft((current) =>
                    current ? { ...current, news_guard_enabled: event.target.checked } : current,
                  )
                }
              />
              {en ? "News guard (±5 min)" : "حارس الأخبار (±5 دقائق)"}
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 7, fontSize: "0.7rem", color: "var(--muted-foreground)" }}>
              <input
                type="checkbox"
                checked={windowsDraft?.weekend_guard_enabled ?? tradingWindows.data.trading_windows.weekend_guard_enabled}
                onChange={(event) =>
                  setWindowsDraft((current) =>
                    current ? { ...current, weekend_guard_enabled: event.target.checked } : current,
                  )
                }
              />
              {en ? "Weekend guard (crypto excluded)" : "حارس العطلة (الكريبتو مستثنى)"}
            </label>
            <Btn variant="primary" disabled={busy !== null} onClick={saveTradingWindows}>
              {busy === "action"
                ? en ? "Saving…" : "جارٍ الحفظ…"
                : en ? "Save toggles" : "حفظ المفاتيح"}
            </Btn>
          </div>
        )}
      </div>

      <div style={{ borderTop: "1px solid var(--border)", marginTop: 12, paddingTop: 10 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginBottom: 6 }}>
          <strong style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>
            {en ? "MT5 live authorization — device" : "تفويض MT5 الحي — الجهاز"}
          </strong>
          <StateChip
            label={
              liveSnapshot.source === "live" && liveSnapshot.data
                ? liveSnapshot.data.state === "fresh"
                  ? liveSnapshot.data.snapshot?.authorized
                    ? en ? "AUTHORIZED" : "مفوّض"
                    : en ? "NOT AUTHORIZED" : "غير مفوّض"
                  : en ? "UNAVAILABLE" : "غير متاح"
                : liveSnapshot.source === "loading"
                  ? en ? "LOADING" : "جارٍ التحميل"
                  : en ? "UNAVAILABLE" : "غير متاح"
            }
            color={
              liveSnapshot.source === "live" &&
              liveSnapshot.data?.state === "fresh" &&
              liveSnapshot.data.snapshot?.authorized
                ? "#22c55e"
                : liveSnapshot.source === "live" &&
                    liveSnapshot.data?.state === "fresh"
                  ? "#f59e0b"
                  : "#94a3b8"
            }
          />
          {liveSnapshot.source === "live" &&
            liveSnapshot.data?.state === "fresh" &&
            liveSnapshot.data.snapshot?.account_environment && (
              <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
                {en ? "Environment" : "البيئة"}: {liveSnapshot.data.snapshot.account_environment}
              </span>
            )}
          {liveSnapshot.source === "live" &&
            liveSnapshot.data?.state === "fresh" &&
            liveSnapshot.data.snapshot?.consented_at && (
              <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
                {en ? "Consented" : "الموافقة"}: {liveSnapshot.data.snapshot.consented_at}
              </span>
            )}
          {liveSnapshot.source === "live" &&
            liveSnapshot.data?.state === "fresh" &&
            liveSnapshot.data.snapshot?.venue_login && (
              <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
                {en ? "Venue" : "المنصة"}: MT5 {liveSnapshot.data.snapshot.venue_login}
                {liveSnapshot.data.snapshot.venue_server
                  ? ` · ${liveSnapshot.data.snapshot.venue_server}`
                  : ""}
              </span>
            )}
        </div>
        <div style={{ ...hintStyle(en, lang), marginBottom: 10 }}>
          {en
            ? "Live-trading state comes from the device, not this site's database. A stale or missing device report shows as unavailable, never as unauthorized. Grant and revoke are requests: the device verifies MT5 identity and reports the outcome here."
            : "تأتي حالة التداول الحي من الجهاز، لا من قاعدة بيانات هذا الموقع. التقرير القديم أو الغائب من الجهاز يظهر كغير متاح، وليس كغير مفوّض أبداً. المنح والإلغاء طلبات: يتحقق الجهاز من هوية MT5 ويبلّغ بالنتيجة هنا."}
        </div>
        {liveSnapshot.source === "loading" ? (
          <LoadingState label={en ? "Reading device live-trading state…" : "جارٍ قراءة حالة التداول الحي من الجهاز…"} lang={lang} />
        ) : liveSnapshot.source !== "live" || !liveSnapshot.data ? (
          <ErrorState
            title={en ? "Device live-trading state unavailable" : "حالة التداول الحي من الجهاز غير متاحة"}
            hint={liveSnapshot.error ?? (en ? "The device snapshot could not be read." : "تعذّرت قراءة لقطة الجهاز.")}
            lang={lang}
          />
        ) : liveSnapshot.data.state !== "fresh" ? (
          <ErrorState
            title={en ? "Device live-trading state unavailable" : "حالة التداول الحي من الجهاز غير متاحة"}
            hint={
              liveSnapshot.data.state === "stale"
                ? en
                  ? "The device has not reported recently — its last report is stale, so nothing is shown as authorized."
                  : "لم يبلّغ الجهاز مؤخراً — تقريره الأخير قديم، لذا لا يُعرض شيء كمفوّض."
                : en
                  ? "The device has not reported live-trading state for this account yet."
                  : "لم يبلّغ الجهاز بعد عن حالة التداول الحي لهذا الحساب."
            }
            lang={lang}
          />
        ) : (
          <>
            {liveSnapshot.data.snapshot && liveSnapshot.data.snapshot.refusals.length > 0 && (
              <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
                {liveSnapshot.data.snapshot.refusals.map((refusal) => (
                  <div key={refusal}>· {refusal}</div>
                ))}
              </div>
            )}
            {liveStartControlVisible({
              snapshot: liveSnapshot.data,
              isOwner: liveSnapshot.data.isolation?.ownership_verified === true,
            }) ? (
              <div style={{ fontSize: "0.68rem", color: "#22c55e", marginBottom: 8 }}>
                {en
                  ? "Ready — live trading can be started from the device. Engine start stays on the device; this site never starts it."
                  : "جاهز — يمكن بدء التداول الحي من الجهاز. يبقى بدء المحرك على الجهاز؛ هذا الموقع لا يبدؤه أبداً."}
              </div>
            ) : (
              <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
                {en
                  ? "Not ready to start from the device — see the refusals above."
                  : "غير جاهز للبدء من الجهاز — انظر أسباب الرفض أعلاه."}
              </div>
            )}
            <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", marginBottom: 8 }}>
              {en ? "Engine running on the device: " : "المحرك يعمل على الجهاز: "}
              {liveSnapshot.data.snapshot?.engine_running ? (en ? "yes" : "نعم") : (en ? "no" : "لا")}
              {liveSnapshot.data.snapshot?.promotion_cleared?.length
                ? ` · ${en ? "Cleared strategies" : "الاستراتيجيات المسموحة"}: ${liveSnapshot.data.snapshot.promotion_cleared.join(", ")}`
                : ""}
            </div>
          </>
        )}
        <Btn
          variant={
            liveSnapshot.data?.state === "fresh" &&
            liveSnapshot.data.snapshot?.authorized
              ? "danger"
              : "primary"
          }
          disabled={busy !== null}
          onClick={() =>
            requestLiveAuthorization(
              liveSnapshot.data?.state === "fresh" &&
                liveSnapshot.data.snapshot?.authorized
                ? "revoke"
                : "grant",
            )
          }
        >
          {busy === "action"
            ? en ? "Updating…" : "جارٍ التحديث…"
            : liveSnapshot.data?.state === "fresh" &&
                liveSnapshot.data.snapshot?.authorized
              ? en ? "Request revoke of live authorization" : "طلب إلغاء التفويض الحي"
              : en ? "Request live authorization" : "طلب التفويض الحي"}
        </Btn>
        {latestRequest && (
          <div
            style={{
              fontSize: "0.68rem",
              marginTop: 8,
              color:
                latestRequest.status === "refused"
                  ? "#f87171"
                  : latestRequest.status === "granted"
                    ? "#22c55e"
                    : "var(--muted-foreground)",
            }}
          >
            {en ? "Latest request" : "أحدث طلب"}: {latestRequest.kind} · {latestRequest.status}
            {latestRequest.reason ? ` — ${latestRequest.reason}` : ""}
          </div>
        )}
      </div>
      {actionError && (
        <div role="alert" style={{ color: "#f87171", fontSize: "0.72rem", marginTop: 8, fontFamily: ff(lang) }}>
          {actionError}
        </div>
      )}
      {actionNote && (
        <div role="status" style={{ color: "#22c55e", fontSize: "0.72rem", marginTop: 8, fontFamily: ff(lang) }}>
          {actionNote}
        </div>
      )}
    </div>
  );
}

function AccountLearningPanel({
  accountId,
  lang,
  version,
}: {
  accountId: string;
  lang: Language;
  version: number;
}) {
  const en = lang === "en";
  const learning = useData(() => api.getAccountLearning(accountId), version);
  const rows = learning.data?.records ?? [];
  return (
    <div
      style={{
        marginTop: 12,
        borderTop: "1px solid var(--border)",
        paddingTop: 12,
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 8,
          marginBottom: 8,
        }}
      >
        <SectionLabel lang={lang}>
          {en ? "ACCOUNT LEARNING" : "تعلم الحساب"}
        </SectionLabel>
        <StateChip
          label={
            learning.source === "live"
              ? en ? "LIVE" : "مباشر"
              : learning.source === "loading"
                ? en ? "LOADING" : "جارٍ التحميل"
                : en ? "UNAVAILABLE" : "غير متاح"
          }
          color={learning.source === "live" ? "#22c55e" : "#f59e0b"}
        />
      </div>
      {learning.source === "loading" ? (
        <LoadingState
          label={en ? "Reading account learning history…" : "جارٍ قراءة سجل تعلم الحساب…"}
          lang={lang}
        />
      ) : learning.source !== "live" ? (
        <ErrorState
          title={en ? "Account learning unavailable" : "تعلم الحساب غير متاح"}
          hint={
            learning.error ??
            (en
              ? "The account learning route could not be reached."
              : "تعذر الوصول إلى مسار تعلم الحساب.")
          }
          lang={lang}
        />
      ) : (
        <>
          {learning.data?.history_sync_error && (
            <div
              role="status"
              style={{
                marginBottom: 8,
                color: "#f59e0b",
                fontSize: "0.72rem",
                fontFamily: ff(lang),
              }}
            >
              {en ? "History sync issue: " : "مشكلة في مزامنة السجل: "}
              {learning.data.history_sync_error}
            </div>
          )}
          {learning.data?.storage_enabled === false && (
            <div
              style={{
                marginBottom: 8,
                color: "var(--muted-foreground)",
                fontSize: "0.7rem",
                fontFamily: ff(lang),
              }}
            >
              {en
                ? "Durable storage is disabled; these records may not survive restart."
                : "التخزين الدائم معطّل؛ قد لا تبقى هذه السجلات بعد إعادة التشغيل."}
            </div>
          )}
          {rows.length === 0 ? (
            <EmptyState
              title={en ? "No account experiences yet" : "لا توجد خبرات لهذا الحساب بعد"}
              hint={
                en
                  ? "Only closed-deal history attributed to this account appears here."
                  : "يظهر هنا فقط تاريخ الصفقات المغلقة المنسوب إلى هذا الحساب."
              }
              lang={lang}
            />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {rows.map((record: AccountLearningRecord) => (
                <div
                  key={record.id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: 10,
                    flexWrap: "wrap",
                    border: "1px solid var(--border)",
                    borderRadius: 6,
                    padding: "0.55rem 0.65rem",
                    fontSize: "0.7rem",
                    fontFamily: "var(--font-mono)",
                  }}
                >
                  <div>
                    <div style={{ fontWeight: 600 }}>
                      {record.symbol || record.title}
                      {record.direction ? ` · ${record.direction}` : ""}
                    </div>
                    <div style={{ color: "var(--muted-foreground)", marginTop: 3 }}>
                      {record.at || "—"} · {record.detail}
                    </div>
                  </div>
                  <span
                    style={{
                      color:
                        (record.pnl ?? 0) > 0
                          ? "#22c55e"
                          : (record.pnl ?? 0) < 0
                            ? "#ef4444"
                            : "var(--muted-foreground)",
                      fontWeight: 600,
                    }}
                  >
                    {record.pnl == null ? "—" : record.pnl.toFixed(2)}
                  </span>
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function StepBar({
  step,
  lang,
  direct,
}: {
  step: number;
  lang: Language;
  direct: boolean;
}) {
  const en = lang === "en";
  const steps = direct
    ? en
      ? ["Source & type", "Account details", "Registration", "Done"]
      : ["المصدر والنوع", "بيانات الحساب", "التسجيل", "تم"]
    : en
      ? ["Source & type", "Verify", "Review", "Done"]
      : ["المصدر والنوع", "التحقق", "المراجعة", "تم"];
  return (
    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 6 }}>
      {steps.map((label, index) => {
        const active = index + 1 === step;
        const done = index + 1 < step;
        return (
          <StateChip
            key={label}
            label={`${index + 1}. ${label}`}
            color={active ? "#38bdf8" : done ? "#22c55e" : "var(--muted-foreground)"}
          />
        );
      })}
    </div>
  );
}

function ScanReport({
  scan,
  lang,
  forTradersTypes,
}: {
  scan: OnboardingScanView;
  lang: Language;
  forTradersTypes: ForTradersAccountType[];
}) {
  const en = lang === "en";
  const report = scan.report;
  const productType = forTradersTypes.find(
    (item) => item.id === report.identity.provider_product_type,
  );
  const verificationColor =
    report.verification.status === "verified"
      ? "#22c55e"
      : report.verification.status === "failed"
        ? "#ef4444"
        : "#f59e0b";
  const terms = Object.entries(report.risk_rules.terms ?? {}).filter(
    ([, value]) => value !== null && value !== undefined && value !== "",
  );
  const verificationText =
    (en ? VERIFICATION_LABEL[report.verification.status]?.en : VERIFICATION_LABEL[report.verification.status]?.ar) ??
    report.verification.status.toUpperCase();
  const kindText =
    report.account_kind === "real" || report.account_kind === "demo" || report.account_kind === "challenge"
      ? en
        ? KIND_LABEL[report.account_kind].en
        : KIND_LABEL[report.account_kind].ar
      : report.account_kind.toUpperCase();

  return (
    <div style={{ border: "1px solid var(--border)", borderRadius: 8, padding: 12 }}>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
        <StateChip label={verificationText} color={verificationColor} />
        <StateChip label={kindText} color={KIND_COLOR[report.account_kind] ?? "#f59e0b"} />
        <StateChip
          label={report.kind_confirmed ? (en ? "KIND CONFIRMED" : "النوع مؤكد") : en ? "KIND ASSERTED" : "النوع مُعلَن"}
          color={report.kind_confirmed ? "#22c55e" : "#f59e0b"}
        />
        <StateChip
          label={report.approval.allowed ? (en ? "APPROVABLE" : "قابل للاعتماد") : en ? "REFUSED" : "مرفوض"}
          color={report.approval.allowed ? "#22c55e" : "#ef4444"}
        />
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))", gap: 10 }}>
        <div>
          <div style={labelStyle}>{en ? "IDENTITY" : "الهوية"}</div>
          <Row label={en ? "venue" : "المنصة"} value={report.identity.venue} />
          <Row label={en ? "login" : "الحساب"} value={report.identity.venue_login} />
          <Row label={en ? "server" : "الخادم"} value={report.identity.venue_server || "—"} />
          <Row label={en ? "provider" : "المزوّد"} value={report.identity.provider || "—"} />
          <Row
            label={en ? "provider evidence" : "دليل المزوّد"}
            value={report.identity.provider_basis ?? "unknown"}
          />
          <Row label={en ? "program" : "البرنامج"} value={report.identity.program || "—"} />
          {report.identity.provider_product_type && (
            <>
              <Row
                label={en
                  ? "ForTraders type · unverified"
                  : "نوع ForTraders · غير متحقق"}
                value={productType
                  ? en ? productType.label_en : productType.label_ar
                  : report.identity.provider_product_type}
              />
              {report.identity.provider_program_type && (
                <Row
                  label={en ? "catalog class" : "تصنيف الدليل"}
                  value={en
                    ? PROGRAM_TYPE_LABEL[report.identity.provider_program_type].en
                    : PROGRAM_TYPE_LABEL[report.identity.provider_program_type].ar}
                />
              )}
            </>
          )}
          <Row label={en ? "currency" : "العملة"} value={report.identity.currency || "—"} />
        </div>

        <div>
          <div style={labelStyle}>{en ? "PERMISSIONS" : "الصلاحيات"}</div>
          {Object.entries(report.permissions ?? {}).map(([key, value]) => (
            <Row
              key={key}
              label={(en ? PERMISSION_LABEL[key]?.en : PERMISSION_LABEL[key]?.ar) ?? key}
              value={
                (en ? PERMISSION_VALUE_LABEL[String(value)]?.en : PERMISSION_VALUE_LABEL[String(value)]?.ar) ??
                String(value)
              }
            />
          ))}
          <div style={{ ...labelStyle, marginTop: 8 }}>{en ? "HOW THE KIND WAS DECIDED" : "كيف حُدّد النوع"}</div>
          <div dir="auto" style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
            {report.kind_basis}
          </div>
          <div dir="auto" style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 3 }}>
            {report.kind_reason}
          </div>
        </div>

        <div>
          <div style={labelStyle}>{en ? "RISK RULES" : "قواعد المخاطر"}</div>
          {report.risk_rules.known ? (
            <>
              {terms.map(([key, value]) => (
                <Row key={key} label={(en ? TERM_LABEL[key]?.en : TERM_LABEL[key]?.ar) ?? key} value={String(value)} />
              ))}
              {report.risk_rules.missing.length > 0 && (
                <div style={{ fontSize: "0.68rem", color: "#f59e0b", fontFamily: ff(lang), marginTop: 4 }}>
                  {en ? "Unknown: " : "غير معروف: "}
                  {report.risk_rules.missing
                    .map((key) => (en ? TERM_LABEL[key]?.en : TERM_LABEL[key]?.ar) ?? key)
                    .join(", ")}
                </div>
              )}
            </>
          ) : (
            <div style={{ fontSize: "0.7rem", color: "#f59e0b", fontFamily: ff(lang) }}>
              {en ? "No in-force policy is attached to this account." : "لا توجد سياسة سارية مرتبطة بهذا الحساب."}
            </div>
          )}
        </div>
      </div>

      {report.approval.refusals.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div style={labelStyle}>{en ? "WHY IT CANNOT BE APPROVED" : "لماذا لا يمكن اعتماده"}</div>
          {report.approval.refusals.map((reason) => (
            <div key={reason} style={{ fontSize: "0.72rem", color: "#f87171", fontFamily: ff(lang), marginTop: 2 }}>
              {en ? REFUSAL_LABEL[reason]?.en ?? reason : REFUSAL_LABEL[reason]?.ar ?? reason}
            </div>
          ))}
        </div>
      )}

      {report.uncertainties.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div style={labelStyle}>{en ? "WHAT IS NOT CONFIRMED" : "ما لم يُؤكَّد"}</div>
          {report.uncertainties.map((item) => (
            <div key={item.code} style={{ fontSize: "0.7rem", color: "#f59e0b", fontFamily: ff(lang), marginTop: 2 }}>
              <div>{en ? UNCERTAINTY_LABEL[item.code]?.en ?? item.code : UNCERTAINTY_LABEL[item.code]?.ar ?? item.code}</div>
              {item.detail && (
                <div dir="auto" style={{ fontSize: "0.64rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", marginTop: 1 }}>
                  {item.detail}
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div style={{ marginTop: 10, fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
        {en
          ? `report ${scan.scan_id} · expires ${new Date(scan.expires_at * 1000).toLocaleTimeString()} · is_authorisation=false · trade_authority=${scan.trade_authority}`
          : `تقرير ${scan.scan_id} · ينتهي ${new Date(scan.expires_at * 1000).toLocaleTimeString()} · is_authorisation=false · trade_authority=${scan.trade_authority}`}
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, fontSize: "0.7rem", fontFamily: "var(--font-mono)", marginTop: 2 }}>
      <span style={{ color: "var(--muted-foreground)" }}>{label}</span>
      <span style={{ textAlign: "end", wordBreak: "break-word" }}>{value}</span>
    </div>
  );
}

const labelStyle: React.CSSProperties = {
  fontSize: "0.62rem",
  fontFamily: "var(--font-mono)",
  color: "var(--muted-foreground)",
  letterSpacing: "0.06em",
  marginBottom: 4,
};

function hintStyle(en: boolean, lang: Language): React.CSSProperties {
  return {
    marginTop: 8,
    fontSize: "0.7rem",
    color: "var(--muted-foreground)",
    fontFamily: ff(lang),
    lineHeight: 1.5,
  };
}

function Field({
  label,
  value,
  onChange,
  secret,
  placeholder,
  type,
  step,
  fullWidth,
}: {
  lang: Language;
  label: string;
  value: string;
  onChange: (v: string) => void;
  secret?: boolean;
  placeholder?: string;
  type?: string;
  step?: string;
  fullWidth?: boolean;
}) {
  return (
    <label
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 3,
        ...(fullWidth
          ? { width: "100%", maxWidth: "100%", minWidth: 0, boxSizing: "border-box" as const }
          : {}),
      }}
    >
      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.04em" }}>
        {label}
      </span>
      <input
        type={secret ? "password" : type ?? "text"}
        step={step}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
        style={{
          padding: "6px 9px",
          borderRadius: 5,
          border: "1px solid var(--border)",
          background: "var(--muted)",
          color: "var(--foreground)",
          fontSize: "0.78rem",
          fontFamily: "var(--font-body)",
          ...(fullWidth
            ? {
                width: "100%",
                maxWidth: "100%",
                minWidth: 0,
                boxSizing: "border-box" as const,
              }
            : { minWidth: 150 }),
        }}
      />
    </label>
  );
}
