import { useState } from "react";
import type {
  EvidencePartnerRow,
  EvidenceRow,
  IntelligenceRouterView,
  Language,
  MissionsSummaryView,
  ResearchMarketAnalysis,
  ResearchMissionRow,
  ResearchCandidateType,
  ResearchMarketCandidateInput,
  ResearchPackageRow,
  ResearchQueueItem,
  ResearchQueueSummary,
  ResearchPartnersSummary,
  ResearchSourceRow,
  TrustSummary,
} from "../../types";
import {
  Btn,
  Card,
  PageHeader,
  SectionLabel,
  StateChip,
  Tab,
  ff,
  isRtl,
} from "../ui/shared";
import { EmptyState, ErrorState, LoadingState, StatusChip } from "../../design";
import { useData, api } from "../../lib/useData";

type TabId = "sources" | "partners" | "queue" | "intelligence" | "evidence" | "active" | "missions";

const UI: Record<string, Record<string, string>> = {
  en: {
    page: "Research Intelligence",
    subtitle:
      "Registered sources, scored queue, incoming packages, evidence ladder, live research and the RMI-03 mission loop (rows 746-752).",
    refresh: "Refresh",
    loading: "Loading research intelligence…",
    live: "live",
    mock: "mock",
    source: "SOURCE",
    // Sources
    sourcesTab: "Research Sources",
    sourcesTitle: "Registered sources",
    sourcesEmpty: "No sources registered",
    sourcesEmptyHint:
      "Register a source with POST /research/sources before the factory can read from it.",
    provider: "Provider",
    reliability: "Reliability",
    lastSync: "Last sync",
    never: "Never",
    // Evidence partners (S9 ecosystem)
    partnersTab: "Evidence Partners",
    partnersTitle: "Registered evidence partners",
    partnersEmpty: "No evidence partners registered",
    partnersEmptyHint:
      "Register a partner with POST /research/partners to attribute external evidence (S9 ecosystem).",
    pTotal: "Partners",
    pActive: "Active",
    pAttributed: "Attributed evidence",
    pUnattributed: "Unattributed evidence",
    pByKind: "By kind",
    pByStatus: "By status",
    pEvidence: "evidence",
    pSources: "sources",
    pContact: "Contact",
    pHomepage: "Homepage",
    pUpdated: "Updated",
    // Queue
    queueTab: "Research Queue",
    queueTitle: "Scored queue (top down)",
    queueEmpty: "Queue is empty",
    queueEmptyHint:
      "Enqueue a scored problem with POST /research/queue to start the ledger.",
    queueTotal: "Total",
    queueAvg: "Avg queued priority",
    queueNextUp: "Next up",
    priority: "Priority",
    // New intelligence
    intelTab: "New Intelligence",
    intelTitle: "Incoming research packages",
    intelEmpty: "No research packages yet",
    intelEmptyHint:
      "A Paperclip/CrewAI mission returns a package via POST /research/packages.",
    evidenceCited: "Evidence cited",
    // Evidence
    evidenceTab: "Evidence",
    evidenceTitle: "Evidence plane",
    evidenceEmpty: "No evidence recorded",
    evidenceEmptyHint:
      "Deliver evidence with POST /evidence/intake or a webhook; nothing is invented here.",
    marketDataAvailable: "Stored market bars",
    marketAnalysisButton: "View descriptive analysis",
    marketAnalysisClose: "Hide analysis",
    marketAnalysisTitle: "Deterministic market-window summary",
    marketAnalysisLoading: "Calculating descriptive metrics…",
    marketAnalysisUnavailable: "Market analysis unavailable",
    marketAnalysisHint: "The stored window could not be summarized.",
    marketAnalysisBars: "Bars",
    marketAnalysisCloseChange: "Close-to-close window change",
    marketAnalysisUpSteps: "Up close steps",
    marketAnalysisDownSteps: "Down close steps",
    marketAnalysisFlatSteps: "Unchanged close steps",
    marketAnalysisMeanRange: "Mean intrabar range / open",
    marketAnalysisMeanAbsMove: "Mean absolute close change",
    marketAnalysisStdMove: "Sample std. dev. of close changes",
    marketAnalysisDrawdown: "Maximum close drawdown",
    marketAnalysisMethod: "Method",
    marketAnalysisHash: "Window hash",
    marketAnalysisEvidenceHash: "Evidence content hash",
    marketAnalysisNote:
      "Descriptive only; close changes are unannualized. This is not a strategy-performance test or prediction, is not sent to research models, and grants no trade authority.",
    queueMarketButton: "Queue for research",
    queueMarketClose: "Close",
    queueMarketHelp:
      "You provide the research question and all six ratings. Market context is taken from this evidence; nothing is invented.",
    queueMarketQuestion: "Research question",
    queueMarketCandidateType: "Candidate type",
    queueMarketChooseType: "Choose a type",
    queueMarketExpectedValue: "Expected value (0–1)",
    queueMarketDataAvailability: "Data availability (0–1)",
    queueMarketResearchCost: "Research cost (0–1)",
    queueMarketRisk: "Risk (0–1)",
    queueMarketNovelty: "Novelty (0–1)",
    queueMarketReproducibility: "Reproducibility (0–1)",
    queueMarketSubmit: "Add scored research problem",
    queueMarketSubmitting: "Adding to queue…",
    queueMarketInvalid: "Enter a question, candidate type, and all six ratings from 0 to 1.",
    queueMarketFailed: "The research problem could not be added.",
    queueMarketSuccess: "Added to queue",
    ladder: "Ladder",
    trustTotal: "Rows",
    trustBySource: "By source family",
    // Active
    activeTab: "Active Research",
    activeTitle: "Problems currently in flight",
    activeEmpty: "No active research",
    activeEmptyHint:
      "Start a queued problem with POST /research/queue/{item_id}/start.",
    // Missions (RMI-03 widget, UX-06)
    missionsTab: "Research Missions",
    missionsTitle: "The research mission loop",
    msTotal: "Total",
    msOpen: "Open",
    missionsEmpty: "No research missions yet",
    missionsEmptyHint:
      "Issue a mission against a queued problem with POST /research/missions.",
    question: "Question",
    queueProblem: "Queue problem",
    dataRequired: "Data required",
    workforce: "AI Workforce (CrewAI)",
    modelLabel: "Model",
    evidenceCount: "Evidence count",
    experiments: "Experiments",
    nextStep: "Next step",
    stepAssigned: "Next: start the mission (assigned to running).",
    stepRunning:
      "Next: the crew delivers the package or fails the mission (running to delivered or failed).",
    stepDelivered:
      "Next: review the delivered package in the New Intelligence tab.",
    stepFailed:
      "Next: the stated reason stays on the row and the queue problem stays in the ledger.",
    runMission: "Run research draft",
    runConfirm:
      "Send the linked source-provided abstracts/summaries (not full text) to the configured model for a research-only draft?",
    runnerDisabled: "The operator has not enabled the mission runner.",
    runnerChecking: "Checking runner…",
    runnerStatusLabel: "Mission runner",
    runnerRunning: "Worker thread is running.",
    runnerEnabledNotRunning: "Enabled, but no worker thread is running.",
    runnerStatusUnavailable: "Runner status is unavailable.",
    modelRequired: "Select the configured research model on the mission first.",
    inputUnavailable: "Linked evidence is missing or unavailable for this run.",
    sourceContentUnavailable:
      "This mission has no supported source-provided abstract or summary. Add eligible source evidence before running.",
    runStatus: "Run",
    runError: "Research run failed",
    runDraft: "Draft result",
    runDraftOnly:
      "Model output is a research draft only; it has not been delivered as a Research Package.",
    runSubmitting: "Queueing draft…",
    routerTitle: "Ollama intelligence router",
    routerProbe: "Local probe",
    routerModels: "Local models",
    routerConfigured: "Configured model",
    routerTiers: "Tiers",
    routerRoutes: "Task routes",
    cloudFallback: "Cloud fallback",
    cloudWired: "wired",
    cloudNotWired: "not wired",
    routerEmpty: "Router report unavailable",
    // Shared
    emptyAccess: "The store answered but holds no rows yet.",
    loadError: "Backend unreachable; showing the empty live view.",
    authority: "Research-only actions; no trade authority.",
  },
  ar: {
    page: "ذكاء البحث",
    subtitle:
      "المصادر المسجَّلة، قائمة الأولويات، الحزم الواردة، سُلَّم الأدلة، البحث الجارٍ وحلقة المهام RMI-03 (صفوف 746-752).",
    refresh: "تحديث",
    loading: "جارٍ تحميل ذكاء البحث…",
    live: "مباشر",
    mock: "محاكاة",
    source: "المصدر",
    sourcesTab: "مصادر البحث",
    sourcesTitle: "المصادر المسجَّلة",
    sourcesEmpty: "لا مصادر مسجَّلة",
    sourcesEmptyHint:
      "سجِّل مصدراً عبر POST /research/sources قبل أن تقرأ المصنع منه.",
    provider: "المزوّد",
    reliability: "الموثوقية",
    lastSync: "آخر مزامنة",
    never: "أبداً",
    // Evidence partners (S9 ecosystem)
    partnersTab: "شركاء الأدلة",
    partnersTitle: "شركاء الأدلة المُسجَّلون",
    partnersEmpty: "لا شركاء أدلة مُسجَّلين",
    partnersEmptyHint:
      "سجّل شريكاً عبر POST /research/partners لنسبة الأدلة الخارجية (منظومة S9).",
    pTotal: "الشركاء",
    pActive: "نشط",
    pAttributed: "أدلة منسوبة",
    pUnattributed: "أدلة غير منسوبة",
    pByKind: "حسب النوع",
    pByStatus: "حسب الحالة",
    pEvidence: "دليل",
    pSources: "مصدر",
    pContact: "التواصل",
    pHomepage: "الصفحة",
    pUpdated: "آخر تحديث",
    queueTab: "قائمة البحث",
    queueTitle: "قائمة مُنقَّطة (الأعلى أولاً)",
    queueEmpty: "القائمة فارغة",
    queueEmptyHint:
      "أدرج مشكلة مُنقَّطة عبر POST /research/queue لبدء السجل.",
    queueTotal: "الإجمالي",
    queueAvg: "متوسط أولوية المُنقَّط",
    queueNextUp: "التالي",
    priority: "الأولوية",
    intelTab: "ذكاء جديد",
    intelTitle: "حزم بحثية واردة",
    intelEmpty: "لا حزم بحثية بعد",
    intelEmptyHint:
      "تعيد مهمة Paperclip/CrewAI حزمة عبر POST /research/packages.",
    evidenceCited: "الأدلة المشار إليها",
    evidenceTab: "الأدلة",
    evidenceTitle: "مساحة الأدلة",
    evidenceEmpty: "لا أدلة مسجَّلة",
    evidenceEmptyHint:
      "أدخل أدلة عبر POST /evidence/intake أو webhook؛ لا يُخترع هنا شيء.",
    marketDataAvailable: "شموع سوق محفوظة",
    marketAnalysisButton: "عرض التحليل الوصفي",
    marketAnalysisClose: "إخفاء التحليل",
    marketAnalysisTitle: "ملخص حتمي لنافذة السوق",
    marketAnalysisLoading: "جارٍ حساب المقاييس الوصفية…",
    marketAnalysisUnavailable: "تحليل السوق غير متاح",
    marketAnalysisHint: "تعذّر تلخيص النافذة المحفوظة.",
    marketAnalysisBars: "عدد الشموع",
    marketAnalysisCloseChange: "تغير الإغلاق خلال النافذة",
    marketAnalysisUpSteps: "خطوات الإغلاق الصاعدة",
    marketAnalysisDownSteps: "خطوات الإغلاق الهابطة",
    marketAnalysisFlatSteps: "خطوات الإغلاق دون تغيير",
    marketAnalysisMeanRange: "متوسط النطاق داخل الشمعة / الافتتاح",
    marketAnalysisMeanAbsMove: "متوسط التغير المطلق للإغلاق",
    marketAnalysisStdMove: "الانحراف المعياري لعينة تغيرات الإغلاق",
    marketAnalysisDrawdown: "أقصى تراجع للإغلاق",
    marketAnalysisMethod: "المنهج",
    marketAnalysisHash: "بصمة النافذة",
    marketAnalysisEvidenceHash: "بصمة محتوى الدليل",
    marketAnalysisNote:
      "وصف فقط؛ تغيرات الإغلاق غير مُسنَّنة. هذا ليس اختبار أداء لاستراتيجية أو تنبؤاً، ولا يُرسل إلى نماذج البحث أو يمنح صلاحية تداول.",
    queueMarketButton: "أضف إلى قائمة البحث",
    queueMarketClose: "إغلاق",
    queueMarketHelp:
      "أدخل سؤال البحث والتقييمات الستة بنفسك. يُستمد سياق السوق من هذا الدليل؛ لا تُختلق قيم أو فرضيات.",
    queueMarketQuestion: "سؤال البحث",
    queueMarketCandidateType: "نوع المرشح",
    queueMarketChooseType: "اختر النوع",
    queueMarketExpectedValue: "القيمة المتوقعة (0–1)",
    queueMarketDataAvailability: "توافر البيانات (0–1)",
    queueMarketResearchCost: "كلفة البحث (0–1)",
    queueMarketRisk: "المخاطر (0–1)",
    queueMarketNovelty: "الجِدّة (0–1)",
    queueMarketReproducibility: "قابلية إعادة الإنتاج (0–1)",
    queueMarketSubmit: "أدرج مشكلة بحثية مُقيَّمة",
    queueMarketSubmitting: "جارٍ الإدراج…",
    queueMarketInvalid: "أدخل سؤالًا ونوع مرشح والتقييمات الستة بين 0 و1.",
    queueMarketFailed: "تعذّر إدراج المشكلة البحثية.",
    queueMarketSuccess: "أُضيفت إلى القائمة",
    ladder: "السُّلَّم",
    trustTotal: "الصفوف",
    trustBySource: "حسب عائلة المصدر",
    activeTab: "بحث جارٍ",
    activeTitle: "المشكلات قيد العمل",
    activeEmpty: "لا بحث جارٍ",
    activeEmptyHint:
      "ابدأ مشكلة مُنقَّطة عبر POST /research/queue/{item_id}/start.",
    missionsTab: "مهام البحث",
    missionsTitle: "حلقة مهمة البحث",
    msTotal: "الإجمالي",
    msOpen: "مفتوحة",
    missionsEmpty: "لا مهام بحثية بعد",
    missionsEmptyHint:
      "أصدر مهمة ضد مشكلة مُنقَّطة عبر POST /research/missions.",
    question: "السؤال",
    queueProblem: "مشكلة القائمة",
    dataRequired: "البيانات المطلوبة",
    workforce: "فريق العمل الذكي (CrewAI)",
    modelLabel: "النموذج",
    evidenceCount: "عدد الأدلة",
    experiments: "التجارب",
    nextStep: "الخطوة التالية",
    stepAssigned: "التالي: ابدأ المهمة (من assigned إلى running).",
    stepRunning:
      "التالي: يسلّم الطاقم الحزمة أو تفشل المهمة (running إلى delivered أو failed).",
    stepDelivered:
      "التالي: راجع الحزمة المسلَّمة في تبويب ذكاء جديد.",
    stepFailed:
      "التالي: السبب المُصرَّح يبقى على الصف ومشكلة القائمة تبقى في السجل.",
    runMission: "تشغيل مسودة بحثية",
    runConfirm:
      "هل تسمح بإرسال الملخصات/المستخلصات المقدمة من المصدر فقط (وليس النص الكامل) إلى النموذج المُهيّأ لإنتاج مسودة بحثية؟",
    runnerDisabled: "لم يُفعّل المشغّل من قبل المشغّل البشري.",
    runnerChecking: "جارٍ التحقق من المشغّل…",
    runnerStatusLabel: "مشغّل المهام البحثية",
    runnerRunning: "عامل التنفيذ يعمل حاليًا.",
    runnerEnabledNotRunning: "المشغّل مفعّل، لكن لا يوجد عامل تنفيذ يعمل.",
    runnerStatusUnavailable: "حالة المشغّل غير متاحة.",
    modelRequired: "حدّد النموذج البحثي المُهيّأ للمهمة أولاً.",
    inputUnavailable: "الأدلة المرتبطة مفقودة أو غير متاحة لهذا التشغيل.",
    sourceContentUnavailable:
      "لا تحتوي المهمة على مستخلص أو ملخص مدعوم مقدم من المصدر. أضف دليلًا مؤهلًا قبل التشغيل.",
    runStatus: "التشغيل",
    runError: "فشل التشغيل البحثي",
    runDraft: "نتيجة المسودة",
    runDraftOnly:
      "ناتج النموذج مسودة بحثية فقط؛ لم تُسلَّم كحزمة بحثية.",
    runSubmitting: "جارٍ إدراج المسودة…",
    routerTitle: "موجّه Ollama الاستخباراتي",
    routerProbe: "فحص محلي",
    routerModels: "نماذج محلية",
    routerConfigured: "النموذج المُهيّأ",
    routerTiers: "الطبقات",
    routerRoutes: "مسارات المهام",
    cloudFallback: "الاحتياطي السحابي",
    cloudWired: "مُوصَّل",
    cloudNotWired: "غير مُوصَّل",
    routerEmpty: "تقرير الموجّه غير متاح",
    emptyAccess: "أجاب المتجر لكنه بلا صفوف بعد.",
    loadError: "تعذّر الوصول للخادم؛ يُعرض العرض المباشر الفارغ.",
    authority: "إجراءات بحثية فقط؛ بلا سلطة تداول.",
  },
};

const LADDER_COLORS = ["#64748b", "#3b82f6", "#22c55e", "#22c55e", "#22c55e",
  "#22c55e", "#22c55e", "#22c55e", "#f59e0b", "#ef4444"];

const MISSION_COLORS: Record<string, string> = {
  assigned: "#f59e0b",
  running: "#3b82f6",
  delivered: "#22c55e",
  failed: "#ef4444",
};

const CANDIDATE_TYPE_LABELS: Record<
  ResearchCandidateType, { en: string; ar: string }
> = {
  price_context: { en: "Price context", ar: "سياق السعر" },
  event_driven: { en: "Event driven", ar: "مدفوع بالأحداث" },
  volatility_shift: { en: "Volatility shift", ar: "تحوّل التقلب" },
  session_structure: { en: "Session structure", ar: "بنية الجلسة" },
};

const dash = (v?: string | null) => (v ? v : "—");

const when = (iso?: string | null) =>
  iso ? iso.replace("T", " ").replace("Z", "").slice(0, 16) : "—";

export default function IntelligencePage({ lang }: { lang: Language }) {
  const rtl = isRtl(lang);
  const t = UI[lang];
  const [tab, setTab] = useState<TabId>("sources");
  const [version, setVersion] = useState(0);

  const sources = useData(() => api.getResearchSources(), version);
  const partners = useData(() => api.getResearchPartners(), version);
  const partnersSummary = useData(() => api.getResearchPartnersSummary(), version);
  const queue = useData(() => api.getResearchQueue(), version);
  const queueSummary = useData(() => api.getResearchQueueSummary(), version);
  const packages = useData(() => api.getResearchPackages(), version);
  const evidence = useData(() => api.getEvidence(), version);
  const trust = useData(() => api.getResearchTrust(), version);
  const active = useData(() => api.getResearchQueue("active"), version);
  const missions = useData(() => api.getResearchMissions(), version);
  const missionsSummary = useData(() => api.getResearchMissionsSummary(), version);
  const routerReport = useData(() => api.getResearchIntelligence(), version);

  const banner = (source: string, error?: string) => (
    <div style={{ display: "flex", gap: 10, alignItems: "center", fontSize: "0.68rem", fontFamily: "var(--font-mono)" }}>
      <span style={{ color: "var(--muted-foreground)" }}>
        {t.source}: {source === "live" ? t.live : source === "loading" ? "…" : t.mock}
      </span>
      {error && (
        <span style={{ color: "#f59e0b", opacity: 0.85 }}>{t.loadError}</span>
      )}
      <span style={{ color: "var(--muted-foreground)", opacity: 0.55 }}>
        {t.authority}
      </span>
    </div>
  );

  const loading = (label: string) => (
    <Card>
      <LoadingState label={label} lang={lang} />
    </Card>
  );

  const empty = (title: string, hint: string) => (
    <Card>
      <EmptyState title={title} hint={hint} lang={lang} />
    </Card>
  );

  const failed = (hint?: string) => (
    <Card>
      <ErrorState title={t.loadError} hint={hint} lang={lang} />
    </Card>
  );

  const tabs = [
    { id: "sources", label: t.sourcesTab },
    { id: "partners", label: t.partnersTab },
    { id: "queue", label: t.queueTab },
    { id: "intelligence", label: t.intelTab },
    { id: "evidence", label: t.evidenceTab },
    { id: "active", label: t.activeTab },
    { id: "missions", label: t.missionsTab },
  ];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 0 }}>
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

      <div style={{ marginBottom: 10 }}>
        {banner(sources.source, sources.error)}
      </div>

      <Tab tabs={tabs} active={tab} onChange={(id) => setTab(id as TabId)} lang={lang} />

      {/* 1. Research Sources */}
      {tab === "sources" &&
        (sources.source === "loading" ? loading(t.loading) :
          !sources.data?.length ? (sources.error ? failed(sources.error) : empty(t.sourcesEmpty, t.sourcesEmptyHint)) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
              <SectionLabel lang={lang}>{t.sourcesTitle} ({sources.data.length})</SectionLabel>
              {sources.data.map((s) => (
                <Card key={s.source_id} style={{ display: "flex", gap: 14, alignItems: "center" }}>
                  <div style={{
                    width: 40, height: 40, background: "var(--muted)", border: "1px solid var(--border)",
                    borderRadius: 7, display: "flex", alignItems: "center", justifyContent: "center",
                    fontFamily: "var(--font-mono)", fontSize: "0.6rem", fontWeight: 700,
                    color: "var(--muted-foreground)", flexShrink: 0, textTransform: "uppercase",
                  }}>{s.kind.slice(0, 4)}</div>
                  <div style={{ flex: 1 }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4, flexWrap: "wrap" }}>
                      <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{s.source_id}</span>
                      <StatusChip status={s.status} lang={lang} />
                      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", background: "var(--muted)", border: "1px solid var(--border)", padding: "2px 6px", borderRadius: 8 }}>{s.source_type}</span>
                    </div>
                    <div style={{ fontSize: "0.875rem", fontFamily: ff(lang), fontWeight: 500 }}>{dash(s.provider)}</div>
                    <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 2 }}>
                      {t.provider}: {dash(s.provider)} · {t.lastSync}: {s.last_sync ? when(s.last_sync) : t.never}
                    </div>
                  </div>
                  <div style={{ display: "flex", alignItems: "center", gap: 6, flexShrink: 0 }}>
                    <div style={{ width: 56, height: 5, background: "var(--muted)", borderRadius: 3, overflow: "hidden" }}>
                      <div style={{ width: `${Math.round(s.reliability * 100)}%`, height: "100%", background: s.reliability >= 0.7 ? "#22c55e" : s.reliability >= 0.4 ? "#f59e0b" : "#ef4444", borderRadius: 3 }} />
                    </div>
                    <span style={{ fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {Math.round(s.reliability * 100)}%
                    </span>
                  </div>
                </Card>
              ))}
            </div>
          ))}

      {/* 1b. Evidence Partners (S9 ecosystem) */}
      {tab === "partners" &&
        (partners.source === "loading" ? loading(t.loading) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
            {partnersSummary.data && (
              <Card>
                <div style={{ display: "flex", gap: 24, alignItems: "flex-start", flexWrap: "wrap" }}>
                  {([
                    [t.pTotal, partnersSummary.data.total],
                    [t.pActive, partnersSummary.data.active],
                    [t.pAttributed, partnersSummary.data.attributed_evidence],
                    [t.pUnattributed, partnersSummary.data.unattributed_evidence],
                  ] as Array<[string, number]>).map(([label, value]) => (
                    <div key={label}>
                      <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{label}</div>
                      <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600 }}>{value}</div>
                    </div>
                  ))}
                  <div style={{ minWidth: 150 }}>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em", marginBottom: 6 }}>{t.pByStatus}</div>
                    {Object.entries(partnersSummary.data.per_status).map(([status, count]) => (
                      <div key={status} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, fontSize: "0.72rem", marginBottom: 3 }}>
                        <StateChip label={status} color={MISSION_COLORS[status] ?? "var(--muted-foreground)"} />
                        <span style={{ fontFamily: "var(--font-mono)" }}>{count}</span>
                      </div>
                    ))}
                  </div>
                  <div style={{ minWidth: 150 }}>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em", marginBottom: 6 }}>{t.pByKind}</div>
                    {Object.entries(partnersSummary.data.per_kind).map(([kind, count]) => (
                      <div key={kind} style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: "0.72rem", fontFamily: ff(lang) }}>
                        <span style={{ color: "var(--muted-foreground)" }}>{kind}</span>
                        <span style={{ fontFamily: "var(--font-mono)" }}>{count}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </Card>
            )}
            {!partners.data?.length
              ? (partners.error ? failed(partners.error) : empty(t.partnersEmpty, t.partnersEmptyHint))
              : (<>
                <SectionLabel lang={lang}>{t.partnersTitle} ({partners.data.length})</SectionLabel>
                {partners.data.map((p) => (
                  <PartnerRow key={p.partner_id} p={p} lang={lang} t={t}
                    attributed={partnersSummary.data?.per_partner[p.partner_id]} />
                ))}
              </>)}
          </div>))}

      {/* 2. Research Queue */}
      {tab === "queue" &&
        (queue.source === "loading" ? loading(t.loading) :
          !queue.data?.length ? (queue.error ? failed(queue.error) : empty(t.queueEmpty, t.queueEmptyHint)) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
              {queueSummary.data && (
                <Card style={{ display: "flex", gap: 24, alignItems: "center", flexWrap: "wrap" }}>
                  <div>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{t.queueTotal}</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600 }}>{queueSummary.data.total}</div>
                  </div>
                  <div>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{t.queueAvg}</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600 }}>
                      {queueSummary.data.queued_average_priority.toFixed(2)}
                    </div>
                  </div>
                  <div style={{ flex: 1, minWidth: 200 }}>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em", marginBottom: 4 }}>{t.queueNextUp}</div>
                    {queueSummary.data.next_up.slice(0, 3).map((n) => (
                      <div key={n.item_id} style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", display: "flex", gap: 8 }}>
                        <span style={{ fontFamily: "var(--font-mono)", color: "var(--foreground)" }}>{n.priority_score.toFixed(2)}</span>
                        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{n.problem}</span>
                      </div>
                    ))}
                  </div>
                </Card>
              )}
              <SectionLabel lang={lang}>{t.queueTitle}</SectionLabel>
              {queue.data.map((q) => (
                <QueueRow key={q.item_id} q={q} lang={lang} rtl={rtl} labels={{ priority: t.priority }} />
              ))}
            </div>
          ))}

      {/* 3. New Intelligence (research packages) */}
      {tab === "intelligence" &&
        (packages.source === "loading" ? loading(t.loading) :
          !packages.data?.length ? (packages.error ? failed(packages.error) : empty(t.intelEmpty, t.intelEmptyHint)) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
              <SectionLabel lang={lang}>{t.intelTitle} ({packages.data.length})</SectionLabel>
              {packages.data.map((p) => (
                <PackageRow key={p.package_id} p={p} lang={lang} rtl={rtl} label={t.evidenceCited} />
              ))}
            </div>
          ))}

      {/* 4. Evidence + trust ladder */}
      {tab === "evidence" &&
        (evidence.source === "loading" ? loading(t.loading) :
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
            {trust.data && (
              <Card>
                <div style={{ display: "flex", gap: 24, alignItems: "flex-start", flexWrap: "wrap" }}>
                  <div>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{t.trustTotal}</div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600 }}>{trust.data.total}</div>
                  </div>
                  <div style={{ flex: 1, minWidth: 240 }}>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em", marginBottom: 6 }}>{t.ladder}</div>
                    <div style={{ display: "flex", gap: 3, alignItems: "flex-end", height: 36 }}>
                      {Object.entries(trust.data.per_ladder).sort((a, b) => Number(a[0]) - Number(b[0])).map(([level, count]) => (
                        <div key={level} style={{ flex: 1, textAlign: "center" }} title={`${level}: ${trust.data?.ladder_labels[level] ?? ""}`}>
                          <div style={{
                            height: Math.max(3, Math.round((count / Math.max(1, trust.data?.total ?? 1)) * 36)),
                            background: LADDER_COLORS[Number(level)] ?? "var(--muted-foreground)",
                            borderRadius: 2, marginBottom: 3,
                          }} />
                          <div style={{ fontSize: "0.58rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{count}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                  <div style={{ minWidth: 160 }}>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em", marginBottom: 6 }}>{t.trustBySource}</div>
                    {Object.entries(trust.data.per_source).map(([kind, count]) => (
                      <div key={kind} style={{ display: "flex", justifyContent: "space-between", gap: 12, fontSize: "0.72rem", fontFamily: ff(lang) }}>
                        <span style={{ color: "var(--muted-foreground)" }}>{kind}</span>
                        <span style={{ fontFamily: "var(--font-mono)" }}>{count}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </Card>
            )}
            {!evidence.data?.length
              ? (evidence.error ? failed(evidence.error) : empty(t.evidenceEmpty, t.evidenceEmptyHint))
              : (<>
                <SectionLabel lang={lang}>{t.evidenceTitle} ({evidence.data.length})</SectionLabel>
                {evidence.data.map((e) => (
                  <EvidenceRowCard
                    key={e.evidence_id}
                    e={e}
                    lang={lang}
                    rtl={rtl}
                    onQueued={() => setVersion((v) => v + 1)}
                  />
                ))}
              </>)}
          </div>)}

      {/* 5. Active Research */}
      {tab === "active" &&
        (active.source === "loading" ? loading(t.loading) :
          !active.data?.length ? (active.error ? failed(active.error) : empty(t.activeEmpty, t.activeEmptyHint)) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
              <SectionLabel lang={lang}>{t.activeTitle} ({active.data.length})</SectionLabel>
              {active.data.map((q) => (
                <QueueRow key={q.item_id} q={q} lang={lang} rtl={rtl} labels={{ priority: t.priority }} />
              ))}
            </div>
          ))}

      {/* 6. Research Missions (RMI-03 widget, UX-06) */}
      {tab === "missions" &&
        (missions.source === "loading" ? loading(t.loading) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem", marginTop: 10 }}>
            {missions.source === "live" && (
              <Card style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                <span style={{ color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                  {t.runnerStatusLabel}
                </span>
                <span style={{ fontFamily: ff(lang) }}>
                  {missions.data?.runner
                    ? missions.data.runner.running
                      ? t.runnerRunning
                      : missions.data.runner.enabled_by_env
                        ? t.runnerEnabledNotRunning
                        : t.runnerDisabled
                    : t.runnerStatusUnavailable}
                </span>
              </Card>
            )}
            {missionsSummary.data && (
              <Card style={{ display: "flex", gap: 24, alignItems: "center", flexWrap: "wrap" }}>
                <div>
                  <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{t.msTotal}</div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600 }}>{missionsSummary.data.total}</div>
                </div>
                <div>
                  <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>{t.msOpen}</div>
                  <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600 }}>{missionsSummary.data.open}</div>
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", flex: 1 }}>
                  {Object.entries(missionsSummary.data.per_status).map(([status, count]) => (
                    <StateChip
                      key={status}
                      label={`${status} ${count}`}
                      color={MISSION_COLORS[status] ?? "var(--muted-foreground)"}
                    />
                  ))}
                </div>
              </Card>
            )}
            {!missions.data?.missions.length
              ? (missions.error ? failed(missions.error) : empty(t.missionsEmpty, t.missionsEmptyHint))
              : (<>
                <SectionLabel lang={lang}>{t.missionsTitle} ({missions.data.missions.length})</SectionLabel>
                {missions.data.missions.map((m) => (
                  <MissionCard
                    key={m.mission_id}
                    m={m}
                    lang={lang}
                    t={t}
                    packages={packages.data ?? []}
                    version={version}
                    onRefresh={() => setVersion((v) => v + 1)}
                  />
                ))}
              </>)}
            {routerReport.source === "loading" ? loading(t.loading)
              : routerReport.data ? <RouterCard r={routerReport.data} lang={lang} t={t} />
                : empty(t.routerEmpty, "/research/intelligence")}
          </div>
        ))}
    </div>
  );
}

function PartnerRow({ p, lang, t, attributed }: {
  p: EvidencePartnerRow; lang: Language; t: Record<string, string>;
  attributed?: { evidence: number; sources: number };
}) {
  const mono = (size: string): React.CSSProperties => ({ fontSize: size, fontFamily: "var(--font-mono)" });
  return (
    <Card style={{ display: "flex", gap: 14, alignItems: "center" }}>
      <div style={{
        width: 40, height: 40, background: "var(--muted)", border: "1px solid var(--border)",
        borderRadius: 7, display: "flex", alignItems: "center", justifyContent: "center",
        fontFamily: "var(--font-mono)", fontSize: "0.6rem", fontWeight: 700,
        color: "var(--muted-foreground)", flexShrink: 0, textTransform: "uppercase",
      }}>{p.kind.slice(0, 4)}</div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4, flexWrap: "wrap" }}>
          <span style={{ ...mono("0.65rem"), color: "var(--muted-foreground)" }}>{p.partner_id}</span>
          <StatusChip status={p.status} lang={lang} />
          <span style={{
            fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)",
            background: "var(--muted)", border: "1px solid var(--border)", padding: "2px 6px", borderRadius: 8,
          }}>{p.kind}</span>
        </div>
        <div style={{ fontSize: "0.875rem", fontFamily: ff(lang), fontWeight: 500 }}>{dash(p.name)}</div>
        <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 2, display: "flex", gap: 12, flexWrap: "wrap" }}>
          {p.contact && <span>{t.pContact}: {p.contact}</span>}
          {p.homepage && <span>{t.pHomepage}: {p.homepage}</span>}
          <span>{t.pUpdated}: {when(p.updated_at)}</span>
        </div>
        {p.note && (
          <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 3 }}>{p.note}</div>
        )}
      </div>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 1, flexShrink: 0 }}>
        <span style={{ ...mono("1rem"), fontWeight: 600 }}>{attributed?.evidence ?? 0}</span>
        <span style={{ fontSize: "0.58rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{t.pEvidence}</span>
        <span style={{ ...mono("0.85rem"), marginTop: 2 }}>{attributed?.sources ?? 0}</span>
        <span style={{ fontSize: "0.58rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{t.pSources}</span>
      </div>
    </Card>
  );
}

function QueueRow({ q, lang, rtl, labels }: {
  q: ResearchQueueItem; lang: Language; rtl: boolean; labels: { priority: string };
}) {
  return (
    <Card style={{ display: "flex", gap: 14, alignItems: "flex-start" }}>
      <div style={{ flex: 1 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4, flexWrap: "wrap" }}>
          <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{q.item_id}</span>
          <StatusChip status={q.status} lang={lang} />
          <StateChip
            label={`${q.priority_label} ${q.priority_score.toFixed(2)}`}
            color={q.priority_label === "high" ? "#ef4444" : q.priority_label === "medium" ? "#f59e0b" : "#3b82f6"}
          />
          {q.market_type && q.candidate_type && q.symbol && q.timeframe && (
            <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              {q.market_type === "fx" ? (rtl ? "فوركس" : "FX") : (rtl ? "كريبتو" : "Crypto")}
              {" · "}{q.symbol}{" · "}
              {{
                price_context: rtl ? "سياق سعري" : "price context",
                event_driven: rtl ? "قائم على حدث" : "event-driven",
                volatility_shift: rtl ? "تحول تقلب" : "volatility shift",
                session_structure: rtl ? "بنية الجلسات" : "session structure",
              }[q.candidate_type]}
              {" · "}{q.timeframe}
            </span>
          )}
          {q.backed_trust !== null && q.backed_trust !== undefined && (
            <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              {labels.priority === "Priority" ? "trust" : "ثقة"} L{q.backed_trust}
            </span>
          )}
        </div>
        <div style={{ fontSize: "0.875rem", fontFamily: ff(lang), lineHeight: 1.5 }}>{q.problem}</div>
        <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 3 }}>
          {q.evidence_ids.length} {rtl ? "دليل" : "evidence"} · {when(q.created_at)}
        </div>
      </div>
    </Card>
  );
}

function PackageRow({ p, lang, rtl, label }: {
  p: ResearchPackageRow; lang: Language; rtl: boolean; label: string;
}) {
  return (
    <Card style={{ display: "flex", gap: 14, alignItems: "flex-start" }}>
      <div style={{ flex: 1 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4, flexWrap: "wrap" }}>
          <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{p.package_id}</span>
          <StatusChip status={p.status} lang={lang} />
          <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
            {label}: {p.evidence_ids.length}
          </span>
          {p.backed_trust !== null && p.backed_trust !== undefined && (
            <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              L{p.backed_trust}
            </span>
          )}
        </div>
        <div style={{ fontSize: "0.875rem", fontFamily: ff(lang), fontWeight: 500 }}>{dash(p.title)}</div>
        {p.hypothesis && (
          <div style={{ fontSize: "0.75rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 3, lineHeight: 1.5 }}>{p.hypothesis}</div>
        )}
        <div style={{ fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginTop: 3 }}>{when(p.created_at)}</div>
      </div>
    </Card>
  );
}

function EvidenceRowCard({ e, lang, rtl, onQueued }: {
  e: EvidenceRow; lang: Language; rtl: boolean; onQueued: () => void;
}) {
  const t = UI[lang];
  const color = LADDER_COLORS[e.trust_ladder] ?? "var(--muted-foreground)";
  const [queueFormOpen, setQueueFormOpen] = useState(false);
  const [analysisOpen, setAnalysisOpen] = useState(false);
  return (
    <Card style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
      <div style={{ width: 4, alignSelf: "stretch", background: color, borderRadius: 2, flexShrink: 0 }} />
      <div style={{ flex: 1 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 4, flexWrap: "wrap" }}>
          <span style={{
            fontSize: "0.62rem", fontFamily: "var(--font-mono)", color,
            background: `${color}16`, border: `1px solid ${color}28`,
            padding: "2px 7px", borderRadius: 10,
          }}>{e.source_kind}</span>
          <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{e.evidence_id}</span>
          <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color }}>{rtl ? "سُلَّم" : "Ladder"} L{e.trust_ladder}</span>
          <span style={{ marginInlineStart: "auto", fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{when(e.created_at)}</span>
        </div>
        <div style={{ fontSize: "0.875rem", fontFamily: ff(lang), fontWeight: 500 }}>
          {dash(e.headline ?? e.topic)}
        </div>
        {e.hypothesis && (
          <div style={{ fontSize: "0.75rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 3, lineHeight: 1.5 }}>{e.hypothesis}</div>
        )}
        {e.markets.length > 0 && (
          <div style={{ display: "flex", gap: 6, marginTop: 5, flexWrap: "wrap" }}>
            {e.markets.map((m) => (
              <span key={m} style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", background: "var(--muted)", border: "1px solid var(--border)", padding: "2px 6px", borderRadius: 8 }}>{m}</span>
            ))}
          </div>
        )}
        {e.source_kind === "market" && e.market_data_available === true && (
          <div style={{ marginTop: 9 }}>
            <div style={{
              fontSize: "0.68rem", color: "var(--muted-foreground)",
              fontFamily: ff(lang), marginBottom: 6,
            }}>{t.marketDataAvailable}</div>
            <button
              type="button"
              aria-expanded={queueFormOpen}
              onClick={() => setQueueFormOpen((open) => !open)}
              style={{
                padding: "6px 10px", borderRadius: 5,
                fontSize: "0.72rem", fontFamily: ff(lang),
                cursor: "pointer", color: "var(--foreground)",
                background: "var(--muted)", border: "1px solid var(--border)",
              }}
            >{queueFormOpen ? t.queueMarketClose : t.queueMarketButton}</button>
            <button
              type="button"
              aria-expanded={analysisOpen}
              onClick={() => setAnalysisOpen((open) => !open)}
              style={{
                marginInlineStart: 6, padding: "6px 10px", borderRadius: 5,
                fontSize: "0.72rem", fontFamily: ff(lang),
                cursor: "pointer", color: "var(--foreground)",
                background: "var(--muted)", border: "1px solid var(--border)",
              }}
            >{analysisOpen ? t.marketAnalysisClose : t.marketAnalysisButton}</button>
            {queueFormOpen && (
              <MarketEvidenceQueueForm
                evidenceId={e.evidence_id}
                lang={lang}
                rtl={rtl}
                onQueued={onQueued}
              />
            )}
            {analysisOpen && (
              <MarketEvidenceAnalysis evidenceId={e.evidence_id} lang={lang} t={t} />
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

function MarketEvidenceAnalysis({ evidenceId, lang, t }: {
  evidenceId: string; lang: Language; t: Record<string, string>;
}) {
  const analysis = useData(
    () => api.getResearchMarketAnalysis(evidenceId), 0);
  if (analysis.source === "loading") {
    return <div role="status" style={{
      marginTop: 10, fontSize: "0.7rem", fontFamily: ff(lang),
      color: "var(--muted-foreground)",
    }}>{t.marketAnalysisLoading}</div>;
  }
  if (!analysis.data) {
    return analysis.error
      ? <ErrorState title={t.marketAnalysisUnavailable} hint={analysis.error} lang={lang} />
      : <EmptyState title={t.marketAnalysisUnavailable} hint={t.marketAnalysisHint} lang={lang} />;
  }

  const { metrics } = analysis.data;
  const percent = (value: number | null) =>
    value === null ? "—" : `${(value * 100).toFixed(2)}%`;
  const rows: Array<[string, string]> = [
    [t.marketAnalysisBars, String(analysis.data.bar_count)],
    [t.marketAnalysisCloseChange, percent(metrics.close_change_fraction)],
    [t.marketAnalysisUpSteps, String(metrics.up_close_steps)],
    [t.marketAnalysisDownSteps, String(metrics.down_close_steps)],
    [t.marketAnalysisFlatSteps, String(metrics.unchanged_close_steps)],
    [t.marketAnalysisMeanRange, percent(metrics.mean_intrabar_range_fraction)],
    [t.marketAnalysisMeanAbsMove, percent(metrics.mean_absolute_close_change_fraction)],
    [t.marketAnalysisStdMove, percent(metrics.sample_std_close_change_fraction)],
    [t.marketAnalysisDrawdown, percent(metrics.max_close_drawdown_fraction)],
  ];
  return (
    <div style={{
      marginTop: 10, padding: 12, maxWidth: 620,
      border: "1px solid var(--border)", borderRadius: 7,
      background: "var(--muted)",
    }}>
      <div style={{ fontSize: "0.75rem", fontFamily: ff(lang), fontWeight: 600 }}>
        {t.marketAnalysisTitle} · {analysis.data.symbol} · {analysis.data.timeframe}
      </div>
      <div style={{
        display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
        gap: 8, marginTop: 9,
      }}>
        {rows.map(([label, value]) => (
          <div key={label} style={{ fontSize: "0.68rem", fontFamily: ff(lang) }}>
            <div style={{ color: "var(--muted-foreground)" }}>{label}</div>
            <div style={{ fontFamily: "var(--font-mono)" }}>{value}</div>
          </div>
        ))}
      </div>
      <div style={{
        fontSize: "0.62rem", fontFamily: "var(--font-mono)",
        color: "var(--muted-foreground)", marginTop: 8, overflowWrap: "anywhere",
      }}>
        <div>{t.marketAnalysisMethod}: {analysis.data.method}</div>
        <div>{t.marketAnalysisHash}: {analysis.data.window_hash}</div>
        <div>{t.marketAnalysisEvidenceHash}: {dash(analysis.data.evidence_content_hash)}</div>
      </div>
      <div style={{
        fontSize: "0.68rem", fontFamily: ff(lang),
        color: "var(--muted-foreground)", marginTop: 6, lineHeight: 1.5,
      }}>{t.marketAnalysisNote}</div>
    </div>
  );
}

function MarketEvidenceQueueForm({ evidenceId, lang, rtl, onQueued }: {
  evidenceId: string; lang: Language; rtl: boolean; onQueued: () => void;
}) {
  const t = UI[lang];
  const [problem, setProblem] = useState("");
  const [candidateType, setCandidateType] =
    useState<ResearchCandidateType | "">("");
  const [scores, setScores] = useState({
    expected_value: "",
    data_availability: "",
    research_cost: "",
    risk: "",
    novelty: "",
    reproducibility: "",
  });
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<ResearchQueueItem | null>(null);
  const scoreFields = [
    ["expected_value", "queueMarketExpectedValue"],
    ["data_availability", "queueMarketDataAvailability"],
    ["research_cost", "queueMarketResearchCost"],
    ["risk", "queueMarketRisk"],
    ["novelty", "queueMarketNovelty"],
    ["reproducibility", "queueMarketReproducibility"],
  ] as const;
  const fieldStyle: React.CSSProperties = {
    width: "100%", boxSizing: "border-box", padding: "7px 9px",
    borderRadius: 5, border: "1px solid var(--border)",
    background: "var(--background)", color: "var(--foreground)",
    fontFamily: ff(lang), fontSize: "0.75rem",
  };

  const submit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError("");
    setCreated(null);
    if (!problem.trim() || !candidateType
        || Object.values(scores).some((value) => {
          const number = Number(value);
          return value === "" || !Number.isFinite(number)
            || number < 0 || number > 1;
        })) {
      setError(t.queueMarketInvalid);
      return;
    }

    const payload: ResearchMarketCandidateInput = {
      problem: problem.trim(),
      candidate_type: candidateType,
      expected_value: Number(scores.expected_value),
      data_availability: Number(scores.data_availability),
      research_cost: Number(scores.research_cost),
      risk: Number(scores.risk),
      novelty: Number(scores.novelty),
      reproducibility: Number(scores.reproducibility),
    };
    setSubmitting(true);
    try {
      const result = await api.enqueueResearchFromMarketEvidence(
        evidenceId, payload);
      if (!result.ok || !result.data?.item) {
        setError(result.error ?? t.queueMarketFailed);
        return;
      }
      setCreated(result.data.item);
      onQueued();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form
      dir={rtl ? "rtl" : "ltr"}
      onSubmit={submit}
      style={{
        marginTop: 10, padding: 12, maxWidth: 620,
        border: "1px solid var(--border)", borderRadius: 7,
        background: "var(--muted)", display: "grid", gap: 10,
      }}
    >
      <div style={{
        fontSize: "0.7rem", fontFamily: ff(lang),
        color: "var(--muted-foreground)", lineHeight: 1.5,
      }}>{t.queueMarketHelp}</div>
      <label style={{ display: "grid", gap: 4, fontSize: "0.72rem", fontFamily: ff(lang) }}>
        {t.queueMarketQuestion}
        <textarea
          required
          value={problem}
          onChange={(event) => setProblem(event.currentTarget.value)}
          rows={2}
          style={{ ...fieldStyle, resize: "vertical" }}
        />
      </label>
      <label style={{ display: "grid", gap: 4, fontSize: "0.72rem", fontFamily: ff(lang) }}>
        {t.queueMarketCandidateType}
        <select
          required
          value={candidateType}
          onChange={(event) => setCandidateType(
            event.currentTarget.value as ResearchCandidateType | "")}
          style={fieldStyle}
        >
          <option value="">{t.queueMarketChooseType}</option>
          {Object.entries(CANDIDATE_TYPE_LABELS).map(([value, labels]) => (
            <option key={value} value={value}>
              {lang === "ar" ? labels.ar : labels.en}
            </option>
          ))}
        </select>
      </label>
      <div style={{
        display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))",
        gap: 8,
      }}>
        {scoreFields.map(([field, label]) => (
          <label key={field} style={{
            display: "grid", gap: 4, fontSize: "0.68rem", fontFamily: ff(lang),
          }}>
            {t[label]}
            <input
              required
              type="number"
              min={0}
              max={1}
              step="any"
              value={scores[field]}
              onChange={(event) => setScores((current) => ({
                ...current, [field]: event.currentTarget.value,
              }))}
              style={fieldStyle}
            />
          </label>
        ))}
      </div>
      {error && (
        <div role="alert" style={{
          color: "#f87171", fontSize: "0.72rem", fontFamily: ff(lang),
        }}>{error}</div>
      )}
      {created && (
        <div role="status" style={{
          color: "#22c55e", fontSize: "0.72rem", fontFamily: ff(lang),
        }}>
          {t.queueMarketSuccess}: {created.item_id} · {created.priority_score.toFixed(2)}
        </div>
      )}
      <button
        type="submit"
        disabled={submitting}
        style={{
          justifySelf: "start", padding: "7px 12px", borderRadius: 5,
          border: "none", background: "var(--primary)",
          color: "var(--primary-foreground)", fontSize: "0.72rem",
          fontFamily: ff(lang), cursor: submitting ? "wait" : "pointer",
          opacity: submitting ? 0.65 : 1,
        }}
      >{submitting ? t.queueMarketSubmitting : t.queueMarketSubmit}</button>
    </form>
  );
}

function MissionCard({ m, lang, t, packages, version, onRefresh }: {
  m: ResearchMissionRow; lang: Language; t: Record<string, string>;
  packages: ResearchPackageRow[];
  version: number;
  onRefresh: () => void;
}) {
  const [submitting, setSubmitting] = useState(false);
  const [runError, setRunError] = useState("");
  const runStatus = useData(() => api.getResearchMissionRun(m.mission_id), version);
  const delivered = packages.find((p) => p.package_id === (m.output_package_id ?? ""));
  const evidenceTotal = delivered ? delivered.evidence_ids.length : null;
  const run = runStatus.data?.run;
  const runnerEnabled = runStatus.data?.runner.enabled_by_env === true;
  const inputReadiness = runStatus.data?.input_readiness;
  const canRun = m.status === "assigned" || m.status === "running";
  const runMission = async () => {
    if (!window.confirm(t.runConfirm)) return;
    setSubmitting(true);
    setRunError("");
    const response = await api.runResearchMission(m.mission_id);
    setSubmitting(false);
    if (!response.ok) {
      setRunError(response.error ?? t.runError);
      return;
    }
    onRefresh();
  };
  const nextStep =
    m.status === "assigned" ? t.stepAssigned :
      m.status === "running" ? t.stepRunning :
        m.status === "delivered" ? t.stepDelivered : t.stepFailed;
  const labelStyle: React.CSSProperties = {
    fontSize: "0.62rem", fontFamily: "var(--font-mono)",
    color: "var(--muted-foreground)", letterSpacing: "0.07em",
  };
  return (
    <Card>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 6, flexWrap: "wrap" }}>
        <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{m.mission_id}</span>
        <StateChip label={m.status} color={MISSION_COLORS[m.status] ?? "var(--muted-foreground)"} />
        <span style={{ marginInlineStart: "auto", fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{when(m.created_at)}</span>
      </div>
      <div style={labelStyle}>{t.question}</div>
      <div style={{ fontSize: "0.9rem", fontFamily: ff(lang), fontWeight: 500, lineHeight: 1.5 }}>{m.brief}</div>
      <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 2 }}>
        {t.queueProblem}: {m.queue_item ? m.queue_item.problem : "—"}
      </div>
      <div style={{ ...labelStyle, marginTop: 10 }}>{t.dataRequired} ({m.crew.length})</div>
      {m.crew.map((seat) => (
        <div key={seat.role} style={{ display: "flex", gap: 8, fontSize: "0.72rem", fontFamily: ff(lang), marginTop: 3, flexWrap: "wrap" }}>
          <span style={{ color: "#22c55e" }}>✓</span>
          <span style={{ fontFamily: "var(--font-mono)", color: "var(--foreground)" }}>{seat.role}</span>
          <span style={{ color: "var(--muted-foreground)", flex: 1, minWidth: 180 }}>{seat.task}</span>
        </div>
      ))}
      <div style={{ ...labelStyle, marginTop: 10 }}>{t.workforce}</div>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 4 }}>
        {m.crew.map((seat) => (
          <span key={seat.role} style={{
            fontSize: "0.6rem", fontFamily: "var(--font-mono)",
            color: "var(--muted-foreground)", background: "var(--muted)",
            border: "1px solid var(--border)", padding: "2px 6px", borderRadius: 8,
          }}>{seat.role} · {seat.task_class} · {dash(seat.model)}</span>
        ))}
      </div>
      <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 4 }}>
        {t.modelLabel}: {dash(m.model)}
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 8 }}>
        <Btn
          variant="primary"
          disabled={
            submitting || !canRun || !m.model || !runnerEnabled ||
            runStatus.source !== "live" || inputReadiness?.ready !== true ||
            Boolean(run)
          }
          onClick={runMission}
        >
          {submitting ? t.runSubmitting : t.runMission}
        </Btn>
        {runStatus.source === "loading" ? (
          <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{t.runnerChecking}</span>
        ) : !m.model ? (
          <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{t.modelRequired}</span>
        ) : runStatus.data && !runnerEnabled ? (
          <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{t.runnerDisabled}</span>
        ) : run ? (
          <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
            {t.runStatus}: {run.status}
          </span>
        ) : canRun && inputReadiness && !inputReadiness.ready ? (
          <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
            {inputReadiness.reason === "source_content_unavailable"
              ? t.sourceContentUnavailable : t.inputUnavailable}
          </span>
        ) : null}
      </div>
      {runError && (
        <div style={{ marginTop: 4, fontSize: "0.68rem", color: "#ef4444" }}>{runError}</div>
      )}
      {runStatus.error && (
        <div style={{ marginTop: 4, fontSize: "0.68rem", color: "#ef4444" }}>
          {runStatus.error}
        </div>
      )}
      {run?.error_detail && (
        <div style={{ marginTop: 4, fontSize: "0.68rem", color: "#ef4444" }}>
          {t.runError}: {run.error_detail}
        </div>
      )}
      {run?.result.draft && (
        <div style={{ marginTop: 8, fontSize: "0.72rem", fontFamily: ff(lang) }}>
          <div style={labelStyle}>{t.runDraft}: {dash(run.result.draft.title)}</div>
          <div style={{ color: "var(--muted-foreground)", marginTop: 2 }}>
            {t.runDraftOnly}
          </div>
          <div style={{ color: "var(--muted-foreground)", marginTop: 2 }}>
            {dash(run.result.draft.hypothesis)}
          </div>
        </div>
      )}
      <div style={{ display: "flex", gap: 18, flexWrap: "wrap", marginTop: 10, fontSize: "0.72rem", fontFamily: ff(lang) }}>
        <div><span style={labelStyle}>{t.evidenceCount}</span>{" "}
          <b style={{ fontFamily: "var(--font-mono)" }}>{evidenceTotal !== null ? evidenceTotal : "—"}</b></div>
        <div><span style={labelStyle}>{t.experiments}</span>{" "}
          <b style={{ fontFamily: "var(--font-mono)" }}>—</b></div>
      </div>
      <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), marginTop: 8 }}>
        <span style={labelStyle}>{t.nextStep}</span>
        <div style={{ marginTop: 2 }}>{nextStep}</div>
      </div>
      {m.note && (
        <div style={{ marginTop: 4, fontSize: "0.68rem", fontFamily: ff(lang), color: "#f59e0b" }}>{m.note}</div>
      )}
      {m.package && (
        <div style={{ marginTop: 4, fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
          {dash(m.package.title)} · L{m.package.backed_trust ?? "—"}
        </div>
      )}
    </Card>
  );
}

function RouterCard({ r, lang, t }: {
  r: IntelligenceRouterView; lang: Language; t: Record<string, string>;
}) {
  const chipStyle: React.CSSProperties = {
    fontSize: "0.6rem", fontFamily: "var(--font-mono)",
    color: "var(--muted-foreground)", background: "var(--muted)",
    border: "1px solid var(--border)", padding: "2px 6px", borderRadius: 8,
  };
  return (
    <Card>
      <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8, flexWrap: "wrap" }}>
        <span style={{ fontSize: "0.78rem", fontFamily: ff(lang), fontWeight: 600 }}>{t.routerTitle}</span>
        <StateChip
          label={r.probe.reachable ? "reachable" : "unreachable"}
          color={r.probe.reachable ? "#22c55e" : "#64748b"}
        />
        <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
          {t.routerProbe} · {t.routerModels}: {r.probe.model_count} · {t.routerConfigured}: {dash(r.configured_model)}
        </span>
      </div>
      <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap", marginBottom: 8 }}>
        <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{t.routerTiers}:</span>
        {r.tiers.map((tier) => (
          <span key={tier} style={chipStyle}>{tier}</span>
        ))}
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{t.routerRoutes}</span>
        {r.routes.map((route) => (
          <div key={route.task_class} style={{ display: "flex", gap: 10, fontSize: "0.72rem", fontFamily: ff(lang), flexWrap: "wrap" }}>
            <span style={{ fontFamily: "var(--font-mono)", color: "var(--foreground)", minWidth: 76 }}>{route.task_class}</span>
            <span style={{ color: "var(--muted-foreground)" }}>{route.tier}</span>
            <span style={{ fontFamily: "var(--font-mono)" }}>{dash(route.model)}</span>
            <span style={{ color: "var(--muted-foreground)" }}>({route.source})</span>
          </div>
        ))}
      </div>
      <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 8 }}>
        {t.cloudFallback}: {r.cloud_fallback.wired ? t.cloudWired : t.cloudNotWired} — {r.cloud_fallback.note}
      </div>
    </Card>
  );
}
