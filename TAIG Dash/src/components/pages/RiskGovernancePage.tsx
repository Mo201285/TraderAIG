import { useState } from "react";
import type {
  AccountRiskProfileView,
  AccountRow,
  Language,
} from "../../types";
import {
  Btn,
  Card,
  PageHeader,
  SectionLabel,
  StateChip,
  StatusBadge,
  Tab,
  ff,
  isRtl,
} from "../ui/shared";
import { EmptyState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";

// Unified risk / governance / execution telemetry / health / ops
// (approved prototype, 2026-12-17; telemetry tab prepared
// 2026-12-18): حدود الحساب | الفيتو | الحوكمة والقرارات |
// قياس التنفيذ | صحة الجهاز والخدمات. This page is the section landing over the existing Risk
// Center, Governance Center, System Health and Live Ops surfaces,
// which stay behind it unchanged. Every indicator appears exactly
// once, read live from its named source; a source that cannot be
// read is named unavailable, never shown as a silent zero, and
// account figures are per account, never combined. Read-only:
// nothing here grants consent, toggles Algo Trading, approves a
// change, promotes, clears, or trades -- learning proposes,
// governance alone decides, and the cloud never governs.

type TabId = "limits" | "veto" | "governance" | "execution" | "health";

interface AccountBundle {
  accounts: AccountRow[];
  policies: Record<string, AccountRiskProfileView | null>;
}

const UI = {
  ar: {
    title: "المخاطر والحوكمة — سطح موحّد",
    subtitle:
      "حدود الحساب والفيتو والحوكمة والقرارات وقياس التنفيذ وصحة الجهاز والخدمات في مكان واحد. كل مؤشر مرة واحدة ومن مصدره المسمّى، وغير المتاح مسمّى بسببه — لا أصفار صامتة ولا جمع بين الحسابات.",
    tabs: {
      limits: "حدود الحساب",
      veto: "الفيتو",
      governance: "الحوكمة والقرارات",
      execution: "قياس التنفيذ",
      health: "صحة الجهاز والخدمات",
    },
    loading: "جارٍ قراءة المصادر…",
    unavailable: "غير متاح",
    source: "المصدر",
    openSurface: "افتح السطح الكامل",
    perTrade: "مخاطرة الصفقة",
    dailyLoss: "حد الخسارة اليومي",
    maxDrawdown: "التراجع الأقصى",
    maxPositions: "أقصى مراكز مفتوحة",
    requireStop: "وقف خسارة إلزامي",
    onePosition: "مركز واحد فقط",
    yes: "نعم",
    no: "لا",
    policyUnavailable:
      "سياسة مخاطر هذا الحساب غير متاحة (/accounts/{id}/risk-policy)",
    consumptionUnavailable:
      "استهلاك الحد لكل حساب غير متاح: لا مصدر حي في واجهة الموقع لحقوق الملكية والخسارة اليومية لكل حساب منفصلاً، فلا يُعرض رقم مجمّع",
    accountsUnavailable: "قائمة الحسابات غير متاحة (/accounts)",
    accountsEmpty: "لا حسابات مسجلة بعد",
    accountsEmptyHint:
      "اربط حساباً من حساباتي ← ربط حساب جديد؛ حدوده تظهر هنا بعد الربط.",
    haltTitle: "إيقاف الحد والمسابقة",
    haltUnavailable: "حالة المسابقة/الإيقاف غير متاحة (/challenge/status)",
    canOpen: "فتح مراكز جديدة",
    allowed: "مسموح",
    refused: "مرفوض",
    program: "البرنامج",
    refusalReason: "سبب الرفض",
    headroom: "هامش حدود المسابقة",
    headroomUnavailable:
      "هامش حدود المسابقة غير متاح في المصدر الحالي (/challenge/status)",
    nominalCapTitle: "الحد الاسمي المؤسسي",
    nominalCapNote:
      "محسوب ومسجل فقط، غير مفروض قسراً — قرار الفرض لم يُتخذ بعد.",
    nominalCapUnavailable: "لوحة التخصيص غير متاحة (/allocation/board)",
    explicitCaps: "حدود صريحة مسجلة",
    gatesTitle: "بوابات ما قبل التنفيذ",
    gatesUnavailable: "بوابات المخاطر غير متاحة (/risk/policy/limits)",
    enforced: "مفروضة",
    notEnforced: "غير مفروضة",
    vetoDigestTitle: "ملخص الفيتو (نافذة حيّة)",
    vetoWindow: "فيتو في النافذة",
    vetoUnavailable: "سجل الفيتو غير متاح (/risk/vetoes)",
    recentVetoes: "أحدث قرارات الفيتو",
    noVetoes: "لا فيتو في النافذة الحية",
    identityTitle: "بوابة هوية MT5",
    identityNote:
      "كل دورة مزامنة تعيد قراءة هوية الطرفية؛ عدم التطابق يعزل الاستيعاب باسم MT5_IDENTITY_QUARANTINE.",
    identitySeen: "عزل هوية ظاهر في نافذة الفيتو",
    identityNone: "لا عزل هوية في نافذة الفيتو الحية",
    unverifiedTitle: "حسابات غير متحقق منها",
    unverifiedNote:
      "الحساب غير المتحقق منه محظور من الموافقة الحية ومن بدء العامل حتى يتحقق الجهاز.",
    unverifiedNone: "لا حسابات غير متحقق منها",
    verificationUnknown: "حالة التحقق غير معروفة (سجل قديم)",
    algoTitle: "زر Algo Trading",
    algoNote:
      "يدوي دائماً بيد محمد في الطرفية؛ لا يُبدَّل من الموقع ولا من السحابة، وحالته الحية غير متاحة في واجهة الموقع.",
    breachesTitle: "تجاوزات حدود مسجلة",
    breachesNone: "لا تجاوزات مسجلة في حالة المخاطر الحية",
    breachesUnavailable: "حالة المخاطر غير متاحة (/risk/state)",
    allocatorTitle: "المخصّص الظلّي المؤسسي",
    allocatorNote:
      "اقتراح فقط؛ لا سلطة تخصيص مقيدة مفعّلة، والتشغيل المجدول الأحد 09:00.",
    allocatorUnavailable: "قرارات بوابة التخصيص غير متاحة (/allocation/board)",
    allocatorEmpty: "لا قرارات بوابة تخصيص مسجلة بعد",
    agenticTitle: "فرق الوكلاء (ظل)",
    agenticUnavailable:
      "سطح فرق الوكلاء غير متاح هنا (/ops/agentic/shadow) — بياناته على الجهاز والسحابة لا تحكم",
    waitingQueue: "بانتظار قرار المالك",
    messages: "رسالة مسجلة",
    consentTitle: "الموافقة الحية لكل حساب",
    consentNote:
      "الموافقة قرار محمد وحده لكل حساب منفصلاً؛ الربط وحده مراقبة فقط ولا يمنح تنفيذاً.",
    authorized: "مفوّض حياً",
    notAuthorized: "غير مفوّض",
    consentUnknown: "حالة التفويض غير متاحة في سجل الحساب",
    changesTitle: "طلبات تغيير بانتظار القرار",
    changesUnavailable: "طلبات التغيير غير متاحة (/governance/change-requests)",
    changesEmpty: "لا طلبات تغيير معلقة",
    auditTitle: "سجل التصاريح والإلغاءات والقرارات",
    auditUnavailable: "سجل التدقيق غير متاح (/audit)",
    auditEmpty: "لا إدخالات تدقيق بعد",
    healthTitle: "مكونات الصحة",
    healthUnavailable: "تقرير صحة النظام غير متاح (/system/health)",
    overall: "الحالة العامة",
    byDesignOff: "معطّل بالتصميم على هذا النشر",
    launchTitle: "بوابة الإطلاق",
    launchUnavailable: "جاهزية الإطلاق غير متاحة (/system/launch-readiness)",
    launchReady: "جاهز",
    launchBlocked: "محظور",
    blocking: "عوائق مسماة",
    opsTitle: "أحداث العمليات الحية",
    opsUnavailable: "أحداث العمليات غير متاحة (/ops/events)",
    opsEmpty: "لا أحداث عمليات بعد",
    autonomousTitle: "العمليات الذاتية",
    autonomousUnavailable: "حالة العمليات الذاتية غير متاحة (/ops/autonomous/status)",
    running: "تعمل",
    stopped: "متوقفة",
    cycles: "دورة",
    resourceTitle: "حارس موارد الجهاز",
    resourceUnavailable:
      "عتبة حارس الموارد غير متاحة هنا (/ops/agentic/shadow) — قياس الذاكرة الحرة على الجهاز",
    minFree: "حد الذاكرة الحرة الأدنى قبل التأجيل",
    scheduledTitle: "مهام الأحد والنسخ الاحتياطي ولقطة السجل",
    scheduledUnavailable:
      "لا مصدر في واجهة الموقع لمهام الأحد المجدولة أو النسخ الاحتياطي أو حداثة لقطة السجل؛ تُتحقق من الجهاز والسحابة مباشرة ولا تُعرض هنا كحالة مخترعة",
    telemetryTitle: "قياس تنفيذ Spread وSlippage وFill",
    telemetryNote:
      "قياس فقط لكل حساب باسمه المستعار؛ لا جمع بين الحسابات ولا تغيير تنفيذ أو خطر أو تصريح أو موافقة.",
    telemetryDisabled:
      "قياس التنفيذ مغلق بالعلم على هذا النشر؛ المخزن لا يُقرأ ولا تُعرض أصفار كأنها قياس.",
    telemetryUnavailable:
      "سطح قياس التنفيذ غير متاح (/ops/execution-telemetry)",
    telemetryEmpty: "لا قياسات تنفيذ مسجلة بعد",
    telemetryEmptyHint:
      "تظهر القياسات هنا بعد تفعيل العلم وتوصيل كاتب القياس؛ التفعيل والتوصيل قراران منفصلان.",
    telemetryAttempts: "محاولات في النافذة",
    telemetryLatest: "أحدث قياس",
    telemetryAvgSpread: "متوسط الانتشار",
    telemetryAvgSlippage: "متوسط الانزلاق مقابل اللمس",
    telemetryAvgFill: "متوسط نسبة الملء",
    telemetryAvgAckLatency: "متوسط زمن الإرسال←الإقرار",
    telemetrySample: "عينة",
    telemetryMetricUnavailable: "غير قابل للقياس في النافذة",
    telemetryUnmeasurable: "فجوات مسماة",
    telemetryNoUnmeasurable: "لا فجوات مسماة في النافذة",
    telemetryRecent: "أحدث المحاولات",
    boundaryTitle: "حد الحوكمة",
    boundary:
      "التعلّم يقترح والحوكمة وحدها تقرّر. السحابة تعرض وتدير فقط ولا تحكم أبداً؛ قرارات الحوكمة على الجهاز، والموافقة الحية وزر Algo Trading بيد محمد وحده.",
  },
  en: {
    title: "Risk & Governance — Unified Surface",
    subtitle:
      "Account limits, vetoes, governance and decisions, execution telemetry, and device/service health in one place. Every indicator once, from its named source; unavailable is named — no silent zeros, no combining accounts.",
    tabs: {
      limits: "Account Limits",
      veto: "Veto",
      governance: "Governance & Decisions",
      execution: "Execution Telemetry",
      health: "Device & Service Health",
    },
    loading: "Reading sources…",
    unavailable: "Unavailable",
    source: "Source",
    openSurface: "Open full surface",
    perTrade: "Risk per trade",
    dailyLoss: "Daily loss limit",
    maxDrawdown: "Max drawdown",
    maxPositions: "Max open positions",
    requireStop: "Stop loss required",
    onePosition: "One position only",
    yes: "Yes",
    no: "No",
    policyUnavailable:
      "this account's risk policy is unavailable (/accounts/{id}/risk-policy)",
    consumptionUnavailable:
      "per-account limit consumption is unavailable: the site API has no live per-account equity/daily-loss source, so no combined figure is shown",
    accountsUnavailable: "account list unavailable (/accounts)",
    accountsEmpty: "No accounts registered yet",
    accountsEmptyHint:
      "Link an account from My Accounts ← Link a new account; its limits appear here after linking.",
    haltTitle: "Limit halt & competition",
    haltUnavailable: "competition/halt status unavailable (/challenge/status)",
    canOpen: "Opening new positions",
    allowed: "Allowed",
    refused: "Refused",
    program: "Program",
    refusalReason: "Refusal reason",
    headroom: "Competition limit headroom",
    headroomUnavailable:
      "competition limit headroom is unavailable in the current source (/challenge/status)",
    nominalCapTitle: "Institutional nominal cap",
    nominalCapNote:
      "Computed and recorded only, not enforced — the enforcement decision is still open.",
    nominalCapUnavailable: "allocation board unavailable (/allocation/board)",
    explicitCaps: "explicit caps recorded",
    gatesTitle: "Pre-execution gates",
    gatesUnavailable: "risk gates unavailable (/risk/policy/limits)",
    enforced: "Enforced",
    notEnforced: "Not enforced",
    vetoDigestTitle: "Veto digest (live window)",
    vetoWindow: "vetoes in window",
    vetoUnavailable: "veto register unavailable (/risk/vetoes)",
    recentVetoes: "Most recent vetoes",
    noVetoes: "No vetoes in the live window",
    identityTitle: "MT5 identity gate",
    identityNote:
      "Every sync cycle re-reads terminal identity; a mismatch quarantines ingestion as MT5_IDENTITY_QUARANTINE.",
    identitySeen: "identity quarantine present in the veto window",
    identityNone: "no identity quarantine in the live veto window",
    unverifiedTitle: "Unverified accounts",
    unverifiedNote:
      "An unverified account is blocked from live consent and worker start until the device verifies it.",
    unverifiedNone: "No unverified accounts",
    verificationUnknown: "verification state unknown (legacy row)",
    algoTitle: "Algo Trading toggle",
    algoNote:
      "Manual forever, by Mohamed in the terminal; never toggled from the site or cloud, and its live state is unavailable in the site API.",
    breachesTitle: "Recorded limit breaches",
    breachesNone: "No breaches recorded in the live risk state",
    breachesUnavailable: "risk state unavailable (/risk/state)",
    allocatorTitle: "Institutional shadow allocator",
    allocatorNote:
      "Propose-only; no bounded allocation authority is active. Scheduled Sundays 09:00.",
    allocatorUnavailable: "allocation gate decisions unavailable (/allocation/board)",
    allocatorEmpty: "No allocation gate decisions recorded yet",
    agenticTitle: "Agentic teams (shadow)",
    agenticUnavailable:
      "agentic surface unavailable here (/ops/agentic/shadow) — its data lives on the device and the cloud never governs",
    waitingQueue: "waiting on the owner",
    messages: "messages recorded",
    consentTitle: "Live consent per account",
    consentNote:
      "Consent is Mohamed's decision alone, per account; linking alone is monitoring-only and grants no execution.",
    authorized: "Live-authorized",
    notAuthorized: "Not authorized",
    consentUnknown: "authorization state unavailable in the account row",
    changesTitle: "Change requests awaiting decision",
    changesUnavailable: "change requests unavailable (/governance/change-requests)",
    changesEmpty: "No pending change requests",
    auditTitle: "Clearances, revocations & decisions register",
    auditUnavailable: "audit register unavailable (/audit)",
    auditEmpty: "No audit entries yet",
    healthTitle: "Health components",
    healthUnavailable: "system health report unavailable (/system/health)",
    overall: "Overall",
    byDesignOff: "by-design-off on this deployment",
    launchTitle: "Launch gate",
    launchUnavailable: "launch readiness unavailable (/system/launch-readiness)",
    launchReady: "Ready",
    launchBlocked: "Blocked",
    blocking: "named blockers",
    opsTitle: "Live operations events",
    opsUnavailable: "operations events unavailable (/ops/events)",
    opsEmpty: "No operations events yet",
    autonomousTitle: "Autonomous operations",
    autonomousUnavailable: "autonomous ops status unavailable (/ops/autonomous/status)",
    running: "Running",
    stopped: "Stopped",
    cycles: "cycles",
    resourceTitle: "Device resource guard",
    resourceUnavailable:
      "resource-guard threshold unavailable here (/ops/agentic/shadow) — free-RAM measurement lives on the device",
    minFree: "minimum free RAM before deferral",
    scheduledTitle: "Sunday tasks, backup & register snapshot",
    scheduledUnavailable:
      "the site API has no source for scheduled Sunday tasks, backup, or register-snapshot freshness; they are verified on device/cloud directly, never shown here as invented state",
    telemetryTitle: "Spread, Slippage & Fill Telemetry",
    telemetryNote:
      "Measurement only, per account alias; never combined across accounts and no execution, risk, clearance or consent change.",
    telemetryDisabled:
      "Execution telemetry is flag-off on this deployment; the store is not read and no zeros are shown as measurement.",
    telemetryUnavailable:
      "execution telemetry surface unavailable (/ops/execution-telemetry)",
    telemetryEmpty: "No execution measurements recorded yet",
    telemetryEmptyHint:
      "Measurements appear here after flag activation and writer wiring; activation and wiring are separate decisions.",
    telemetryAttempts: "attempts in window",
    telemetryLatest: "latest measurement",
    telemetryAvgSpread: "mean spread",
    telemetryAvgSlippage: "mean slippage vs touch",
    telemetryAvgFill: "mean fill ratio",
    telemetryAvgAckLatency: "mean submit→ack latency",
    telemetrySample: "sample",
    telemetryMetricUnavailable: "unmeasurable in window",
    telemetryUnmeasurable: "named gaps",
    telemetryNoUnmeasurable: "no named gaps in window",
    telemetryRecent: "recent attempts",
    boundaryTitle: "Governance boundary",
    boundary:
      "Learning proposes, governance alone decides. The cloud displays and manages only and never governs; governance decisions happen on the device, and live consent plus the Algo Trading toggle are Mohamed's alone.",
  },
} as const;

function pct(v: number | undefined): string {
  if (v === undefined || !Number.isFinite(v)) return "—";
  return `${(v * 100).toFixed(v * 100 < 10 ? 1 : 0)}%`;
}

export default function RiskGovernancePage({
  lang,
  onNavigate,
}: {
  lang: Language;
  onNavigate?: (page: string) => void;
}) {
  const rtl = isRtl(lang);
  const t = UI[rtl ? "ar" : "en"];
  const [tab, setTab] = useState<TabId>("limits");

  const bundle = useData<AccountBundle>(async () => {
    const env = await api.getAccounts();
    if (env.source !== "live") {
      return {
        ok: false,
        data: { accounts: [], policies: {} },
        source: "mock" as const,
        error: env.error,
      };
    }
    const entries = await Promise.all(
      env.data.map(async (a) => {
        if (a.riskPolicy) return [a.account_id, a.riskPolicy] as const;
        const p = await api.getAccountRiskPolicy(a.account_id);
        return [a.account_id, p.source === "live" ? p.data : null] as const;
      }),
    );
    return {
      ok: true,
      data: { accounts: env.data, policies: Object.fromEntries(entries) },
      source: "live" as const,
    };
  }, 0);
  const limits = useData(() => api.getRiskLimits(), 0);
  const riskState = useData(() => api.getRiskState(), 0);
  const vetoes = useData(() => api.getVetoes(), 0);
  const challenge = useData(() => api.getChallengeStatus(), 0);
  const allocation = useData(() => api.getAllocationBoard(), 0);
  const changes = useData(() => api.getChangeRequests(), 0);
  const audit = useData(() => api.getAudit(), 0);
  const agentic = useData(() => api.getAgenticShadow(), 0);
  const health = useData(() => api.getSystemHealth(), 0);
  const launch = useData(() => api.getLaunchReadiness(), 0);
  const ops = useData(() => api.getOpsEvents(0), 0);
  const autonomous = useData(() => api.getAutonomousOpsStatus(), 0);
  const telemetry = useData(() => api.getExecutionTelemetry(), 0);

  const accounts = bundle.source === "live" ? bundle.data?.accounts ?? [] : null;
  const policies = bundle.data?.policies ?? {};
  const limitsLive = limits.source === "live" ? limits.data : null;
  const riskLive = riskState.source === "live" ? riskState.data : null;
  const vetoLive = vetoes.source === "live" ? vetoes.data : null;
  const challengeLive = challenge.source === "live" ? challenge.data : null;
  const allocationLive = allocation.source === "live" ? allocation.data : null;
  const changesLive = changes.source === "live" ? changes.data : null;
  const auditLive = audit.source === "live" ? audit.data : null;
  const agenticLive = agentic.source === "live" ? agentic.data : null;
  const healthLive = health.source === "live" ? health.data : null;
  const launchLive = launch.source === "live" ? launch.data : null;
  const opsLive = ops.source === "live" ? ops.data : null;
  const autonomousLive = autonomous.source === "live" ? autonomous.data : null;
  const telemetryLive = telemetry.source === "live" ? telemetry.data : null;
  const anyLoading = [
    bundle, limits, riskState, vetoes, challenge, allocation, changes,
    audit, agentic, health, launch, ops, autonomous, telemetry,
  ].some((s) => s.source === "loading");

  const accountName = (a: AccountRow) =>
    a.display_name || a.venue_login || a.account_id;
  const unverified = (accounts ?? []).filter(
    (a) => a.verification?.status === "stored_unverified",
  );
  const verificationUnknown = (accounts ?? []).filter(
    (a) => !a.verification?.status,
  );
  const pendingChanges = (changesLive ?? []).filter(
    (c) => c.status === "pending",
  );
  const identityVetoes = (vetoLive ?? []).filter((v) =>
    `${v.rule} ${v.reason}`.toLowerCase().includes("identity"),
  );
  const headroomDims = challengeLive?.headroom?.dimensions ?? null;

  const sourceLine = (src: string) => (
    <div
      style={{
        fontSize: "0.68rem",
        color: "var(--muted-foreground)",
        fontFamily: "var(--font-mono)",
        marginTop: 8,
      }}
    >
      {t.source}: {src}
    </div>
  );
  const unavailableCard = (title: string, reason: string, src: string) => (
    <Card>
      <SectionLabel lang={lang}>{title}</SectionLabel>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <StateChip label={t.unavailable} color="#f59e0b" />
        <span style={{ fontSize: "0.8rem", fontFamily: ff(lang) }}>{reason}</span>
      </div>
      {sourceLine(src)}
    </Card>
  );
  const kv = (k: string, v: string) => (
    <div
      key={k}
      style={{
        display: "flex",
        justifyContent: "space-between",
        gap: 12,
        padding: "5px 0",
        borderBottom: "1px solid var(--border)",
        fontSize: "0.8rem",
        fontFamily: ff(lang),
      }}
    >
      <span style={{ color: "var(--muted-foreground)" }}>{k}</span>
      <span style={{ fontFamily: "var(--font-mono)" }}>{v}</span>
    </div>
  );
  const openBtn = (page: string) =>
    onNavigate ? (
      <Btn variant="ghost" onClick={() => onNavigate(page)}>
        {t.openSurface}
      </Btn>
    ) : null;

  const telemetryMetric = (
    account: NonNullable<typeof telemetryLive>["accounts"][number],
    name: string,
    digits = 2,
    suffix = "",
  ) => {
    const metric = account.metrics[name];
    return metric
      ? `${metric.mean.toFixed(digits)}${suffix} · ${t.telemetrySample} ${metric.sample_count}`
      : t.telemetryMetricUnavailable;
  };
  const telemetryValue = (
    value: number | undefined,
    digits = 2,
    suffix = "",
  ) => (value === undefined ? "—" : `${value.toFixed(digits)}${suffix}`);
  return (
    <div style={{ fontFamily: ff(lang) }}>
      <PageHeader
        title={t.title}
        subtitle={t.subtitle}
        lang={lang}
        actions={<StatusBadge status="monitoring_only" lang={lang} />}
      />
      <Tab
        lang={lang}
        active={tab}
        onChange={(id) => setTab(id as TabId)}
        tabs={(Object.keys(t.tabs) as TabId[]).map((id) => ({
          id,
          label: t.tabs[id],
        }))}
      />
      {anyLoading && <LoadingState label={t.loading} lang={lang} />}

      {tab === "limits" && (
        <div style={{ display: "grid", gap: 14 }}>
          {accounts === null ? (
            unavailableCard(t.tabs.limits, t.accountsUnavailable, "/accounts")
          ) : accounts.length === 0 ? (
            <EmptyState title={t.accountsEmpty} hint={t.accountsEmptyHint} lang={lang} />
          ) : (
            accounts.map((a) => {
              const policy = policies[a.account_id]?.policy ?? null;
              return (
                <Card key={a.account_id}>
                  <SectionLabel lang={lang}>{accountName(a)}</SectionLabel>
                  {policy ? (
                    <div>
                      {kv(t.perTrade, pct(policy.max_risk_per_trade))}
                      {kv(t.dailyLoss, pct(policy.max_daily_loss))}
                      {kv(t.maxDrawdown, pct(policy.max_drawdown))}
                      {kv(t.maxPositions, String(policy.max_open_positions))}
                      {kv(t.requireStop, policy.require_stop_loss ? t.yes : t.no)}
                      {kv(t.onePosition, policy.one_position_only ? t.yes : t.no)}
                    </div>
                  ) : (
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                      <StateChip label={t.unavailable} color="#f59e0b" />
                      <span style={{ fontSize: "0.8rem" }}>{t.policyUnavailable}</span>
                    </div>
                  )}
                  <p style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", margin: "10px 0 0" }}>
                    {t.consumptionUnavailable}
                  </p>
                  {sourceLine("/accounts + /accounts/{id}/risk-policy")}
                </Card>
              );
            })
          )}

          {challengeLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.haltTitle}</SectionLabel>
              {kv(t.program, challengeLive.program ?? "—")}
              {kv(
                t.canOpen,
                challengeLive.can_open_new_position === undefined
                  ? "—"
                  : challengeLive.can_open_new_position
                    ? t.allowed
                    : t.refused,
              )}
              {(challengeLive.refusal_reason || challengeLive.reason) &&
                kv(
                  t.refusalReason,
                  challengeLive.refusal_reason ?? challengeLive.reason ?? "—",
                )}
              {headroomDims && Object.keys(headroomDims).length > 0 ? (
                <div style={{ marginTop: 8 }}>
                  <SectionLabel lang={lang}>{t.headroom}</SectionLabel>
                  {Object.entries(headroomDims).map(([name, d]) =>
                    kv(
                      name,
                      [
                        d.used !== undefined ? `used ${d.used}` : null,
                        d.limit !== undefined ? `limit ${d.limit}` : null,
                        d.remaining !== undefined
                          ? `remaining ${d.remaining}`
                          : null,
                      ]
                        .filter(Boolean)
                        .join(" · ") || "—",
                    ),
                  )}
                </div>
              ) : (
                <p style={{ fontSize: "0.78rem", color: "var(--muted-foreground)" }}>
                  {t.headroomUnavailable}
                </p>
              )}
              {sourceLine("/challenge/status")}
            </Card>
          ) : (
            unavailableCard(t.haltTitle, t.haltUnavailable, "/challenge/status")
          )}

          {allocationLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.nominalCapTitle}</SectionLabel>
              <div style={{ fontSize: "1.4rem", fontFamily: "var(--font-mono)", color: "#c9a227" }}>
                {pct(allocationLive.institutional_default_cap)}
              </div>
              <p style={{ fontSize: "0.78rem", color: "var(--muted-foreground)" }}>
                {t.nominalCapNote} · {Object.keys(allocationLive.explicit_caps ?? {}).length}{" "}
                {t.explicitCaps}
              </p>
              {sourceLine("/allocation/board")}
            </Card>
          ) : (
            unavailableCard(t.nominalCapTitle, t.nominalCapUnavailable, "/allocation/board")
          )}
          <div>{openBtn("risk")}</div>
        </div>
      )}

      {tab === "veto" && (
        <div style={{ display: "grid", gap: 14 }}>
          {limitsLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.gatesTitle}</SectionLabel>
              {limitsLive.gates.map((g) => (
                <div
                  key={g.name}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 12,
                    padding: "6px 0",
                    borderBottom: "1px solid var(--border)",
                    fontSize: "0.8rem",
                    flexWrap: "wrap",
                  }}
                >
                  <span>
                    <span style={{ fontFamily: "var(--font-mono)" }}>{g.name}</span>
                    {g.desc ? (
                      <span style={{ color: "var(--muted-foreground)" }}> — {g.desc}</span>
                    ) : null}
                  </span>
                  <StateChip
                    label={g.enforced ? t.enforced : t.notEnforced}
                    color={g.enforced ? "#22c55e" : "#f59e0b"}
                  />
                </div>
              ))}
              {sourceLine(`/risk/policy/limits · ${limitsLive.policy_source}`)}
            </Card>
          ) : (
            unavailableCard(t.gatesTitle, t.gatesUnavailable, "/risk/policy/limits")
          )}

          {limitsLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.vetoDigestTitle}</SectionLabel>
              <div style={{ fontSize: "1.4rem", fontFamily: "var(--font-mono)", color: "#c9a227" }}>
                {limitsLive.window.vetoes}
                <span style={{ fontSize: "0.78rem", color: "var(--muted-foreground)", marginInlineStart: 8 }}>
                  {t.vetoWindow}
                </span>
              </div>
              {Object.entries(limitsLive.window.failure_counts ?? {}).map(
                ([rule, count]) => kv(rule, String(count)),
              )}
              {sourceLine("/risk/policy/limits")}
            </Card>
          ) : (
            unavailableCard(t.vetoDigestTitle, t.vetoUnavailable, "/risk/policy/limits")
          )}

          {vetoLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.recentVetoes}</SectionLabel>
              {vetoLive.length === 0 ? (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.noVetoes}
                </p>
              ) : (
                vetoLive.slice(0, 8).map((v) => (
                  <div
                    key={v.id}
                    style={{
                      padding: "6px 0",
                      borderBottom: "1px solid var(--border)",
                      fontSize: "0.8rem",
                    }}
                  >
                    <span style={{ fontFamily: "var(--font-mono)" }}>{v.rule}</span>
                    <span style={{ color: "var(--muted-foreground)" }}>
                      {" "}— {v.reason} · {v.at}
                    </span>
                  </div>
                ))
              )}
              {sourceLine("/risk/vetoes?limit=50")}
            </Card>
          ) : (
            unavailableCard(t.recentVetoes, t.vetoUnavailable, "/risk/vetoes?limit=50")
          )}

          <Card>
            <SectionLabel lang={lang}>{t.identityTitle}</SectionLabel>
            <p style={{ fontSize: "0.8rem", margin: "0 0 8px" }}>{t.identityNote}</p>
            <StateChip
              label={
                vetoLive === null
                  ? t.unavailable
                  : identityVetoes.length > 0
                    ? `${t.identitySeen}: ${identityVetoes.length}`
                    : t.identityNone
              }
              color={identityVetoes.length > 0 ? "#ef4444" : "#22c55e"}
            />
            {sourceLine("/risk/vetoes?limit=50")}
          </Card>

          <Card>
            <SectionLabel lang={lang}>{t.unverifiedTitle}</SectionLabel>
            <p style={{ fontSize: "0.8rem", margin: "0 0 8px" }}>{t.unverifiedNote}</p>
            {accounts === null ? (
              <StateChip label={t.unavailable} color="#f59e0b" />
            ) : unverified.length === 0 && verificationUnknown.length === 0 ? (
              <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                {t.unverifiedNone}
              </p>
            ) : (
              <div style={{ display: "grid", gap: 6 }}>
                {unverified.map((a) => (
                  <div key={a.account_id} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <span style={{ fontSize: "0.8rem" }}>{accountName(a)}</span>
                    <StateChip label="stored_unverified" color="#ef4444" />
                  </div>
                ))}
                {verificationUnknown.map((a) => (
                  <div key={a.account_id} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                    <span style={{ fontSize: "0.8rem" }}>{accountName(a)}</span>
                    <StateChip label={t.verificationUnknown} color="#f59e0b" />
                  </div>
                ))}
              </div>
            )}
            {sourceLine("/accounts")}
          </Card>

          {riskLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.breachesTitle}</SectionLabel>
              {riskLive.breaches.length === 0 ? (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.breachesNone}
                </p>
              ) : (
                riskLive.breaches.map((b, i) => (
                  <div key={i} style={{ fontSize: "0.8rem", padding: "4px 0" }}>
                    {b.rule ?? b.reason ?? b.message ?? "—"}
                  </div>
                ))
              )}
              {sourceLine("/risk/state")}
            </Card>
          ) : (
            unavailableCard(t.breachesTitle, t.breachesUnavailable, "/risk/state")
          )}

          <Card>
            <SectionLabel lang={lang}>{t.algoTitle}</SectionLabel>
            <p style={{ fontSize: "0.8rem", margin: 0 }}>{t.algoNote}</p>
            {sourceLine("declared boundary — no site API source")}
          </Card>
          <div>{openBtn("risk")}</div>
        </div>
      )}

      {tab === "governance" && (
        <div style={{ display: "grid", gap: 14 }}>
          {allocationLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.allocatorTitle}</SectionLabel>
              <p style={{ fontSize: "0.8rem", margin: "0 0 8px" }}>{t.allocatorNote}</p>
              {Object.values(allocationLive.live_gate ?? {}).length === 0 ? (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.allocatorEmpty}
                </p>
              ) : (
                Object.values(allocationLive.live_gate).map((d) => (
                  <div
                    key={d.strategy_id}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      gap: 12,
                      padding: "6px 0",
                      borderBottom: "1px solid var(--border)",
                      fontSize: "0.8rem",
                      flexWrap: "wrap",
                    }}
                  >
                    <span style={{ fontFamily: "var(--font-mono)" }}>{d.strategy_id}</span>
                    <span style={{ color: "var(--muted-foreground)" }}>
                      {pct(d.used_fraction)} / {pct(d.cap_fraction)} — {d.reason}
                    </span>
                    <StateChip label={d.ok ? "ok" : t.refused} color={d.ok ? "#22c55e" : "#ef4444"} />
                  </div>
                ))
              )}
              {sourceLine("/allocation/board")}
            </Card>
          ) : (
            unavailableCard(t.allocatorTitle, t.allocatorUnavailable, "/allocation/board")
          )}

          {agenticLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.agenticTitle}</SectionLabel>
              {kv(t.messages, String(agenticLive.messages.length))}
              {kv(t.waitingQueue, String(agenticLive.waiting_queue.length))}
              {agenticLive.teams.map((team) =>
                kv(rtl ? team.name_ar : team.name_en, team.state),
              )}
              {sourceLine("/ops/agentic/shadow")}
            </Card>
          ) : (
            unavailableCard(t.agenticTitle, t.agenticUnavailable, "/ops/agentic/shadow")
          )}

          <Card>
            <SectionLabel lang={lang}>{t.consentTitle}</SectionLabel>
            <p style={{ fontSize: "0.8rem", margin: "0 0 8px" }}>{t.consentNote}</p>
            {accounts === null ? (
              <StateChip label={t.unavailable} color="#f59e0b" />
            ) : accounts.length === 0 ? (
              <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                {t.accountsEmpty}
              </p>
            ) : (
              accounts.map((a) => (
                <div
                  key={a.account_id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 12,
                    padding: "6px 0",
                    borderBottom: "1px solid var(--border)",
                    fontSize: "0.8rem",
                    flexWrap: "wrap",
                  }}
                >
                  <span>{accountName(a)}</span>
                  {a.liveAuthorization ? (
                    <StateChip
                      label={a.liveAuthorization.authorized ? t.authorized : t.notAuthorized}
                      color={a.liveAuthorization.authorized ? "#22c55e" : "#64748b"}
                    />
                  ) : (
                    <StateChip label={t.consentUnknown} color="#f59e0b" />
                  )}
                </div>
              ))
            )}
            {sourceLine("/accounts")}
          </Card>

          {changesLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.changesTitle}</SectionLabel>
              {pendingChanges.length === 0 ? (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.changesEmpty}
                </p>
              ) : (
                pendingChanges.map((c) => (
                  <div key={c.id} style={{ fontSize: "0.8rem", padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
                    <span style={{ fontFamily: "var(--font-mono)" }}>{c.kind}</span>
                    <span style={{ color: "var(--muted-foreground)" }}>
                      {" "}— {c.target} · {c.reason} · {c.createdAt}
                    </span>
                  </div>
                ))
              )}
              {sourceLine("/governance/change-requests")}
            </Card>
          ) : (
            unavailableCard(t.changesTitle, t.changesUnavailable, "/governance/change-requests")
          )}

          {auditLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.auditTitle}</SectionLabel>
              {auditLive.length === 0 ? (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.auditEmpty}
                </p>
              ) : (
                auditLive.slice(0, 10).map((e) => (
                  <div key={e.id} style={{ fontSize: "0.8rem", padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
                    <span style={{ fontFamily: "var(--font-mono)" }}>{e.action}</span>
                    <span style={{ color: "var(--muted-foreground)" }}>
                      {" "}— {e.actor} · {e.detail} · {e.at}
                    </span>
                  </div>
                ))
              )}
              {sourceLine("/audit?limit=100")}
            </Card>
          ) : (
            unavailableCard(t.auditTitle, t.auditUnavailable, "/audit?limit=100")
          )}
          <div>{openBtn("governance")}</div>
        </div>
      )}

      {tab === "execution" && (
        <div style={{ display: "grid", gap: 14 }}>
          {!telemetryLive ? (
            unavailableCard(
              t.telemetryTitle,
              t.telemetryUnavailable,
              "/ops/execution-telemetry",
            )
          ) : !telemetryLive.enabled ? (
            <Card>
              <SectionLabel lang={lang}>{t.telemetryTitle}</SectionLabel>
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <StateChip label={telemetryLive.state} color="#f59e0b" />
                <span style={{ fontSize: "0.8rem", fontFamily: ff(lang) }}>
                  {t.telemetryDisabled}
                </span>
              </div>
              <p style={{ fontSize: "0.78rem", color: "var(--muted-foreground)" }}>
                {t.telemetryNote}
              </p>
              {sourceLine("/ops/execution-telemetry")}
            </Card>
          ) : telemetryLive.accounts.length === 0 ? (
            <EmptyState
              title={t.telemetryEmpty}
              hint={t.telemetryEmptyHint}
              lang={lang}
            />
          ) : (
            telemetryLive.accounts.map((account, index) => (
              <Card key={`${account.account_alias}-${index}`}>
                <SectionLabel lang={lang}>
                  {account.account_alias}
                </SectionLabel>
                <p style={{ fontSize: "0.78rem", color: "var(--muted-foreground)", margin: "0 0 8px" }}>
                  {t.telemetryNote}
                </p>
                {kv(t.telemetryAttempts, String(account.window_attempts))}
                {kv(
                  t.telemetryLatest,
                  new Date(account.latest_recorded_at * 1000)
                    .toISOString()
                    .slice(0, 16)
                    .replace("T", " "),
                )}
                {kv(
                  t.telemetryAvgSpread,
                  telemetryMetric(account, "spread_bps", 2, " bps"),
                )}
                {kv(
                  t.telemetryAvgSlippage,
                  telemetryMetric(
                    account,
                    "slippage_vs_touch_bps",
                    2,
                    " bps",
                  ),
                )}
                {kv(
                  t.telemetryAvgFill,
                  telemetryMetric(account, "fill_ratio", 3),
                )}
                {kv(
                  t.telemetryAvgAckLatency,
                  telemetryMetric(
                    account,
                    "latency_submit_ack_ms",
                    0,
                    " ms",
                  ),
                )}
                <div style={{ marginTop: 10 }}>
                  <SectionLabel lang={lang}>
                    {t.telemetryUnmeasurable}
                  </SectionLabel>
                  {Object.keys(account.unmeasurable_counts).length === 0 ? (
                    <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                      {t.telemetryNoUnmeasurable}
                    </p>
                  ) : (
                    Object.entries(account.unmeasurable_counts).map(
                      ([name, count]) => kv(name, String(count)),
                    )
                  )}
                </div>
                <div style={{ marginTop: 10 }}>
                  <SectionLabel lang={lang}>{t.telemetryRecent}</SectionLabel>
                  {account.recent_attempts.map((attempt, attemptIndex) => (
                    <div
                      key={`${attempt.recorded_at}-${attemptIndex}`}
                      style={{
                        padding: "6px 0",
                        borderBottom: "1px solid var(--border)",
                        fontSize: "0.8rem",
                        fontFamily: ff(lang),
                      }}
                    >
                      <span style={{ fontFamily: "var(--font-mono)" }}>
                        {attempt.symbol} · {attempt.side}
                      </span>
                      <span style={{ color: "var(--muted-foreground)" }}>
                        {" "}— {attempt.strategy_id || "—"} · spread{" "}
                        {telemetryValue(attempt.metrics.spread_bps, 2, " bps")}
                        {" "}· slippage{" "}
                        {telemetryValue(
                          attempt.metrics.slippage_vs_touch_bps,
                          2,
                          " bps",
                        )}
                        {" "}· fill{" "}
                        {telemetryValue(attempt.metrics.fill_ratio, 3)}
                      </span>
                    </div>
                  ))}
                </div>
                {sourceLine("/ops/execution-telemetry")}
              </Card>
            ))
          )}
        </div>
      )}

      {tab === "health" && (
        <div style={{ display: "grid", gap: 14 }}>
          {healthLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.healthTitle}</SectionLabel>
              {kv(t.overall, healthLive.overall)}
              {Object.entries(healthLive.components ?? {}).map(([name, c]) => (
                <div
                  key={name}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 12,
                    padding: "6px 0",
                    borderBottom: "1px solid var(--border)",
                    fontSize: "0.8rem",
                    flexWrap: "wrap",
                  }}
                >
                  <span>
                    <span style={{ fontFamily: "var(--font-mono)" }}>{name}</span>
                    {c.detail ? (
                      <span style={{ color: "var(--muted-foreground)" }}> — {c.detail}</span>
                    ) : null}
                    {c.mode === "by-design-off" ? (
                      <span style={{ color: "var(--muted-foreground)" }}> ({t.byDesignOff})</span>
                    ) : null}
                  </span>
                  <StateChip label={c.status} color={c.ok ? "#22c55e" : "#ef4444"} />
                </div>
              ))}
              {sourceLine(`/system/health · ${healthLive.generated_at}`)}
            </Card>
          ) : (
            unavailableCard(t.healthTitle, t.healthUnavailable, "/system/health")
          )}

          {launchLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.launchTitle}</SectionLabel>
              <StateChip
                label={launchLive.ready ? t.launchReady : t.launchBlocked}
                color={launchLive.ready ? "#22c55e" : "#f59e0b"}
              />
              {launchLive.blocking.length > 0 && (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.blocking}: {launchLive.blocking.join(" · ")}
                </p>
              )}
              {sourceLine("/system/launch-readiness")}
            </Card>
          ) : (
            unavailableCard(t.launchTitle, t.launchUnavailable, "/system/launch-readiness")
          )}

          {agenticLive?.resource_guard ? (
            <Card>
              <SectionLabel lang={lang}>{t.resourceTitle}</SectionLabel>
              {kv(t.minFree, `${agenticLive.resource_guard.min_free_mb} MB`)}
              {sourceLine("/ops/agentic/shadow")}
            </Card>
          ) : (
            unavailableCard(t.resourceTitle, t.resourceUnavailable, "/ops/agentic/shadow")
          )}

          {autonomousLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.autonomousTitle}</SectionLabel>
              {kv(t.autonomousTitle, autonomousLive.running ? t.running : t.stopped)}
              {kv(t.cycles, String(autonomousLive.cycles))}
              {autonomousLive.errors.length > 0 &&
                kv("errors", autonomousLive.errors.join(" · "))}
              {sourceLine("/ops/autonomous/status")}
            </Card>
          ) : (
            unavailableCard(t.autonomousTitle, t.autonomousUnavailable, "/ops/autonomous/status")
          )}

          {opsLive ? (
            <Card>
              <SectionLabel lang={lang}>{t.opsTitle}</SectionLabel>
              {opsLive.length === 0 ? (
                <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)" }}>
                  {t.opsEmpty}
                </p>
              ) : (
                opsLive.slice(-8).reverse().map((e) => (
                  <div key={e.id} style={{ fontSize: "0.8rem", padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
                    <span style={{ fontFamily: "var(--font-mono)" }}>{e.kind}</span>
                    <span style={{ color: "var(--muted-foreground)" }}>
                      {" "}— {e.topic} · {e.actor} · {e.at}
                    </span>
                  </div>
                ))
              )}
              {sourceLine("/ops/events")}
            </Card>
          ) : (
            unavailableCard(t.opsTitle, t.opsUnavailable, "/ops/events")
          )}

          {unavailableCard(
            t.scheduledTitle,
            t.scheduledUnavailable,
            "no site API source — device/cloud direct",
          )}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {openBtn("system")}
            {openBtn("ops")}
          </div>
        </div>
      )}

      <Card style={{ marginTop: 14, borderColor: "#c9a22755" }}>
        <SectionLabel lang={lang}>{t.boundaryTitle}</SectionLabel>
        <p style={{ fontSize: "0.82rem", margin: 0 }}>{t.boundary}</p>
      </Card>
    </div>
  );
}
