import { useEffect, useMemo, useState } from "react";
import type { CSSProperties } from "react";
import type {
  AccountChallengeView,
  AccountLiveAuthorizationStatus,
  AccountRiskProfileView,
  AccountRow,
  AuditEntry,
  ChangeRequest,
  ChallengePolicyRecord,
  DriftStatusView,
  Language,
  QualityStatusView,
  ResearchGateRow,
  ResearchPromotionsView,
  ReviewQueueView,
  RiskVeto,
} from "../../types";
import { Btn, Card, EmptyState, ErrorState, PageHeader, SectionLabel, StateChip, ff, isRtl } from "../ui/shared";
import { api, useData } from "../../lib/useData";
import type { AsyncData } from "../../lib/useData";

/* Phase 3 live build — Item 5 (governance view), 2026-11-27.
 *
 * READ-ONLY by decision (user, 2026-11-27 ~10:35 EET): no approve/deny/grant/
 * register action exists on this page. The previous approve/deny mutation
 * calls (api.approveChangeRequest / api.denyChangeRequest) were removed.
 * Decisions are made in the operator console / GOVERNANCE OS, never here.
 *
 * Unified account model: the same fields and lifecycle for EVERY trading
 * account (1556265, 1848210, 1705779, 12652979, okx-live, okx-demo).
 * Every section carries its source + timestamp. Live-but-empty sections
 * (0 vetoes, 0 change requests, empty gates/promotions/monitoring) are
 * labelled live-but-empty — never "no governance activity", never mock data.
 * The audit trail (117 real rows in the cloud DB) is the genuinely live
 * core and is the default tab.
 */

const NAVY = "#0c2d4d";
const GOLD = "#c9a227";

/* Verified tenant mapping (2026-11-26/27): device user 0f90e696 and cloud
 * user a04253a8 are drsauce85; cloud user fc10f436… is n.abohindy. */
const OWNER_LABEL: Record<string, string> = {
  "0f90e696": "drsauce85",
  a04253a8: "drsauce85",
  "fc10f436-1e4c-4f46-9aa5-5f1e8f7c3d13": "n.abohindy",
};

const KIND_LABEL: Record<string, [string, string]> = {
  promote: ["Promote", "ترقية"],
  quarantine: ["Quarantine", "حجر صحي"],
  config: ["Config", "إعداد"],
};

const STATUS_LABEL: Record<string, [string, string]> = {
  pending: ["Pending", "معلّق"],
  approved: ["Approved", "تمت الموافقة"],
  denied: ["Denied", "مرفوض"],
  cancelled: ["Cancelled", "ملغي"],
};

const STATUS_COLORS: Record<string, string> = {
  pending: "#f59e0b",
  approved: "#22c55e",
  denied: "#ef4444",
  cancelled: "var(--muted-foreground)",
};

const GATE_LABEL: Record<string, [string, string]> = {
  passed: ["Passed", "ناجح"],
  failed: ["Failed", "فاشل"],
  pending: ["Pending", "معلّق"],
};

const GATE_COLORS: Record<string, string> = {
  passed: "#22c55e",
  failed: "#ef4444",
  pending: "#f59e0b",
};

const CATEGORY_COLORS: Record<string, string> = {
  risk: "#ef4444",
  promotion: "#22c55e",
  execution: "#3b82f6",
  auth: "#f59e0b",
  policy: "#8b5cf6",
};

const STAGE_COLORS: Record<string, string> = {
  research: "#3b82f6",
  candidate: "#f59e0b",
  validated: "#22c55e",
  paper: "#3b82f6",
  production: "#22c55e",
  quarantined: "#ef4444",
};

const UI: Record<string, Record<string, string>> = {
  en: {
    page: "Governance Center",
    subtitle:
      "Per-account governance — policy, binding, live consent, risk limits, vetoes, change requests and the audit trail. Learning proposes; governance alone decides. Read-only.",
    chain: "SYSTEM AUTHORITY → GOVERNANCE OS → APPROVE / VETO",
    tabAccount: "Account",
    tabCompare: "Compare",
    tabRequests: "Change Requests",
    tabAudit: "Audit",
    tabVetoes: "Vetoes",
    tabGates: "Validation Gates",
    tabPromotions: "Promotions",
    tabMonitoring: "Monitoring",
    pending: "PENDING",
    all: "ALL",
    requested: "Requested by",
    kind: "KIND",
    target: "TARGET",
    reason: "REASON",
    history: "HISTORY",
    refresh: "Refresh",
    loading: "Loading…",
    source: "SOURCE",
    live: "live",
    mock: "mock",
    stale: "STALE",
    lastLive: "last live read",
    readOnly: "READ-ONLY",
    readOnlyNote:
      "This dashboard is read-only. No approve, deny, grant or register action exists here — governance decisions are made in the operator console / GOVERNANCE OS and recorded in the audit trail.",
    accountSwitcher: "TRADING ACCOUNT",
    noAccounts: "No accounts returned",
    noAccountsHint: "/accounts — sign in to load the live account list.",
    selectAccountHint: "Select an account to inspect its governance state.",
    compareTitle: "Cross-account comparison",
    compareHint:
      "Same fields, same lifecycle, for every account — whether it trades now or later. 1556265 and 1848210 trade live (December Clash); 1705779, 12652979 and the OKX accounts are monitoring-only.",
    policyTitle: "Governing policy",
    bindingTitle: "Binding & readiness",
    consentTitle: "Live consent",
    riskTitle: "Governor & risk limits",
    owner: "Owner",
    program: "Program",
    provider: "Provider",
    server: "Server",
    login: "Login",
    venue: "Venue",
    policyVersion: "Policy version",
    window: "Window",
    drawdownType: "Drawdown type",
    accountSize: "Account size",
    allowedSymbols: "Allowed symbols",
    emptyAllowList: "empty — default denied",
    defaultRule: "Default",
    missingRules: "Missing rules",
    fullyResolved: "fully resolved",
    notFullyResolved: "not fully resolved",
    noBinding: "No binding",
    bindingConflict: "Binding conflict",
    baseline: "Baseline",
    gradeable: "gradeable",
    notGradeable: "not gradeable",
    startEquity: "Start equity",
    blockers: "Blockers",
    noBlockers: "No blockers",
    readiness: "Readiness",
    eligibleStrategies: "Eligible strategies",
    noneEligible: "none eligible",
    consentGranted: "Live consent granted",
    consentNotGranted: "No live consent",
    monitoringOnly: "monitoring-only",
    consentedAt: "Consented at",
    perTrade: "Max risk / trade",
    dailyLoss: "Max daily loss",
    maxDrawdown: "Max drawdown",
    maxOpen: "Max open positions",
    maxLeverage: "Max leverage",
    requireSL: "Stop-loss required",
    ownerPolicy: "Owner risk policy (documented)",
    ownerPolicyBody:
      "1% per trade · 3% daily loss · 10% trailing drawdown from the equity peak. Pilot sizing cap: equity × 0.06 / entry price. SL-distance floor: max(2× spread, 10 ticks) — fails open when unmeasurable.",
    ownerPolicySource: "documented 2026-11-24 — not an endpoint value",
    governorBody: "Trade authority: risk/governor.py. The governor vetoes; it never force-closes an open position.",
    liveEmpty: "Live — 0 rows",
    liveEmptyHint:
      "The cloud endpoint answered live and its store holds no records yet. This is live-but-empty — not “no governance activity”, and no mock data is shown.",
    auditCount: "audit rows",
    auditSystemNote:
      "System-wide audit trail (cloud DB, 117 rows at verification 2026-11-27). Audit entries are not per-account — they record every governance, risk, auth and policy event across all accounts.",
    auditEmpty: "No audit entries yet",
    auditEmptyHint: "/audit",
    actor: "Actor",
    detail: "Detail",
    refusalExpander: "Structured refusal",
    refusalCode: "Code",
    refusalReason: "Reason",
    refusalMessage: "Message",
    refusalFields: "Fields",
    vetoesSharedNote:
      "Vetoes live in the shared risk_vetoes table (tenant isolation is not complete: data_isolated_per_user: false) — the list below is system-wide, not per-account.",
    vetoesEmptyHint: "/risk/vetoes",
    requestsUnreachable: "Governance API unreachable",
    requestsUnreachableHint:
      "This section is shown only while the API is live — nothing is fabricated here.",
    gatesEmpty: "No validation reports yet",
    gatesEmptyHint: "/research/gates",
    samples: "Samples",
    expected: "Expected value",
    failing: "Failing gates",
    promosEmpty: "No ladder movement yet",
    promosEmptyHint: "/research/promotions",
    byStage: "BY STAGE",
    noEvents: "no history events recorded for this strategy yet",
    driftTitle: "Drift",
    qualityTitle: "Quality",
    reviewTitle: "Review queue",
    monitoringHint:
      "Monitoring proposes (quarantine / promotion candidates); governance alone decides. Live-but-empty until the cloud holds monitoring records.",
    sectionFailed: "Read failed",
    sectionFailedHint: "Showing the last live state below, marked stale. No value was invented.",
    policiesFailed: "Policy list unreachable — policy terms below come from the account challenge view only.",
    challengeFailed: "Challenge view unreachable for this account.",
    authFailed: "Live-authorization read failed for this account.",
    riskFailed: "Risk-policy read failed for this account.",
    unknown: "unknown",
    yes: "yes",
    no: "no",
  },
  ar: {
    page: "مركز الحوكمة",
    subtitle:
      "حوكمة لكل حساب — السياسة والربط والموافقة الحية وحدود المخاطر والفيتوهات وطلبات التغيير وسجل التدقيق. التعلّم يقترح؛ والحوكمة وحدها تقرر. قراءة فقط.",
    chain: "سلطة النظام ← GOVERNANCE OS ← قرار / فيتو",
    tabAccount: "الحساب",
    tabCompare: "مقارنة",
    tabRequests: "طلبات التغيير",
    tabAudit: "سجل التدقيق",
    tabVetoes: "الفيتوهات",
    tabGates: "بوابات التحقق",
    tabPromotions: "الترقيات",
    tabMonitoring: "المراقبة",
    pending: "معلّق",
    all: "الكل",
    requested: "قدّمه",
    kind: "النوع",
    target: "الهدف",
    reason: "السبب",
    history: "السجل",
    refresh: "تحديث",
    loading: "جارٍ التحميل…",
    source: "المصدر",
    live: "مباشر",
    mock: "محاكاة",
    stale: "قديم",
    lastLive: "آخر قراءة حيّة",
    readOnly: "قراءة فقط",
    readOnlyNote:
      "هذه اللوحة للقراءة فقط. لا يوجد فيها أي إجراء موافقة أو رفض أو منح أو تسجيل — قرارات الحوكمة تُتخذ في كونسول المشغّل / GOVERNANCE OS وتُسجَّل في سجل التدقيق.",
    accountSwitcher: "حساب التداول",
    noAccounts: "لم تُرجَع أي حسابات",
    noAccountsHint: "/accounts — سجّل الدخول لتحميل قائمة الحسابات الحيّة.",
    selectAccountHint: "اختر حسابًا لعرض حالته الحوكمية.",
    compareTitle: "مقارنة بين الحسابات",
    compareHint:
      "نفس الحقول ونفس دورة الحياة لكل حساب — سواء كان يتداول الآن أو لاحقًا. 1556265 و1848210 يتداولان حيًا (ديسمبر)؛ و1705779 و12652979 وحسابا OKX للمراقبة فقط.",
    policyTitle: "السياسة الحاكمة",
    bindingTitle: "الربط والجاهزية",
    consentTitle: "الموافقة الحية",
    riskTitle: "الحاكم وحدود المخاطر",
    owner: "المالك",
    program: "البرنامج",
    provider: "المزوّد",
    server: "الخادم",
    login: "الدخول",
    venue: "المنصة",
    policyVersion: "إصدار السياسة",
    window: "النافذة",
    drawdownType: "نوع السحب",
    accountSize: "حجم الحساب",
    allowedSymbols: "الرموز المسموحة",
    emptyAllowList: "فارغة — الافتراضي مرفوض",
    defaultRule: "الافتراضي",
    missingRules: "قواعد ناقصة",
    fullyResolved: "محدَّدة بالكامل",
    notFullyResolved: "غير محدَّدة بالكامل",
    noBinding: "لا يوجد ربط",
    bindingConflict: "تعارض في الربط",
    baseline: "خط الأساس",
    gradeable: "قابل للتقييم",
    notGradeable: "غير قابل للتقييم",
    startEquity: "حقوق البداية",
    blockers: "الموانع",
    noBlockers: "لا موانع",
    readiness: "الجاهزية",
    eligibleStrategies: "الاستراتيجيات المؤهلة",
    noneEligible: "لا مؤهلة",
    consentGranted: "موافقة حية ممنوحة",
    consentNotGranted: "لا توجد موافقة حية",
    monitoringOnly: "للمراقبة فقط",
    consentedAt: "مُنحت في",
    perTrade: "أقصى مخاطرة / صفقة",
    dailyLoss: "أقصى خسارة يومية",
    maxDrawdown: "أقصى سحب",
    maxOpen: "أقصى مراكز مفتوحة",
    maxLeverage: "أقصى رافعة",
    requireSL: "وقف الخسارة مطلوب",
    ownerPolicy: "سياسة مخاطر المالك (موثَّقة)",
    ownerPolicyBody:
      "1% لكل صفقة · 3% خسارة يومية · 10% سحب متتابع من ذروة الحقوق. سقف حجم التجربة: الحقوق × 0.06 / سعر الدخول. حدّ مسافة الوقف: max(2× السبريد، 10 تيك) — يفشل مفتوحًا عند تعذّر القياس.",
    ownerPolicySource: "موثَّقة 2026-11-24 — ليست قيمة من نقطة نهاية",
    governorBody: "سلطة التداول: risk/governor.py. الحاكم يعترض بالفيتو؛ ولا يغلق قسرًا أي مركز مفتوح.",
    liveEmpty: "مباشر — 0 صفوف",
    liveEmptyHint:
      "أجابت نقطة النهاية السحابية مباشرةً ومخزنها لا يحمل سجلات بعد. هذا «مباشر لكن فارغ» — وليس «لا نشاط حوكمي»، ولا تُعرض بيانات محاكاة.",
    auditCount: "صف تدقيق",
    auditSystemNote:
      "سجل تدقيق على مستوى المنظومة (قاعدة السحابة، 117 صفًا عند التحقق 2026-11-27). قيود التدقيق ليست لكل حساب — بل تسجّل كل أحداث الحوكمة والمخاطر والمصادقة والسياسة عبر كل الحسابات.",
    auditEmpty: "لا قيود تدقيق بعد",
    auditEmptyHint: "/audit",
    actor: "الفاعل",
    detail: "التفصيل",
    refusalExpander: "الرفض المُهيكل",
    refusalCode: "الرمز",
    refusalReason: "السبب",
    refusalMessage: "الرسالة",
    refusalFields: "الحقول",
    vetoesSharedNote:
      "الفيتوهات في جدول risk_vetoes المشترك (عزل المستأجرين غير مكتمل: data_isolated_per_user: false) — القائمة أدناه على مستوى المنظومة لا لكل حساب.",
    vetoesEmptyHint: "/risk/vetoes",
    requestsUnreachable: "واجهة الحوكمة غير متاحة",
    requestsUnreachableHint: "يُعرض هذا القسم فقط عندما تكون الواجهة حيّة — لا شيء مُختلق هنا.",
    gatesEmpty: "لا تقارير تحقق بعد",
    gatesEmptyHint: "/research/gates",
    samples: "العينات",
    expected: "القيمة المتوقعة",
    failing: "البوابات الفاشلة",
    promosEmpty: "لا حركة على السلّم بعد",
    promosEmptyHint: "/research/promotions",
    byStage: "حسب المرحلة",
    noEvents: "لا أحداث سجل مسجّلة لهذه الاستراتيجية بعد",
    driftTitle: "الانحراف",
    qualityTitle: "الجودة",
    reviewTitle: "قائمة المراجعة",
    monitoringHint:
      "المراقبة تقترح (مرشحو حجر أو ترقية)؛ والحوكمة وحدها تقرر. مباشر لكن فارغ حتى تحمل السحابة سجلات مراقبة.",
    sectionFailed: "فشلت القراءة",
    sectionFailedHint: "تُعرض أدناه آخر حالة حيّة معروفة موسومة «قديم». لم تُختلَق أي قيمة.",
    policiesFailed: "تعذّر الوصول لقائمة السياسات — شروط السياسة أدناه من منظر تحدي الحساب فقط.",
    challengeFailed: "تعذّر الوصول لمنظر التحدي لهذا الحساب.",
    authFailed: "فشلت قراءة الموافقة الحية لهذا الحساب.",
    riskFailed: "فشلت قراءة سياسة المخاطر لهذا الحساب.",
    unknown: "غير معروف",
    yes: "نعم",
    no: "لا",
  },
};

type Tab = "account" | "requests" | "audit" | "vetoes" | "gates" | "promotions" | "monitoring";

function fmtTs(ts: number | null): string {
  if (!ts) return "—";
  return new Date(ts).toLocaleString("en-GB", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(v < 0.01 ? 2 : 0)}%`;
}

/** Last-known live payload: on a read failure the page keeps showing the
 *  last live data it saw, flagged stale with its timestamp — never invented. */
interface LastKnown<T> {
  data: T | null;
  source: "live" | "mock" | "loading";
  stale: boolean;
  at: number | null;
  error?: string;
}

function useLastKnown<T>(d: AsyncData<T>): LastKnown<T> {
  const [last, setLast] = useState<{ data: T; at: number } | null>(null);
  useEffect(() => {
    if (d.source === "live" && d.data !== null && d.data !== undefined) {
      setLast({ data: d.data, at: Date.now() });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [d.source, d.data]);
  if (d.source === "live" && d.data !== null && d.data !== undefined) {
    return { data: d.data, source: "live", stale: false, at: last?.at ?? Date.now(), error: d.error };
  }
  if (last) {
    return { data: last.data, source: "mock", stale: true, at: last.at, error: d.error };
  }
  return { data: d.data, source: d.source, stale: false, at: null, error: d.error };
}

function SourceLine({
  lang,
  t,
  endpoint,
  source,
  stale,
  at,
  error,
}: {
  lang: Language;
  t: Record<string, string>;
  endpoint: string;
  source: "live" | "mock" | "loading";
  stale: boolean;
  at: number | null;
  error?: string;
}) {
  return (
    <div
      style={{
        fontSize: "0.66rem",
        fontFamily: "var(--font-mono)",
        color: stale ? "#f59e0b" : "var(--muted-foreground)",
        display: "flex",
        gap: 8,
        flexWrap: "wrap",
        alignItems: "center",
      }}
    >
      <span>
        {t.source}: {source === "live" || stale ? t.live : source === "loading" ? t.loading : t.mock}
      </span>
      <span>· {endpoint}</span>
      {stale && <span style={{ color: "#f59e0b", fontWeight: 700 }}>· {t.stale}</span>}
      {at && (
        <span>
          · {t.lastLive}: {fmtTs(at)}
        </span>
      )}
      {error && source !== "live" && <span>· {error}</span>}
      <span style={{ display: "none" }}>{lang}</span>
    </div>
  );
}

function LiveEmpty({ t, hint }: { t: Record<string, string>; hint: string }) {
  return (
    <Card
      style={{
        background: "rgba(201,162,39,0.05)",
        borderColor: "rgba(201,162,39,0.35)",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
        <StateChip label={t.liveEmpty} color={GOLD} />
        <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
          {hint}
        </span>
      </div>
      <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", lineHeight: 1.6, margin: "8px 0 0", fontFamily: ff("en") }}>
        {t.liveEmptyHint}
      </p>
    </Card>
  );
}

function KV({ k, v }: { k: string; v: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: "0.76rem", padding: "3px 0" }}>
      <span style={{ color: "var(--muted-foreground)" }}>{k}</span>
      <b style={{ color: "var(--foreground)", textAlign: "end", fontFamily: "var(--font-mono)", fontWeight: 500 }}>{v}</b>
    </div>
  );
}

/* ─── Per-account governance panel ─────────────────────────────────────── */

function AccountPanel({
  lang,
  t,
  account,
  challenge,
  auth,
  risk,
  policy,
}: {
  lang: Language;
  t: Record<string, string>;
  account: AccountRow;
  challenge: LastKnown<AccountChallengeView>;
  auth: LastKnown<AccountLiveAuthorizationStatus>;
  risk: LastKnown<AccountRiskProfileView>;
  policy: ChallengePolicyRecord | null;
}) {
  const rtl = isRtl(lang);
  const ch = challenge.data;
  const au = auth.data;
  const rk = risk.data;
  const allowed = policy?.instruments?.allowed_symbols;
  const windowText =
    policy?.effective_from && policy?.effective_until
      ? `${policy.effective_from.slice(0, 10)} → ${policy.effective_until.slice(0, 10)}`
      : policy?.effective_from ?? policy?.effective_until ?? "—";

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
      <Card style={{ borderColor: `${GOLD}55`, background: `linear-gradient(135deg, ${NAVY}0d, transparent)` }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <SectionLabel lang={lang}>{account.display_name || account.venue_login}</SectionLabel>
          <StateChip label={`${t.login}: ${account.venue_login}`} color={NAVY} />
          <StateChip label={account.provider || account.venue} color={GOLD} />
          <StateChip
            label={`${t.owner}: ${OWNER_LABEL[account.owner_user_id] ?? account.owner_user_id}`}
            color="#3b82f6"
          />
          <StateChip label={account.venue_server || "—"} color="var(--muted-foreground)" />
          <span style={{ marginInlineStart: "auto", fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
            {t.venue}: {account.venue} · {account.venue_currency || "—"}
          </span>
        </div>
        <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", lineHeight: 1.6, margin: "8px 0 0", fontFamily: ff(lang) }}>
          {rtl
            ? "نفس الحقول ونفس دورة الحياة لكل حساب: تسجيل ← ربط ← مراقبة ← تداول حي ← إغلاق. التعلّم يقترح والحوكمة وحدها تقرر."
            : "Same fields, same lifecycle for every account: register → bind → monitor → live trade → close. Learning proposes; governance alone decides."}
        </p>
      </Card>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "0.75rem" }}>
        {/* Governing policy */}
        <Card>
          <SectionLabel lang={lang}>{t.policyTitle}</SectionLabel>
          <div style={{ marginTop: 6 }}>
            <SourceLine
              lang={lang}
              t={t}
              endpoint="/challenge/policies + /accounts/{id}/challenge"
              source={challenge.source}
              stale={challenge.stale}
              at={challenge.at}
              error={challenge.error}
            />
          </div>
          {challenge.stale && (
            <p style={{ fontSize: "0.7rem", color: "#f59e0b", margin: "6px 0 0", fontFamily: ff(lang) }}>
              {t.sectionFailedHint}
            </p>
          )}
          {ch ? (
            <div style={{ marginTop: 8 }}>
              <KV k={t.program} v={ch.binding?.program ?? account.program ?? "—"} />
              <KV k={t.provider} v={ch.binding?.provider ?? account.provider ?? "—"} />
              <KV k={t.policyVersion} v={policy?.policy_version ?? "—"} />
              <KV k={t.window} v={windowText} />
              <KV k={t.drawdownType} v={policy?.drawdown_type ?? "—"} />
              <KV k={t.accountSize} v={policy?.account_size ? `$${policy.account_size.toLocaleString("en-US")}` : "—"} />
              <KV
                k={t.allowedSymbols}
                v={
                  allowed && allowed.length > 0
                    ? allowed.join(", ")
                    : allowed && allowed.length === 0
                      ? t.emptyAllowList
                      : "—"
                }
              />
              <KV k={t.defaultRule} v={policy?.instruments?.default ?? "—"} />
              <KV
                k={t.missingRules}
                v={policy?.missing_rules && policy.missing_rules.length > 0 ? policy.missing_rules.join(", ") : "—"}
              />
              <div style={{ marginTop: 6 }}>
                <StateChip
                  label={
                    policy
                      ? policy.is_fully_resolved
                        ? t.fullyResolved
                        : t.notFullyResolved
                      : t.unknown
                  }
                  color={policy?.is_fully_resolved ? "#22c55e" : "#f59e0b"}
                />
              </div>
              {policy?.instruments?.allowed_symbols?.length === 0 && (
                <p style={{ fontSize: "0.72rem", color: "#f59e0b", margin: "8px 0 0", fontFamily: ff(lang), lineHeight: 1.6 }}>
                  {rtl
                    ? "قائمة السماح فارغة والافتراضي مرفوض: هذا الحساب لا يتداول حيًا — لسببين معًا: القائمة الفارغة وغياب استراتيجية فوركس مروَّجة."
                    : "Allow-list is empty and the default is denied: this account trades nothing live — for two reasons at once: the empty allow-list and no promoted Forex strategy."}
                </p>
              )}
            </div>
          ) : (
            <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang) }}>
              {t.challengeFailed}
            </p>
          )}
        </Card>

        {/* Binding & readiness */}
        <Card>
          <SectionLabel lang={lang}>{t.bindingTitle}</SectionLabel>
          <div style={{ marginTop: 6 }}>
            <SourceLine
              lang={lang}
              t={t}
              endpoint="/accounts/{id}/challenge"
              source={challenge.source}
              stale={challenge.stale}
              at={challenge.at}
              error={challenge.error}
            />
          </div>
          {ch ? (
            <div style={{ marginTop: 8 }}>
              <KV
                k={t.bindingTitle}
                v={ch.binding ? `${ch.binding.provider} · ${ch.binding.program}` : t.noBinding}
              />
              <KV k={t.bindingConflict} v={ch.binding_conflict ? t.yes : t.no} />
              <KV
                k={t.baseline}
                v={`${ch.baseline?.gradeable ? t.gradeable : t.notGradeable} · ${t.startEquity}: ${ch.baseline?.start_equity ?? "—"}`}
              />
              <KV
                k={t.readiness}
                v={
                  ch.execution_readiness
                    ? `${ch.execution_readiness.status} · ${(ch.execution_readiness.blockers ?? []).length} ${t.blockers.toLowerCase()}`
                    : "—"
                }
              />
              <KV
                k={t.eligibleStrategies}
                v={
                  ch.execution_readiness?.eligible_strategies?.length
                    ? ch.execution_readiness.eligible_strategies.join(", ")
                    : t.noneEligible
                }
              />
              {(ch.execution_readiness?.blockers ?? []).length > 0 ? (
                <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                  {(ch.execution_readiness?.blockers ?? []).map((b) => (
                    <div key={b.code} style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: "#ef4444" }}>
                      ✕ {b.code} — {b.detail}
                    </div>
                  ))}
                </div>
              ) : (
                <p style={{ fontSize: "0.74rem", color: "#22c55e", margin: "8px 0 0", fontFamily: ff(lang) }}>
                  {t.noBlockers}
                </p>
              )}
            </div>
          ) : (
            <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang) }}>
              {t.challengeFailed}
            </p>
          )}
        </Card>

        {/* Live consent */}
        <Card>
          <SectionLabel lang={lang}>{t.consentTitle}</SectionLabel>
          <div style={{ marginTop: 6 }}>
            <SourceLine
              lang={lang}
              t={t}
              endpoint="/accounts/{id}/live-authorization"
              source={auth.source}
              stale={auth.stale}
              at={auth.at}
              error={auth.error}
            />
          </div>
          {au ? (
            <div style={{ marginTop: 8 }}>
              <StateChip
                label={au.authorized ? t.consentGranted : `${t.consentNotGranted} · ${t.monitoringOnly}`}
                color={au.authorized ? "#22c55e" : "#f59e0b"}
              />
              {au.consented_at && (
                <div style={{ marginTop: 8 }}>
                  <KV k={t.consentedAt} v={au.consented_at} />
                </div>
              )}
              {!au.authorized && (
                <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang), lineHeight: 1.6 }}>
                  {rtl
                    ? "لا موافقة حية لهذا الحساب — للمراقبة فقط. المنح قرار صريح منفصل من المالك، ولا يُمنح من هذه اللوحة."
                    : "No live consent for this account — monitoring-only. A grant is a separate explicit owner decision, never granted from this dashboard."}
                </p>
              )}
            </div>
          ) : (
            <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang) }}>
              {t.authFailed}
            </p>
          )}
        </Card>

        {/* Governor & risk limits */}
        <Card>
          <SectionLabel lang={lang}>{t.riskTitle}</SectionLabel>
          <div style={{ marginTop: 6 }}>
            <SourceLine
              lang={lang}
              t={t}
              endpoint="/accounts/{id}/risk-policy"
              source={risk.source}
              stale={risk.stale}
              at={risk.at}
              error={risk.error}
            />
          </div>
          {rk?.policy ? (
            <div style={{ marginTop: 8 }}>
              <KV k={t.perTrade} v={fmtPct(rk.policy.max_risk_per_trade)} />
              <KV k={t.dailyLoss} v={fmtPct(rk.policy.max_daily_loss)} />
              <KV k={t.maxDrawdown} v={fmtPct(rk.policy.max_drawdown)} />
              <KV k={t.maxOpen} v={String(rk.policy.max_open_positions ?? "—")} />
              <KV k={t.maxLeverage} v={String(rk.policy.max_leverage ?? "—")} />
              <KV k={t.requireSL} v={rk.policy.require_stop_loss ? t.yes : t.no} />
              <KV
                k={t.source}
                v={`${rk.source ?? "—"} · ${rk.authoritative_body ?? "risk/governor.py"}`}
              />
            </div>
          ) : (
            <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang) }}>
              {t.riskFailed}
            </p>
          )}
          <div
            style={{
              marginTop: 10,
              padding: "8px 10px",
              borderRadius: 6,
              background: "rgba(12,45,77,0.05)",
              border: `1px solid ${NAVY}33`,
            }}
          >
            <div style={{ fontSize: "0.72rem", fontWeight: 700, color: NAVY, fontFamily: ff(lang) }}>
              {t.ownerPolicy}
            </div>
            <p style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", lineHeight: 1.7, margin: "4px 0 0", fontFamily: ff(lang) }}>
              {t.ownerPolicyBody}
            </p>
            <div style={{ fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginTop: 4 }}>
              {t.source}: {t.ownerPolicySource}
            </div>
          </div>
          <p style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang), lineHeight: 1.6 }}>
            {t.governorBody}
          </p>
        </Card>
      </div>
    </div>
  );
}

/* ─── Cross-account comparison ─────────────────────────────────────────── */

function CompareRow({
  lang,
  t,
  account,
  policies,
}: {
  lang: Language;
  t: Record<string, string>;
  account: AccountRow;
  policies: ChallengePolicyRecord[];
}) {
  const challenge = useData(() => api.getAccountChallenge(account.account_id), 0);
  const auth = useData(() => api.getAccountLiveAuthorization(account.account_id), 0);
  const risk = useData(() => api.getAccountRiskPolicy(account.account_id), 0);
  const ch = challenge.data;
  const au = auth.data;
  const rk = risk.data;
  const policy = useMemo(
    () =>
      policies.find(
        (p) =>
          ch?.binding &&
          p.provider === ch.binding.provider &&
          p.program === ch.binding.program,
      ) ?? null,
    [policies, ch],
  );
  const cell: CSSProperties = {
    padding: "8px 10px",
    fontSize: "0.74rem",
    fontFamily: "var(--font-mono)",
    borderBottom: "1px solid var(--border)",
    verticalAlign: "top",
    color: "var(--foreground)",
  };
  const live = challenge.source === "live" || auth.source === "live" || risk.source === "live";
  return (
    <tr>
      <td style={cell}>
        <b>{account.venue_login}</b>
        <div style={{ fontSize: "0.66rem", color: "var(--muted-foreground)" }}>
          {OWNER_LABEL[account.owner_user_id] ?? account.owner_user_id} · {account.venue_server}
        </div>
        {!live && (
          <div style={{ fontSize: "0.66rem", color: "#f59e0b" }}>{t.stale} / {t.mock}</div>
        )}
      </td>
      <td style={cell}>{ch?.binding ? `${ch.binding.provider} · ${ch.binding.program}` : account.program || "—"}</td>
      <td style={cell}>{policy?.policy_version ?? "—"}</td>
      <td style={cell}>{ch ? (ch.binding ? (ch.binding_conflict ? t.bindingConflict : "✓") : t.noBinding) : "—"}</td>
      <td style={cell}>
        {au ? (
          au.authorized ? (
            <span style={{ color: "#22c55e" }}>{t.consentGranted}</span>
          ) : (
            <span style={{ color: "#f59e0b" }}>
              {t.consentNotGranted}
            </span>
          )
        ) : (
          "—"
        )}
      </td>
      <td style={cell}>{rk?.policy ? fmtPct(rk.policy.max_risk_per_trade) : "—"}</td>
      <td style={cell}>{rk?.policy ? fmtPct(rk.policy.max_daily_loss) : "—"}</td>
      <td style={cell}>{rk?.policy ? fmtPct(rk.policy.max_drawdown) : "—"}</td>
      <td style={cell}>
        {ch?.execution_readiness?.eligible_strategies?.length
          ? ch.execution_readiness.eligible_strategies.join(", ")
          : t.noneEligible}
      </td>
      <td style={cell}>
        {ch?.execution_readiness
          ? `${ch.execution_readiness.status} · ${(ch.execution_readiness.blockers ?? []).map((b) => b.code).join(", ") || t.noBlockers}`
          : "—"}
      </td>
    </tr>
  );
}

/* ─── Page ─────────────────────────────────────────────────────────────── */

export default function GovernancePage({ lang }: { lang: Language }) {
  const rtl = isRtl(lang);
  const t = UI[lang];
  const [version, setVersion] = useState(0);
  const [tab, setTab] = useState<Tab>("audit");
  const [sub, setSub] = useState<"pending" | "all">("pending");
  const [compare, setCompare] = useState(false);
  const [selId, setSelId] = useState<string | null>(null);

  const accounts = useData(() => api.getAccounts(), version);
  const changes = useData(() => api.getChangeRequests(), version);
  const audit = useData(() => api.getAudit(), version);
  const vetoes = useData(() => api.getVetoes(), version);
  const gates = useData(() => api.getResearchGates(), version);
  const promos = useData(() => api.getResearchPromotions(), version);
  const drift = useData(() => api.getMonitoringDrift(), version);
  const quality = useData(() => api.getMonitoringQuality(), version);
  const review = useData(() => api.getMonitoringReview(), version);
  const policiesNov = useData(() => api.getChallengePolicies("For Traders", "November Clash"), version);
  const policiesWed = useData(() => api.getChallengePolicies("For Traders", "Wednesday Clash"), version);

  const accountsKnown = useLastKnown(accounts);
  const changesKnown = useLastKnown(changes);
  const auditKnown = useLastKnown(audit);
  const vetoesKnown = useLastKnown(vetoes);
  const gatesKnown = useLastKnown(gates);
  const promosKnown = useLastKnown(promos);
  const driftKnown = useLastKnown(drift);
  const qualityKnown = useLastKnown(quality);
  const reviewKnown = useLastKnown(review);
  const policiesNovKnown = useLastKnown(policiesNov);
  const policiesWedKnown = useLastKnown(policiesWed);

  const accountList = (accountsKnown.data ?? []) as AccountRow[];
  const allPolicies = useMemo(
    () => [
      ...((policiesNovKnown.data?.detail ?? []) as ChallengePolicyRecord[]),
      ...((policiesWedKnown.data?.detail ?? []) as ChallengePolicyRecord[]),
    ],
    [policiesNovKnown.data, policiesWedKnown.data],
  );

  /* Default selection: the live account 1556265, else the first account. */
  useEffect(() => {
    if (selId === null && accountList.length > 0) {
      const preferred = accountList.find((a) => a.venue_login === "1556265") ?? accountList[0];
      setSelId(preferred.account_id);
      /* Bump `version` so the per-account loaders re-run for the
       * auto-selected account: they key on `version`, not on `selId`,
       * so without this the sections stay on their first (mock) answer. */
      setVersion((v) => v + 1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [accountList.length]);

  const selected = accountList.find((a) => a.account_id === selId) ?? null;

  /* Per-account loaders re-run when the selection changes: they key on
   * `selId` as well as `version`, so the auto-select (and any later
   * selection change) re-invokes them with the selected account — the
   * version bump alone did not reliably do so on first open. */
  const challengeRaw = useData(
    () =>
      selId
        ? api.getAccountChallenge(selId)
        : Promise.resolve({ ok: false, data: {} as AccountChallengeView, source: "mock" as const, error: t.selectAccountHint }),
    version,
    [selId],
  );
  const authRaw = useData(
    () =>
      selId
        ? api.getAccountLiveAuthorization(selId)
        : Promise.resolve({ ok: false, data: { account_id: "", authorized: false } as AccountLiveAuthorizationStatus, source: "mock" as const, error: t.selectAccountHint }),
    version,
    [selId],
  );
  const riskRaw = useData(
    () =>
      selId
        ? api.getAccountRiskPolicy(selId)
        : Promise.resolve({ ok: false, data: {} as AccountRiskProfileView, source: "mock" as const, error: t.selectAccountHint }),
    version,
    [selId],
  );
  const challenge = useLastKnown(challengeRaw);
  const auth = useLastKnown(authRaw);
  const risk = useLastKnown(riskRaw);

  const selectedPolicy = useMemo(() => {
    const ch = challenge.data;
    if (!ch?.binding) return null;
    return (
      allPolicies.find(
        (p) => p.provider === ch.binding?.provider && p.program === ch.binding?.program,
      ) ?? null
    );
  }, [challenge.data, allPolicies]);

  const allChanges = (changesKnown.data ?? []) as ChangeRequest[];
  const rows = sub === "pending" ? allChanges.filter((c) => c.status === "pending") : allChanges;
  const auditRows = (auditKnown.data ?? []) as AuditEntry[];
  const vetoRows = (vetoesKnown.data ?? []) as RiskVeto[];
  const gateRows = (gatesKnown.data ?? []) as ResearchGateRow[];
  const promoData = promosKnown.data as ResearchPromotionsView | null;
  const active =
    tab === "audit" ? audit : tab === "vetoes" ? vetoes : tab === "gates" ? gates : tab === "promotions" ? promos : tab === "monitoring" ? drift : changes;

  const summaryCards = [
    {
      label: rtl ? "قيد المراجعة" : "Pending",
      value: String(allChanges.filter((c) => c.status === "pending").length),
      color: "#f59e0b",
    },
    {
      label: rtl ? "موافق عليها" : "Approved",
      value: String(allChanges.filter((c) => c.status === "approved").length),
      color: "#22c55e",
    },
    {
      label: rtl ? "مرفوضة" : "Denied",
      value: String(allChanges.filter((c) => c.status === "denied").length),
      color: "#ef4444",
    },
    {
      label: rtl ? "بوابات فاشلة" : "Failing gates",
      value: String(
        gatesKnown.source === "live" && gatesKnown.data
          ? (gatesKnown.data as ResearchGateRow[]).filter((r) => r.passed === false).length
          : 0,
      ),
      color: "#8b5cf6",
    },
    {
      label: rtl ? "سجل التدقيق (حي)" : "Audit rows (live)",
      value: String(auditRows.length),
      color: GOLD,
    },
    {
      label: rtl ? "فيتوهات (حية)" : "Vetoes (live)",
      value: String(vetoRows.length),
      color: "#ef4444",
    },
  ];

  const loadingCard = (
    <Card>
      <div style={{ fontSize: "0.85rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
        {t.loading}
      </div>
    </Card>
  );

  const unreachableCard = (
    <Card>
      <ErrorState title={t.requestsUnreachable} hint={t.requestsUnreachableHint} lang={lang} />
    </Card>
  );

  const TABS: Array<[Tab, string]> = [
    ["account", t.tabAccount],
    ["audit", `${t.tabAudit} (${auditRows.length})`],
    ["requests", t.tabRequests],
    ["vetoes", `${t.tabVetoes} (${vetoRows.length})`],
    ["gates", t.tabGates],
    ["promotions", t.tabPromotions],
    ["monitoring", t.tabMonitoring],
  ];

  const headCell: CSSProperties = {
    padding: "8px 10px",
    fontSize: "0.66rem",
    fontFamily: "var(--font-mono)",
    letterSpacing: "0.06em",
    textTransform: "uppercase",
    color: "var(--muted-foreground)",
    borderBottom: `1px solid ${GOLD}44`,
    textAlign: "start",
    background: `${NAVY}08`,
  };

  return (
    <div>
      <PageHeader
        title={t.page}
        subtitle={t.subtitle}
        lang={lang}
        actions={
          <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>
            ↻ {t.refresh}
          </Btn>
        }
      />

      <Card style={{ marginBottom: "1rem", background: "rgba(245,158,11,0.04)", borderColor: "rgba(245,158,11,0.25)" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
          <SectionLabel lang={lang}>{rtl ? "سلطة القرار" : "Decision Authority"}</SectionLabel>
          <StateChip label={t.readOnly} color={GOLD} />
        </div>
        <p style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", lineHeight: 1.6, margin: "8px 0 0", fontFamily: ff(lang) }}>
          {rtl
            ? "كل قرار تنفيذ أو ترقية أو حظر يمر عبر GOVERNANCE OS؛ لا توجد صلاحية تنفيذ ضمن البوابة نفسها."
            : "Every execution, promotion, or veto decision passes through GOVERNANCE OS; no execution authority exists inside the portal itself."}
        </p>
        <p style={{ fontSize: "0.72rem", color: GOLD, lineHeight: 1.6, margin: "6px 0 0", fontFamily: ff(lang) }}>
          {t.readOnlyNote}
        </p>
      </Card>

      <div
        style={{
          marginBottom: "1rem",
          padding: "8px 12px",
          background: NAVY,
          color: "#fff",
          border: `1px solid ${GOLD}66`,
          borderRadius: 6,
          fontSize: "0.68rem",
          fontFamily: "var(--font-mono)",
          letterSpacing: "0.05em",
        }}
      >
        {t.chain}
      </div>

      {/* ── Account switcher + per-account governance ── */}
      <Card style={{ marginBottom: "1rem", borderColor: `${GOLD}55` }}>
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <SectionLabel lang={lang}>{t.accountSwitcher}</SectionLabel>
          <Btn variant={compare ? "ghost" : "primary"} onClick={() => setCompare(false)}>
            {t.tabAccount}
          </Btn>
          <Btn variant={compare ? "primary" : "ghost"} onClick={() => setCompare(true)}>
            {t.tabCompare}
          </Btn>
          <span style={{ marginInlineStart: "auto" }}>
            <SourceLine
              lang={lang}
              t={t}
              endpoint="/accounts"
              source={accountsKnown.source}
              stale={accountsKnown.stale}
              at={accountsKnown.at}
              error={accountsKnown.error}
            />
          </span>
        </div>
        {accountsKnown.source === "loading" ? (
          <div style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", marginTop: 10, fontFamily: ff(lang) }}>
            {t.loading}
          </div>
        ) : accountList.length === 0 ? (
          <div style={{ marginTop: 10 }}>
            <EmptyState title={t.noAccounts} hint={t.noAccountsHint} />
          </div>
        ) : (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10 }}>
            {accountList.map((a) => (
              <Btn
                key={a.account_id}
                variant={!compare && selected?.account_id === a.account_id ? "primary" : "ghost"}
                onClick={() => {
                  setCompare(false);
                  setSelId(a.account_id);
                  setVersion((v) => v + 1);
                }}
              >
                {a.venue_login} · {OWNER_LABEL[a.owner_user_id] ?? a.owner_user_id}
              </Btn>
            ))}
          </div>
        )}
      </Card>

      {compare ? (
        <Card style={{ marginBottom: "1rem", padding: 0, overflow: "auto" }}>
          <div style={{ padding: "0.85rem 0.9rem 0" }}>
            <SectionLabel lang={lang}>{t.compareTitle}</SectionLabel>
            <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", lineHeight: 1.6, margin: "6px 0 10px", fontFamily: ff(lang) }}>
              {t.compareHint}
            </p>
            <SourceLine
              lang={lang}
              t={t}
              endpoint="/accounts + /accounts/{id}/challenge + /live-authorization + /risk-policy"
              source={accountsKnown.source}
              stale={accountsKnown.stale}
              at={accountsKnown.at}
            />
          </div>
          {accountList.length === 0 ? (
            <div style={{ padding: "0.9rem" }}>
              <EmptyState title={t.noAccounts} hint={t.noAccountsHint} />
            </div>
          ) : (
            <table style={{ width: "100%", borderCollapse: "collapse", marginTop: 10, minWidth: 900 }}>
              <thead>
                <tr>
                  <th style={headCell}>{t.login}</th>
                  <th style={headCell}>{t.program}</th>
                  <th style={headCell}>{t.policyVersion}</th>
                  <th style={headCell}>{t.bindingTitle}</th>
                  <th style={headCell}>{t.consentTitle}</th>
                  <th style={headCell}>{t.perTrade}</th>
                  <th style={headCell}>{t.dailyLoss}</th>
                  <th style={headCell}>{t.maxDrawdown}</th>
                  <th style={headCell}>{t.eligibleStrategies}</th>
                  <th style={headCell}>{t.readiness}</th>
                </tr>
              </thead>
              <tbody>
                {accountList.map((a) => (
                  <CompareRow key={a.account_id} lang={lang} t={t} account={a} policies={allPolicies} />
                ))}
              </tbody>
            </table>
          )}
        </Card>
      ) : selected ? (
        <div style={{ marginBottom: "1rem" }}>
          {(policiesNovKnown.source !== "live" || policiesWedKnown.source !== "live") && (
            <p style={{ fontSize: "0.72rem", color: "#f59e0b", margin: "0 0 8px", fontFamily: ff(lang) }}>
              {t.policiesFailed}
            </p>
          )}
          <AccountPanel
            lang={lang}
            t={t}
            account={selected}
            challenge={challenge}
            auth={auth}
            risk={risk}
            policy={selectedPolicy}
          />
        </div>
      ) : (
        <Card style={{ marginBottom: "1rem" }}>
          <div style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
            {t.selectAccountHint}
          </div>
        </Card>
      )}

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))",
          gap: "0.75rem",
          marginBottom: "1rem",
        }}
      >
        {summaryCards.map((card) => (
          <Card key={card.label} style={{ padding: "0.85rem 0.9rem", borderColor: `${card.color}33` }}>
            <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", letterSpacing: "0.08em", color: "var(--muted-foreground)", textTransform: "uppercase" }}>
              {card.label}
            </div>
            <div style={{ marginTop: 8, display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <span style={{ fontSize: "1.45rem", fontWeight: 600, fontFamily: "var(--font-display)", color: card.color }}>{card.value}</span>
              <span style={{ width: 10, height: 10, borderRadius: "50%", background: card.color, display: "inline-block" }} />
            </div>
          </Card>
        ))}
      </div>

      <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: "1rem", flexWrap: "wrap" }}>
        {TABS.map(([k, label]) => (
          <Btn key={k} variant={tab === k ? "primary" : "ghost"} onClick={() => setTab(k)}>
            {label}
          </Btn>
        ))}
        {tab === "requests" &&
          (["pending", "all"] as const).map((k) => (
            <Btn key={k} variant={sub === k ? "primary" : "ghost"} onClick={() => setSub(k)}>
              {k === "pending" ? t.pending : t.all}
            </Btn>
          ))}
        <span style={{ marginInlineStart: "auto", fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
          {t.source}: {active.source === "live" ? t.live : t.mock}
          {active.error ? ` · ${active.error}` : ""}
        </span>
      </div>

      {tab === "account" ? (
        <Card>
          <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", lineHeight: 1.7, margin: 0, fontFamily: ff(lang) }}>
            {rtl
              ? "منظر الحساب أعلاه هو منظر الحوكمة لكل حساب: السياسة الحاكمة والربط والموافقة الحية وحدود الحاكم — لكل حساب على حدة، مع مقارنة بين الحسابات. استخدم تبويبات سجل التدقيق والطلبات والفيتوهات والبوابات أدناه للمناظر على مستوى المنظومة."
              : "The account view above is the per-account governance view: governing policy, binding, live consent and governor limits — one account at a time, with cross-account comparison. Use the audit, requests, vetoes and gates tabs below for the system-wide views."}
          </p>
        </Card>
      ) : tab === "requests" ? (
        changesKnown.source === "loading" ? (
          loadingCard
        ) : changesKnown.source !== "live" && !changesKnown.stale ? (
          unreachableCard
        ) : rows.length === 0 ? (
          <LiveEmpty t={t} hint="/governance/change-requests — in-process store on the cloud backend" />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            {changesKnown.stale && (
              <Card style={{ borderColor: "rgba(245,158,11,0.4)" }}>
                <div style={{ fontSize: "0.74rem", color: "#f59e0b", fontFamily: ff(lang) }}>
                  {t.stale} · {t.lastLive}: {fmtTs(changesKnown.at)} — {t.sectionFailedHint}
                </div>
              </Card>
            )}
            <Card style={{ borderColor: `${GOLD}55` }}>
              <p style={{ fontSize: "0.76rem", color: GOLD, margin: 0, fontFamily: ff(lang), lineHeight: 1.6 }}>
                {t.readOnlyNote}
              </p>
            </Card>
            {rows.map((c) => {
              const color = STATUS_COLORS[c.status] ?? "var(--muted-foreground)";
              return (
                <Card key={c.id} style={{ borderColor: c.status === "pending" ? `${STATUS_COLORS.pending}55` : "var(--border)" }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <SectionLabel lang={lang}>{c.id}</SectionLabel>
                    <StateChip label={KIND_LABEL[c.kind]?.[rtl ? 1 : 0] ?? c.kind} color="#3b82f6" />
                    <StateChip label={STATUS_LABEL[c.status]?.[rtl ? 1 : 0] ?? c.status} color={color} />
                    <span style={{ marginInlineStart: "auto", fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", display: "flex", gap: 6, flexWrap: "wrap" }}>
                      <span>{t.target}: <b style={{ color: "var(--foreground)" }}>{c.target}</b></span>
                      <span>{t.requested}: {c.requestedBy}</span>
                      <span>{c.createdAt}</span>
                    </span>
                  </div>
                  <p style={{ fontSize: "0.78rem", color: "var(--foreground)", fontFamily: ff(lang), margin: "8px 0 0" }}>
                    {c.reason}
                  </p>
                  {c.history.length > 0 && (
                    <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 2 }}>
                      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{t.history}</span>
                      {c.history.map((h, i) => (
                        <span key={i} style={{ fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: i === c.history.length - 1 ? color : "var(--muted-foreground)" }}>
                          › {h}
                        </span>
                      ))}
                    </div>
                  )}
                </Card>
              );
            })}
          </div>
        )
      ) : tab === "audit" ? (
        auditKnown.source === "loading" ? (
          loadingCard
        ) : auditKnown.source !== "live" && !auditKnown.stale ? (
          unreachableCard
        ) : auditRows.length === 0 ? (
          <EmptyState title={t.auditEmpty} hint={t.auditEmptyHint} />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <Card style={{ borderColor: `${GOLD}66`, background: `${NAVY}08` }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <StateChip label={`${auditRows.length} ${t.auditCount}`} color={GOLD} />
                <StateChip label={auditKnown.stale ? t.stale : t.live} color={auditKnown.stale ? "#f59e0b" : "#22c55e"} />
                <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                  /audit · {t.lastLive}: {fmtTs(auditKnown.at)}
                </span>
              </div>
              <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", lineHeight: 1.6, margin: "8px 0 0", fontFamily: ff(lang) }}>
                {t.auditSystemNote}
              </p>
            </Card>
            {auditRows.map((entry) => (
              <Card key={entry.id}>
                <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                  <SectionLabel lang={lang}>{entry.id}</SectionLabel>
                  <StateChip
                    label={entry.category}
                    color={CATEGORY_COLORS[entry.category] ?? "var(--muted-foreground)"}
                  />
                  <span style={{ marginInlineStart: "auto", fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {entry.at}
                  </span>
                </div>
                <p style={{ fontSize: "0.78rem", fontFamily: "var(--font-mono)", color: "var(--foreground)", margin: "8px 0 0" }}>
                  {entry.action}
                </p>
                <div style={{ marginTop: 6, display: "flex", gap: 14, flexWrap: "wrap", fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                  <span>{t.actor}: <b style={{ color: "var(--foreground)" }}>{entry.actor}</b></span>
                  <span>{t.detail}: {entry.detail}</span>
                </div>
                {entry.refusal && (
                  <details style={{ marginTop: 8, fontSize: "0.72rem", fontFamily: ff(lang) }}>
                    <summary style={{ cursor: "pointer", color: "var(--muted-foreground)" }}>
                      {t.refusalExpander}
                    </summary>
                    <div style={{ marginTop: 6, display: "flex", flexDirection: "column", gap: 4, paddingInlineStart: 8 }}>
                      {entry.refusal.code && (
                        <div><strong>{t.refusalCode}:</strong> <code>{entry.refusal.code}</code></div>
                      )}
                      {entry.refusal.reason && (
                        <div><strong>{t.refusalReason}:</strong> {entry.refusal.reason}</div>
                      )}
                      {(entry.refusal.detail || entry.refusal.message) && (
                        <div><strong>{t.refusalMessage}:</strong> {entry.refusal.detail || entry.refusal.message}</div>
                      )}
                      {entry.refusal.fields && Object.keys(entry.refusal.fields).length > 0 && (
                        <div>
                          <strong>{t.refusalFields}:</strong>
                          <div style={{ marginTop: 2, display: "flex", flexWrap: "wrap", gap: 4 }}>
                            {Object.entries(entry.refusal.fields).map(([k, v]) => (
                              <code key={k} style={{ padding: "1px 4px", border: "1px solid var(--border)", borderRadius: 4 }}>
                                {k}: {typeof v === "string" ? v : JSON.stringify(v)}
                              </code>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </details>
                )}
              </Card>
            ))}
          </div>
        )
      ) : tab === "vetoes" ? (
        vetoesKnown.source === "loading" ? (
          loadingCard
        ) : vetoesKnown.source !== "live" && !vetoesKnown.stale ? (
          unreachableCard
        ) : vetoRows.length === 0 ? (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <LiveEmpty t={t} hint={t.vetoesEmptyHint} />
            <Card>
              <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", margin: 0, fontFamily: ff(lang), lineHeight: 1.6 }}>
                {t.vetoesSharedNote}
              </p>
            </Card>
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <Card>
              <SourceLine lang={lang} t={t} endpoint="/risk/vetoes?limit=50" source={vetoesKnown.source} stale={vetoesKnown.stale} at={vetoesKnown.at} error={vetoesKnown.error} />
              <p style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang), lineHeight: 1.6 }}>
                {t.vetoesSharedNote}
              </p>
            </Card>
            {vetoRows.map((v) => (
              <Card key={v.id}>
                <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                  <SectionLabel lang={lang}>{v.id}</SectionLabel>
                  <StateChip label={v.rule} color="#ef4444" />
                  <StateChip label={v.severity} color={v.severity === "critical" ? "#ef4444" : "#f59e0b"} />
                  <span style={{ marginInlineStart: "auto", fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                    {v.at}
                  </span>
                </div>
                <p style={{ fontSize: "0.78rem", color: "var(--foreground)", fontFamily: ff(lang), margin: "8px 0 0" }}>
                  {v.reason}
                </p>
                <p style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", margin: "6px 0 0" }}>
                  {v.blockedAction}
                  {v.strategyId ? ` · ${v.strategyId}` : ""}
                </p>
              </Card>
            ))}
          </div>
        )
      ) : tab === "gates" ? (
        gatesKnown.source === "loading" ? (
          loadingCard
        ) : gatesKnown.source !== "live" && !gatesKnown.stale ? (
          unreachableCard
        ) : gateRows.length === 0 ? (
          <LiveEmpty t={t} hint={t.gatesEmptyHint} />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            {gateRows.map((row) => {
              const failing = Object.entries(row.gates)
                .filter(([, ok]) => !ok)
                .map(([name]) => name);
              const verdict = row.passed === true ? "passed" : row.passed === false ? "failed" : "pending";
              return (
                <Card key={row.strategy_id}>
                  <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                    <SectionLabel lang={lang}>{row.strategy_id}</SectionLabel>
                    <StateChip
                      label={row.stage ?? "—"}
                      color={STAGE_COLORS[row.stage ?? ""] ?? "var(--muted-foreground)"}
                    />
                    <StateChip label={GATE_LABEL[verdict]?.[rtl ? 1 : 0] ?? verdict} color={GATE_COLORS[verdict]} />
                    <span style={{ marginInlineStart: "auto", fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", display: "flex", gap: 12, flexWrap: "wrap" }}>
                      <span>{t.samples}: <b style={{ color: "var(--foreground)" }}>{row.samples ?? "—"}</b></span>
                      <span>{t.expected}: <b style={{ color: "var(--foreground)" }}>{row.expected_value ?? "—"}</b></span>
                    </span>
                  </div>
                  {row.passed === false && failing.length > 0 && (
                    <p style={{ fontSize: "0.74rem", color: "#ef4444", fontFamily: ff(lang), margin: "8px 0 0" }}>
                      {t.failing}: {failing.join(", ")}
                    </p>
                  )}
                </Card>
              );
            })}
          </div>
        )
      ) : tab === "promotions" ? (
        promosKnown.source === "loading" ? (
          loadingCard
        ) : promosKnown.source !== "live" && !promosKnown.stale ? (
          unreachableCard
        ) : !promoData || (promoData.timeline.length === 0 && Object.keys(promoData.by_stage).length === 0) ? (
          <LiveEmpty t={t} hint={t.promosEmptyHint} />
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <Card>
              <SectionLabel lang={lang}>{t.byStage}</SectionLabel>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
                {Object.entries(promoData.by_stage).map(([stage, n]) => (
                  <StateChip
                    key={stage}
                    label={`${stage} · ${n}`}
                    color={STAGE_COLORS[stage] ?? "var(--muted-foreground)"}
                  />
                ))}
              </div>
            </Card>
            {promoData.timeline.map((e) => (
              <Card key={e.strategy_id}>
                <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                  <SectionLabel lang={lang}>{e.strategy_id}</SectionLabel>
                  <StateChip label={e.stage} color={STAGE_COLORS[e.stage] ?? "var(--muted-foreground)"} />
                </div>
                <div style={{ marginTop: 6, display: "flex", flexDirection: "column", gap: 2 }}>
                  {e.events.length === 0 ? (
                    <span style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                      {t.noEvents}
                    </span>
                  ) : (
                    e.events.map((ev, i) => (
                      <span key={i} style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: i === e.events.length - 1 ? "var(--foreground)" : "var(--muted-foreground)" }}>
                        › {ev.kind}#{ev.value}
                      </span>
                    ))
                  )}
                </div>
              </Card>
            ))}
          </div>
        )
      ) : (
        /* monitoring */
        <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          <Card style={{ borderColor: `${GOLD}55` }}>
            <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: 0, fontFamily: ff(lang), lineHeight: 1.6 }}>
              {t.monitoringHint}
            </p>
          </Card>
          {(
            [
              [t.driftTitle, "/monitoring/drift", driftKnown, (d: DriftStatusView | null) => d ? `${d.watched} watched · ${d.alerts} alerts · ${d.quarantine_proposals?.length ?? 0} quarantine proposals` : ""],
              [t.qualityTitle, "/monitoring/quality", qualityKnown, (q: QualityStatusView | null) => q ? `${q.status} · ${Object.keys(q.areas ?? {}).length} areas` : ""],
              [t.reviewTitle, "/monitoring/review", reviewKnown, (r: ReviewQueueView | null) => r ? `${r.count} items · ${r.promotion_candidates} promotion candidates · ${r.quarantine_proposals} quarantine proposals` : ""],
            ] as const
          ).map(([title, endpoint, known, summarize]) => {
            const data = known.data as DriftStatusView | QualityStatusView | ReviewQueueView | null;
            const empty =
              known.source === "live" &&
              data !== null &&
              ((title === t.driftTitle && (data as DriftStatusView).watched === 0 && (data as DriftStatusView).alerts === 0) ||
                (title === t.qualityTitle && Object.keys((data as QualityStatusView).areas ?? {}).length === 0) ||
                (title === t.reviewTitle && (data as ReviewQueueView).count === 0));
            return (
              <Card key={endpoint}>
                <SectionLabel lang={lang}>{title}</SectionLabel>
                <div style={{ marginTop: 6 }}>
                  <SourceLine lang={lang} t={t} endpoint={endpoint} source={known.source} stale={known.stale} at={known.at} error={known.error} />
                </div>
                {known.source === "loading" ? (
                  <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang) }}>{t.loading}</p>
                ) : known.source !== "live" && !known.stale ? (
                  <p style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", margin: "8px 0 0", fontFamily: ff(lang) }}>{t.requestsUnreachableHint}</p>
                ) : empty ? (
                  <p style={{ fontSize: "0.76rem", color: GOLD, margin: "8px 0 0", fontFamily: ff(lang) }}>
                    {t.liveEmpty} — {t.liveEmptyHint}
                  </p>
                ) : (
                  <p style={{ fontSize: "0.76rem", color: "var(--foreground)", margin: "8px 0 0", fontFamily: "var(--font-mono)" }}>
                    {/* eslint-disable-next-line @typescript-eslint/no-explicit-any */}
                    {summarize(data as any)}
                  </p>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
