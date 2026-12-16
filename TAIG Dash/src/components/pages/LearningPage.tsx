import { useEffect, useState } from "react";
import type {
  Language,
  LearningExperience,
  LearningGenerationProposal,
} from "../../types";
import { Card, PageHeader, SectionLabel, StateChip, Btn, Tab, ff, fd, isRtl } from "../ui/shared";
import { EmptyState, ErrorState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";
import type { DeviceResult, DeviceScorecards } from "../../lib/api";

const XP_COLORS: Record<LearningExperience["type"], string> = {
  mistake: "#ef4444",
  lesson: "#f59e0b",
  win: "#22c55e",
  pattern: "#3b82f6",
};

const XP_LABEL: Record<LearningExperience["type"], [string, string]> = {
  mistake: ["Mistake", "خطأ"],
  lesson: ["Lesson", "درس"],
  win: ["Win", "ربح"],
  pattern: ["Pattern", "نمط"],
};

const IMPACT_LABEL: Record<LearningExperience["impact"], [string, string]> = {
  low: ["Low", "منخفض"],
  medium: ["Medium", "متوسط"],
  high: ["High", "مرتفع"],
};

const PRIORITY_LABEL: Record<string, [string, string]> = {
  now: ["Act now", "عالِج الآن"],
  review: ["Review", "مراجعة"],
  later: ["Later", "لاحقاً"],
};

const PRIORITY_COLOR: Record<string, string> = {
  now: "#ef4444",
  review: "#f59e0b",
  later: "#6b7280",
};

const SIGNAL_COLOR: Record<string, string> = {
  ok: "#22c55e",
  watch: "#f59e0b",
  alert: "#ef4444",
};

const QUALITY_COLOR: Record<string, string> = {
  ok: "#22c55e",
  healthy: "#22c55e",
  watch: "#f59e0b",
  degraded: "#f59e0b",
  warning: "#f59e0b",
  alert: "#ef4444",
  down: "#ef4444",
  error: "#ef4444",
};

const SCORECARD_STAGES = [
  "signal", "gates", "order", "fill", "management", "exit", "settlement",
] as const;

const STAGE_LABEL: Record<string, [string, string]> = {
  signal: ["Signal", "الإشارة"],
  gates: ["Gates", "البوابات"],
  order: ["Order", "الأمر"],
  fill: ["Fill", "الملء"],
  management: ["Management", "الإدارة"],
  exit: ["Exit", "الخروج"],
  settlement: ["Settlement", "التسوية"],
};

const VERDICT_LABEL: Record<string, [string, string]> = {
  as_designed: ["As designed", "كما صُمم"],
  deviation_named: ["Deviation", "انحراف مسمى"],
  unmeasurable_named: ["Unmeasurable", "غير قابل للقياس"],
};

const VERDICT_COLOR: Record<string, string> = {
  as_designed: "#22c55e",
  deviation_named: "#ef4444",
  unmeasurable_named: "#c9a227",
};

type DraftActionState = {
  busy?: "building" | "validating";
  strategyId?: string;
  stage?: string;
  validation?: { passed: boolean; stage: string; trades: number };
  error?: string;
};

const UI: Record<string, Record<string, string>> = {
  en: {
    recordsTab: "Experience Records",
    splitTab: "Learning Split",
    driftTab: "Register Drift",
    autonomousTab: "Autonomous Ops",
    recommendationsTab: "Recommended Research",
    scorecardsTab: "Execution Scorecards",
    agenticTab: "Agentic Teams",
    agenticTitle: "Agentic AI teams — shadow phase",
    agenticHint:
      "Six teams with written bounded authority observe and write a documented audit log only — no live effect, no trading from the browser, governance never on the cloud. A decision is the owner tap alone; December accounts are monitor-only.",
    loadingAgentic: "Reading the shadow team log…",
    emptyAgenticTitle: "No shadow messages yet",
    emptyAgenticHint:
      "Messages appear after a team records one with an evidence reference; none are invented here.",
    errorAgenticTitle: "Shadow teams unreachable",
    errorAgenticHint:
      "The surface reads the shadow route and it could not be reached.",
    disabledAgenticTitle: "Agentic team is disabled",
    disabledAgenticHint:
      "The flag is off on this deployment, so no message is recorded and no team acts; this is a named state, not zero work.",
    agenticShadowLabel: "Shadow · no live effect",
    agenticOwnsLabel: "Owns",
    agenticNeverLabel: "Never",
    agenticOutputLabel: "Output",
    agenticGapLabel: "Named gap",
    agenticLiveLabel: "Live components",
    agenticDepartmentsLabel: "Departments",
    agenticWaitingTitle: "Waiting for the owner",
    agenticNoWaiting: "No decision pack is waiting.",
    agenticLogTitle: "Documented audit log",
    agenticEvidenceLabel: "Evidence",
    agenticResourceLabel: "Resource guard",
    agenticEmploymentTitle: "Specialist employment — propose-only",
    agenticSpecialistLabel: "Specialist",
    breadthTab: "Edge Breadth",
    breadthTitle: "Edge breadth — simulation proposals",
    breadthHint:
      "Parallel breadth cells measured net of costs persist as simulation proposals only — no promotion, no clearance; the live-stream simulation gate stays mandatory, then governance decides. December symbols never appear here.",
    loadingBreadth: "Reading edge-breadth proposals…",
    emptyBreadthTitle: "No simulation proposals yet",
    emptyBreadthHint:
      "Proposals appear after a measured cell meets the registered floor; none are invented here.",
    errorBreadthTitle: "Edge breadth unreachable",
    errorBreadthHint:
      "The surface reads the edge-breadth route and it could not be reached.",
    disabledBreadthTitle: "Edge breadth is disabled",
    disabledBreadthHint:
      "The flag is off on this deployment, so no cell is measured; this is a named state, not zero proposals.",
    breadthProposeOnlyLabel: "Propose only · no live effect",
    breadthNextGateLabel: "Next gate",
    breadthCellLabel: "Cell",
    identityTab: "Device Identity",
    identityTitle: "Device identity — provisioned owners",
    identityHint:
      "Identity is defined in the cloud and provisioned on the device by alias only — never a credential, live consent or clearance. The cloud never governs; a provisioned owner starts monitoring-only.",
    loadingIdentity: "Reading device-identity owners…",
    emptyIdentityTitle: "No provisioned owners yet",
    emptyIdentityHint:
      "Owners appear after an audited provisioning step; none are invented here.",
    errorIdentityTitle: "Device identity unreachable",
    errorIdentityHint:
      "The surface reads the device-identity route and it could not be reached.",
    disabledIdentityTitle: "Device identity provisioning is disabled",
    disabledIdentityHint:
      "The flag is off on this deployment, so no owner is provisioned; this is a named state, not zero owners.",
    identityMonitoringLabel: "Monitoring only · no live effect",
    identityOwnersTitle: "Provisioned owners",
    identitySyncTitle: "Sync queue",
    identityAuditTitle: "Provisioning audit",
    identityPendingLabel: "pending",
    identityCapLabel: "Account cap",
    identityGenerationLabel: "Generation",
    scorecardsTitle: "Per-execution scorecards",
    scorecardsHint:
      "One card per settled trade for the selected account only — totals are never combined. Alerts are visibility only; governance alone decides. December accounts are monitor-only.",
    scorecardAccountLabel: "Account",
    loadingScorecards: "Reading execution scorecards…",
    emptyScorecardsTitle: "No scorecards yet",
    emptyScorecardsHint:
      "Cards appear after a paper close or a settled recommendation for this account; none are invented here.",
    errorScorecardsTitle: "Scorecards unreachable",
    errorScorecardsHint:
      "The surface reads the device scorecards route for the selected account and it could not be reached.",
    disabledScorecardsTitle: "Per-execution learning is disabled",
    disabledScorecardsHint:
      "The flag is off on this deployment, so no card is recorded; this is a named state, not zero trades.",
    decemberMonitorLabel: "December · monitor only",
    visibilityOnlyLabel: "Visibility only",
    safetyAlertsTitle: "Immediate safety alerts",
    noSafetyAlerts: "No immediate safety alert on these cards.",
    patternAlertsTitle: "Pattern alerts",
    insufficientSampleLabel: "Insufficient sample — not evidence yet",
    tradesInWindowLabel: "trades in window",
    deviationsLabel: "Deviations",
    unmeasurableLabel: "Unmeasurable stages",
    modeLabel: "Mode",
    recordsCount: "Experience Records",
    researchCount: "Research Learnings",
    executionCount: "Execution Learnings",
    driftWatch: "Drift Watch",
    researchTrack: "Research learning",
    executionTrack: "Execution learning",
    strategiesLabel: "Strategies",
    byRegimeLabel: "Edge by regime",
    bySessionLabel: "Edge by session",
    winRateLabel: "Win Rate",
    expectedValueLabel: "Expected Value",
    profitFactorLabel: "Profit Factor",
    storageLabel: "Storage",
    noteLabel: "Split note",
    winsLabel: "Wins",
    lossesLabel: "Losses",
    netPnlLabel: "Net PnL",
    avgPnlLabel: "Avg PnL",
    avgSlippageLabel: "Avg Slippage",
    avgDelayLabel: "Avg Delay",
    avgFeesLabel: "Avg Fees",
    fillCountLabel: "Fills",
    errorCountsLabel: "Error counts",
    observedLabel: "Observations",
    baselineLabel: "Baseline",
    currentLabel: "Current",
    reasonsLabel: "Reasons",
    watchedLabel: "Watched",
    alertsLabel: "Alerts",
    watchLabel: "Watch",
    quarantineLabel: "Quarantine proposals",
    contractLabel: "Contract",
    signalsLabel: "Signals",
    bannerTitle: "Recommendation ≠ Authorization",
    bannerBody:
      "Research drafts can be registered and tested here after confirmation. A passing test reaches Candidate only; governance controls later stages, and no action here places trades. Every recommendation enters the RESEARCH → VALIDATION → GOVERNANCE rail before anything changes.",
    splitTitle: "Tracked learnings",
    driftTitle: "Market drift register",
    recommTitle: "Recommended research",
    splitHint:
      "Research learning reads the Strategy Lab observation corpus; execution learning reads the filled Experience Ledger. The two tracks are separate stores and are never merged.",
    generationTitle: "Learning-driven experiment drafts",
    generationHint:
      "Draft variants are derived from qualified out-of-sample results. They are not registered or tradable and require fresh validation.",
    generationNeedsEvidence:
      "Draft generation requires MT5 data, modeled costs, and a passing source-strategy validation.",
    generationUnavailableHint:
      "This API server does not expose draft generation yet. Restart it with the current code to enable this panel.",
    generationReasonMt5: "Run the source experiment on real MT5 data; synthetic and CSV runs cannot seed drafts.",
    generationReasonCost: "The source run must include a positive modeled cost in R per trade.",
    generationReasonCount: "The source run must include a positive candle count.",
    generationReasonOffset: "The MT5 source offset must be zero or greater.",
    generationReasonNoBuckets: "No positive, passing OOS session/regime bucket has enough samples yet.",
    generationEmpty: "No qualified OOS session/regime buckets are ready to seed a draft.",
    generationEmptyDetails:
      "No draft: {qualified} qualified bucket(s); {small} below the sample minimum; {nonPositive} with non-positive OOS EV; {unsupported} observations in unsupported sessions.",
    generationEligible: "DRAFTS ELIGIBLE",
    generationBlocked: "NO QUALIFIED INPUT",
    draftOnly: "DRAFT · NOT REGISTERED",
    sourceStrategyLabel: "Source strategy",
    bucketLabel: "OOS bucket",
    oosSamplesLabel: "OOS samples",
    oosEvLabel: "OOS EV",
    registerResearch: "Register in Research",
    registeringResearch: "Registering…",
    testInResearch: "Test in Research",
    testingInResearch: "Testing…",
    registerConfirm:
      "Register this draft in the Research registry and persist its factory spec? This does not place trades.",
    validateConfirm:
      "Run this draft through MT5 validation using {count} M1 bars starting at historical offset {start}, at {cost}R modeled cost? This writes validation observations and may move it from Research to Candidate. It sends no trades.",
    validationOverlapWarning:
      "This validation window is non-overlapping but precedes the source window; it is not a forward future holdout.",
    registeredAtResearch: "Registered at Research",
    validationResult: "Validation",
    passed: "Passed",
    notPassed: "Not passed",
    tradeCount: "Trades",
    actionFailed: "The research action failed.",
    loadingSplit: "Reading the learning split…",
    loadingDrift: "Reading the drift register…",
    loadingRecom: "Reading recommendations…",
    emptySplitTitle: "Nothing learned yet",
    emptySplitHint:
      "The split reports only what the live stores hold — no research or execution record is invented here.",
    emptyDriftTitle: "No drift watched",
    emptyDriftHint:
      "Every strategy in the register is either healthy or carrying a live watch count; none are invented here.",
    emptyRecommTitle: "No recommendations pending",
    emptyRecommHint:
      "Recommendations come from the live opportunity board and governance vetoes; none are invented here.",
    errorSplitTitle: "Learning split unreachable",
    errorSplitHint: "The split reads /learning/split and it could not be reached.",
    errorDriftTitle: "Drift register unreachable",
    errorDriftHint: "The register reads /monitoring/drift and it could not be reached.",
    errorRecomTitle: "Recommendations unreachable",
    errorRecomHint: "The list reads /recommendations and it could not be reached.",
    errorRecordsTitle: "Experience records unreachable",
    errorRecordsHint: "The records read /learning/experiences and it could not be reached.",
    emptyRecordsTitle: "No experiences recorded yet",
    emptyRecordsHint:
      "No live ledger record exists — run a market exercise before the runtime writes one.",
    qualityTab: "Data Quality",
    reviewTab: "Review Queue",
    qualityTitle: "Ledger data quality",
    reviewTitle: "Promotion review queue",
    qualityHint:
      "Ledger integrity by area — every area status comes straight from the live /monitoring/quality check and nothing is inferred.",
    reviewHint:
      "The live ReviewLoop queue. If the opt-in Autonomous Operations loop is running, it may apply eligible transitions; this page never triggers changes.",
    qualityStatusLabel: "Overall",
    generatedLabel: "Generated",
    areasLabel: "Areas",
    queuedLabel: "item(s) queued",
    safeLabel: "safe",
    promoteLabel: "promote",
    kindLabel: "Kind",
    transitionLabel: "Transition",
    eligibleLabel: "Eligible",
    engineLabel: "Engine",
    runningLabel: "running",
    idleLabel: "idle",
    loadingQuality: "Reading data quality…",
    loadingReview: "Reading the review queue…",
    emptyQualityTitle: "No quality areas reported",
    emptyQualityHint:
      "The surface reports only the areas the live quality check holds; none are invented here.",
    emptyReviewTitle: "Nothing needs review",
    emptyReviewHint:
      "The queue reports only the promotions and quarantines the live monitor proposes; none are invented here.",
    errorQualityTitle: "Data quality unreachable",
    errorQualityHint: "The surface reads /monitoring/quality and it could not be reached.",
    errorReviewTitle: "Review queue unreachable",
    errorReviewHint: "The queue reads /monitoring/review and it could not be reached.",
    autonomousTitle: "Autonomous review loop",
    autonomousHint:
      "Read-only status of the existing opt-in loop. It may apply eligible transitions through ReviewLoop; this page does not start, stop, or trigger a cycle.",
    loadingAutonomous: "Reading autonomous status…",
    errorAutonomousTitle: "Autonomous status unreachable",
    errorAutonomousHint: "The surface reads /ops/autonomous/status and it could not be reached.",
    enabledLabel: "Opt-in",
    enabledState: "enabled",
    disabledState: "disabled",
    intervalLabel: "Interval",
    cyclesLabel: "Cycles",
    appliedTotalLabel: "Applied total",
    lastCycleLabel: "Last cycle",
    noCycleTitle: "No cycle recorded",
    noCycleHint: "The status endpoint has not recorded a cycle yet.",
    lastErrorLabel: "Last cycle error",
    reportedErrorsLabel: "Recent loop errors",
    noReportedErrors: "No recent loop errors reported.",
    appliedLabel: "Applied",
    deferredLabel: "Deferred",
    refusedLabel: "Refused",
    queueCountLabel: "Queued",
    authority:
      "Learning data is read-only until you explicitly register or test a draft. These actions never place trades or grant trade authority.",
    accountsLabel: "/learning/split · /monitoring/drift · /monitoring/quality · /monitoring/review · /recommendations · /ops/autonomous/status",
  },
  ar: {
    recordsTab: "سجلات الخبرة",
    splitTab: "تقسيم التعلم",
    driftTab: "سجل الانجراف",
    autonomousTab: "العمليات الذاتية",
    recommendationsTab: "البحث الموصى به",
    scorecardsTab: "بطاقات تقييم التنفيذ",
    agenticTab: "فرق الوكلاء",
    agenticTitle: "فرق Agentic AI — المرحلة الظلية",
    agenticHint:
      "ستة فرق بسلطة محدودة مكتوبة تراقب وتكتب سجل تدقيق موثقاً فقط — بلا أثر حي، بلا تداول من المتصفح، وحوكمة لا تكون على السحابة أبداً. القرار نقرة المالك وحده؛ وحسابات ديسمبر رصد فقط.",
    loadingAgentic: "جارٍ قراءة سجل الفرق الظلي…",
    emptyAgenticTitle: "لا رسائل ظلية بعد",
    emptyAgenticHint:
      "تظهر الرسائل بعد أن يسجل فريق واحدة بمرجع دليل؛ لا شيء يُخترع هنا.",
    errorAgenticTitle: "الفرق الظلية غير قابلة للوصول",
    errorAgenticHint:
      "يقرأ السطح مسار الظل ولم يمكن الوصول إليه.",
    disabledAgenticTitle: "فريق الوكلاء معطّل",
    disabledAgenticHint:
      "العلم مطفأ في هذا النشر فلا تُسجل رسالة ولا يتصرف فريق؛ هذه حالة مسماة لا صفر عمل.",
    agenticShadowLabel: "ظلي · بلا أثر حي",
    agenticOwnsLabel: "يملك",
    agenticNeverLabel: "لا يملك أبداً",
    agenticOutputLabel: "المخرج",
    agenticGapLabel: "الفجوة المسماة",
    agenticLiveLabel: "المكونات الحية",
    agenticDepartmentsLabel: "الأقسام",
    agenticWaitingTitle: "بانتظار المالك",
    agenticNoWaiting: "لا حزمة قرار تنتظر.",
    agenticLogTitle: "سجل التدقيق الموثق",
    agenticEvidenceLabel: "الدليل",
    agenticResourceLabel: "حارس الموارد",
    agenticEmploymentTitle: "التوظيف المتخصص — اقتراح فقط",
    agenticSpecialistLabel: "المتخصص",
    breadthTab: "اتساع الحافة",
    breadthTitle: "اتساع الحافة — اقتراحات المحاكاة",
    breadthHint:
      "خلايا الاتساع المتوازي المقاسة صافي التكاليف تُحفظ اقتراحات محاكاة فقط — بلا ترقية ولا تصريح؛ بوابة محاكاة البث الحي إلزامية ثم تقرر الحوكمة. رموز ديسمبر لا تظهر هنا أبداً.",
    loadingBreadth: "جارٍ قراءة اقتراحات اتساع الحافة…",
    emptyBreadthTitle: "لا اقتراحات محاكاة بعد",
    emptyBreadthHint:
      "تظهر الاقتراحات بعد أن تجتاز خلية مقاسة الأرضية المسجلة؛ لا يُخترع شيء هنا.",
    errorBreadthTitle: "اتساع الحافة غير متاح",
    errorBreadthHint:
      "يقرأ السطح مسار اتساع الحافة ولم يمكن الوصول إليه.",
    disabledBreadthTitle: "اتساع الحافة معطّل",
    disabledBreadthHint:
      "العلم مطفأ في هذا النشر فلا تُقاس خلية؛ هذه حالة مسماة لا صفر اقتراحات.",
    breadthProposeOnlyLabel: "اقتراح فقط · بلا أثر حي",
    breadthNextGateLabel: "البوابة التالية",
    breadthCellLabel: "الخلية",
    identityTab: "هوية الجهاز",
    identityTitle: "هوية الجهاز — المالكون المهيأون",
    identityHint:
      "تُعرّف الهوية في السحابة وتُهيأ على الجهاز بالاسم المستعار فقط — أبداً اعتماد أو موافقة حية أو تصريح. السحابة لا تحكم أبداً؛ والمالك المهيأ يبدأ رصداً فقط.",
    loadingIdentity: "جارٍ قراءة مالكي هوية الجهاز…",
    emptyIdentityTitle: "لا مالكون مهيأون بعد",
    emptyIdentityHint:
      "يظهر المالكون بعد خطوة تهيئة مدققة؛ لا يُخترع شيء هنا.",
    errorIdentityTitle: "هوية الجهاز غير متاحة",
    errorIdentityHint:
      "يقرأ السطح مسار هوية الجهاز ولم يمكن الوصول إليه.",
    disabledIdentityTitle: "تهيئة هوية الجهاز معطّلة",
    disabledIdentityHint:
      "العلم مطفأ في هذا النشر فلا يُهيأ مالك؛ هذه حالة مسماة لا صفر مالكين.",
    identityMonitoringLabel: "رصد فقط · بلا أثر حي",
    identityOwnersTitle: "المالكون المهيأون",
    identitySyncTitle: "قائمة المزامنة",
    identityAuditTitle: "تدقيق التهيئة",
    identityPendingLabel: "معلّق",
    identityCapLabel: "سقف الحسابات",
    identityGenerationLabel: "الجيل",
    scorecardsTitle: "بطاقات التقييم عند كل تنفيذ",
    scorecardsHint:
      "بطاقة لكل صفقة مسوّاة للحساب المحدد فقط — الإجماليات لا تُجمع أبداً. التنبيهات رؤية فقط والحوكمة وحدها تقرر. حسابات ديسمبر رصد فقط.",
    scorecardAccountLabel: "الحساب",
    loadingScorecards: "جارٍ قراءة بطاقات التقييم…",
    emptyScorecardsTitle: "لا بطاقات بعد",
    emptyScorecardsHint:
      "تظهر البطاقات بعد إغلاق ورقي أو تسوية توصية لهذا الحساب؛ لا شيء يُخترع هنا.",
    errorScorecardsTitle: "البطاقات غير قابلة للوصول",
    errorScorecardsHint:
      "يقرأ السطح مسار بطاقات الجهاز للحساب المحدد ولم يمكن الوصول إليه.",
    disabledScorecardsTitle: "التعلم عند كل تنفيذ معطّل",
    disabledScorecardsHint:
      "العلم مطفأ في هذا النشر فلا تُسجل بطاقة؛ هذه حالة مسماة لا صفر صفقات.",
    decemberMonitorLabel: "ديسمبر · رصد فقط",
    visibilityOnlyLabel: "رؤية فقط",
    safetyAlertsTitle: "تنبيهات سلامة فورية",
    noSafetyAlerts: "لا تنبيه سلامة فوري على هذه البطاقات.",
    patternAlertsTitle: "تنبيهات النمط",
    insufficientSampleLabel: "عينة غير كافية — ليست دليلاً بعد",
    tradesInWindowLabel: "صفقة في النافذة",
    deviationsLabel: "الانحرافات",
    unmeasurableLabel: "مراحل غير قابلة للقياس",
    modeLabel: "الوضع",
    recordsCount: "سجلات الخبرة",
    researchCount: "تعلم البحث",
    executionCount: "تعلم التنفيذ",
    driftWatch: "مراقبة الانجراف",
    researchTrack: "تعلم البحث",
    executionTrack: "تعلم التنفيذ",
    strategiesLabel: "الاستراتيجيات",
    byRegimeLabel: "الحافة حسب النظام",
    bySessionLabel: "الحافة حسب الجلسة",
    winRateLabel: "نسبة الربح",
    expectedValueLabel: "القيمة المتوقعة",
    profitFactorLabel: "معامل الربح",
    storageLabel: "التخزين",
    noteLabel: "ملاحظة التقسيم",
    winsLabel: "الربح",
    lossesLabel: "الخسارة",
    netPnlLabel: "صافي الربح",
    avgPnlLabel: "متوسط الربح",
    avgSlippageLabel: "متوسط الانزلاق",
    avgDelayLabel: "متوسط التأخير",
    avgFeesLabel: "متوسط الرسوم",
    fillCountLabel: "عمليات التنفيذ",
    errorCountsLabel: "عدد الأخطاء",
    observedLabel: "الملاحظات",
    baselineLabel: "خط الأساس",
    currentLabel: "الحالي",
    reasonsLabel: "الأسباب",
    watchedLabel: "مُراقَب",
    alertsLabel: "تنبيهات",
    watchLabel: "مراقبة",
    quarantineLabel: "مقترحات العزل",
    contractLabel: "العقد",
    signalsLabel: "الإشارات",
    bannerTitle: "التوصية لا تمنح صلاحية",
    bannerBody:
      "يمكن تسجيل مسودات البحث واختبارها هنا بعد التأكيد. الاختبار الناجح يصل إلى مرحلة المرشح فقط؛ الحوكمة تتحكم في المراحل اللاحقة، ولا يرسل أي إجراء هنا صفقات. كل توصية تمر عبر RESEARCH → VALIDATION → GOVERNANCE قبل أي تغيير.",
    splitTitle: "التعلمات المتتبّعة",
    driftTitle: "سجل انجراف السوق",
    recommTitle: "البحث الموصى به",
    splitHint:
      "تعلم البحث يقرأ مستودع ملاحظات مختبر الاستراتيجية؛ وتعلم التنفيذ يقرأ سجل الخبرة المكتمل. المساران مخزنان منفصلان ولا يُدمجان أبداً.",
    generationTitle: "مسودات تجارب من التعلّم",
    generationHint:
      "تُشتق النسخ المقترحة من نتائج مؤهلة خارج العينة. لا تُسجّل ولا تُتداول، وتتطلب تحققًا جديدًا.",
    generationNeedsEvidence:
      "يتطلب توليد المسودات بيانات MT5 وتكاليف محسوبة واجتياز تحقق الاستراتيجية المصدر.",
    generationUnavailableHint:
      "خادم API الحالي لا يعرض توليد المسودات بعد. أعد تشغيله بالنسخة الحالية لتفعيل هذا القسم.",
    generationReasonMt5: "شغّل التجربة المصدرية على بيانات MT5 حقيقية؛ البيانات الاصطناعية وCSV لا تؤهل المسودات.",
    generationReasonCost: "يجب أن تتضمن التجربة المصدرية تكلفة محسوبة موجبة بوحدة R لكل صفقة.",
    generationReasonCount: "يجب أن تحتوي التجربة المصدرية على عدد شموع موجب.",
    generationReasonOffset: "يجب أن تكون إزاحة مصدر MT5 صفرًا أو أكبر.",
    generationReasonNoBuckets: "لا توجد بعد مجموعة جلسة/نظام سوق موجبة واجتازت التحقق خارج العينة وبها عينات كافية.",
    generationEmpty: "لا توجد مجموعات جلسة/نظام سوق خارج العينة مؤهلة لبناء مسودة.",
    generationEmptyDetails:
      "لا توجد مسودة: {qualified} مجموعة مؤهلة؛ {small} دون الحد الأدنى للعينات؛ {nonPositive} بعائد OOS غير موجب؛ واستُبعدت {unsupported} ملاحظة لجلسات غير مدعومة.",
    generationEligible: "مسودات مؤهلة",
    generationBlocked: "مدخلات غير مؤهلة",
    draftOnly: "مسودة · غير مسجّلة",
    sourceStrategyLabel: "الاستراتيجية المصدر",
    bucketLabel: "مجموعة خارج العينة",
    oosSamplesLabel: "عينات خارج العينة",
    oosEvLabel: "العائد المتوقع خارج العينة",
    registerResearch: "تسجيل في البحث",
    registeringResearch: "جارٍ التسجيل…",
    testInResearch: "اختبار في البحث",
    testingInResearch: "جارٍ الاختبار…",
    registerConfirm:
      "هل تريد تسجيل هذه المسودة في سجل البحث وحفظ مواصفتها؟ لن تُرسل أي صفقة.",
    validateConfirm:
      "تشغيل تحقق MT5 لهذه المسودة على {count} شمعة M1 بدءًا من الإزاحة التاريخية {start} وبتكلفة محسوبة {cost}R؟ سيكتب ملاحظات تحقق وقد ينقلها من البحث إلى المرشح. لن تُرسل أي صفقة.",
    validationOverlapWarning:
      "نافذة التحقق غير متداخلة لكنها أقدم من نافذة المصدر؛ لذلك ليست عينة مستقبلية مستقلة زمنيًا.",
    registeredAtResearch: "مسجلة في البحث",
    validationResult: "نتيجة التحقق",
    passed: "اجتازت",
    notPassed: "لم تجتز",
    tradeCount: "الصفقات",
    actionFailed: "فشل إجراء البحث.",
    loadingSplit: "جارٍ قراءة تقسيم التعلم…",
    loadingDrift: "جارٍ قراءة سجل الانجراف…",
    loadingRecom: "جارٍ قراءة التوصيات…",
    emptySplitTitle: "لم يُتعلَّم شيء بعد",
    emptySplitHint: "التقسيم لا يعرض إلا ما تحمله المستودعات الحية — لا يُختلَق أي سجل هنا.",
    emptyDriftTitle: "لا انجراف مُراقَب",
    emptyDriftHint: "كل استراتيجية في السجل إما سليمة أو تحمل عدد مراقبة حيّ — لا شيء مُختلَق.",
    emptyRecommTitle: "لا توصيات معلّقة",
    emptyRecommHint: "التوصيات تأتي من لوحة الفرص ومن رفضات الحوكمة — لا شيء مُختلَق هنا.",
    errorSplitTitle: "تقسيم التعلم غير متاح",
    errorSplitHint: "السطح يقرأ /learning/split ويتعذر الوصول إليه.",
    errorDriftTitle: "سجل الانجراف غير متاح",
    errorDriftHint: "السجل يقرأ /monitoring/drift ويتعذر الوصول إليه.",
    errorRecomTitle: "التوصيات غير متاحة",
    errorRecomHint: "القائمة تقرأ /recommendations ويتعذر الوصول إليها.",
    errorRecordsTitle: "سجلات الخبرة غير متاحة",
    errorRecordsHint: "السجلات تقرأ /learning/experiences ويتعذر الوصول إليها.",
    emptyRecordsTitle: "لا تجارب مسجّلة بعد",
    emptyRecordsHint: "لا يوجد سجل حي — نفّذ تمريناً سوقياً قبل أن يكتبه المحرك.",
    qualityTab: "جودة البيانات",
    reviewTab: "طابور المراجعة",
    qualityTitle: "جودة بيانات السجل",
    reviewTitle: "طابور مراجعة الترقيات",
    qualityHint:
      "سلامة السجل حسب المنطقة — كل حالة منطقة تأتي مباشرةً من فحص /monitoring/quality الحي ولا شيء يُستنتج.",
    reviewHint:
      "طابور ReviewLoop الحي. إذا كانت حلقة العمليات الذاتية مفعّلة، فقد تطبّق الانتقالات المؤهلة؛ هذه الصفحة لا تطلق أي تغيير.",
    qualityStatusLabel: "الإجمالي",
    generatedLabel: "أُنشئ",
    areasLabel: "المناطق",
    queuedLabel: "عنصر في الطابور",
    safeLabel: "آمن",
    promoteLabel: "ترقية",
    kindLabel: "النوع",
    transitionLabel: "الانتقال",
    eligibleLabel: "مؤهل",
    engineLabel: "المحرك",
    runningLabel: "يعمل",
    idleLabel: "متوقف",
    loadingQuality: "جارٍ قراءة جودة البيانات…",
    loadingReview: "جارٍ قراءة طابور المراجعة…",
    emptyQualityTitle: "لا مناطق جودة مُبلَّغة",
    emptyQualityHint: "السطح لا يعرض إلا المناطق التي يحملها فحص الجودة الحي؛ لا شيء مُختلَق هنا.",
    emptyReviewTitle: "لا شيء يحتاج مراجعة",
    emptyReviewHint: "الطابور لا يعرض إلا الترقيات والعزل التي يقترحها المراقب الحي؛ لا شيء مُختلَق هنا.",
    errorQualityTitle: "جودة البيانات غير متاحة",
    errorQualityHint: "السطح يقرأ /monitoring/quality ويتعذر الوصول إليه.",
    errorReviewTitle: "طابور المراجعة غير متاح",
    errorReviewHint: "الطابور يقرأ /monitoring/review ويتعذر الوصول إليه.",
    autonomousTitle: "حلقة المراجعة الذاتية",
    autonomousHint:
      "حالة للقراءة فقط للحلقة الحالية ذات التفعيل الاختياري. قد تطبّق الانتقالات المؤهلة عبر ReviewLoop؛ هذه الصفحة لا تبدأ الحلقة أو توقفها أو تطلق دورة.",
    loadingAutonomous: "جارٍ قراءة حالة التشغيل الذاتي…",
    errorAutonomousTitle: "حالة التشغيل الذاتي غير متاحة",
    errorAutonomousHint: "السطح يقرأ /ops/autonomous/status ويتعذر الوصول إليه.",
    enabledLabel: "التفعيل الاختياري",
    enabledState: "مفعّل",
    disabledState: "معطّل",
    intervalLabel: "الفاصل",
    cyclesLabel: "الدورات",
    appliedTotalLabel: "إجمالي ما طُبّق",
    lastCycleLabel: "آخر دورة",
    noCycleTitle: "لا توجد دورة مسجّلة",
    noCycleHint: "لم تسجّل نقطة الحالة دورةً بعد.",
    lastErrorLabel: "خطأ آخر دورة",
    reportedErrorsLabel: "أخطاء الحلقة الأخيرة",
    noReportedErrors: "لا توجد أخطاء حديثة مُبلّغ عنها.",
    appliedLabel: "طُبّق",
    deferredLabel: "مؤجّل",
    refusedLabel: "مرفوض",
    queueCountLabel: "في الطابور",
    authority:
      "بيانات التعلم للقراءة فقط حتى تسجل مسودة أو تختبرها صراحةً. هذه الإجراءات لا ترسل صفقات ولا تمنح صلاحية تداول.",
    accountsLabel: "/learning/split · /monitoring/drift · /monitoring/quality · /monitoring/review · /recommendations · /ops/autonomous/status",
  },
};

export default function LearningPage({ lang }: { lang: Language }) {
  const [tab, setTab] = useState("records");
  const [version, setVersion] = useState(0);
  const [draftActions, setDraftActions] = useState<Record<string, DraftActionState>>({});
  const rtl = isRtl(lang);
  const t = UI[lang];
  const { data: xps, source } = useData(() => api.getExperiences(), version);
  const xpsLive = source === "live";
  const { data: split, source: splitSource } = useData(() => api.getLearningSplit(), version);
  const splitLive = splitSource === "live";
  const { data: drift, source: driftSource } = useData(() => api.getMonitoringDrift(), version);
  const driftLive = driftSource === "live";
  const { data: recoms, source: recomSource } = useData(() => api.getRecommendations(), version);
  const recomLive = recomSource === "live";
  const { data: quality, source: qualitySource } = useData(() => api.getMonitoringQuality(), version);
  const qualityLive = qualitySource === "live";
  const { data: review, source: reviewSource } = useData(() => api.getMonitoringReview(), version);
  const reviewLive = reviewSource === "live";
  const { data: autonomousStatus, source: autonomousSource } = useData(
    () => api.getAutonomousOpsStatus(),
    version,
  );
  const autonomousLive = autonomousSource === "live";
  const accounts = useData(() => api.getAccounts(), version);
  const accountRows = accounts.source === "live" ? (accounts.data ?? []) : [];
  const [scorecardAccountId, setScorecardAccountId] = useState("");
  const [scorecards, setScorecards] =
    useState<DeviceResult<DeviceScorecards> | null>(null);
  const [scorecardsLoading, setScorecardsLoading] = useState(false);
  const selectedScorecardAccount =
    accountRows.find((a) => a.account_id === scorecardAccountId) ??
    accountRows[0];
  useEffect(() => {
    if (!selectedScorecardAccount) {
      setScorecards(null);
      setScorecardsLoading(false);
      return;
    }
    let cancelled = false;
    setScorecardsLoading(true);
    void api.getDeviceScorecards(selectedScorecardAccount.account_id, 50)
      .then((result) => {
        if (cancelled) return;
        setScorecards(result);
        setScorecardsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedScorecardAccount?.account_id, version]);
  const scorecardData = scorecards?.data ?? null;
  const agentic = useData(() => api.getAgenticShadow(), version);
  const agenticData = agentic.source === "live" ? agentic.data : null;
  const breadth = useData(() => api.getEdgeBreadth(), version);
  const breadthData = breadth.source === "live" ? breadth.data : null;
  const identity = useData(() => api.getDeviceIdentity(), version);
  const identityData = identity.source === "live" ? identity.data : null;

  const buildDraft = async (proposal: LearningGenerationProposal) => {
    if (!splitLive) return;
    if (!window.confirm(t.registerConfirm)) return;
    const key = proposal.spec.spec_id;
    setDraftActions((current) => ({
      ...current,
      [key]: { ...current[key], busy: "building", error: undefined },
    }));
    const result = await api.buildLearningDraft(proposal.spec);
    if (result.ok && result.data.ok && result.data.strategy_id) {
      setDraftActions((current) => ({
        ...current,
        [key]: {
          ...current[key],
          busy: undefined,
          strategyId: result.data.strategy_id,
          stage: result.data.stage,
        },
      }));
      setVersion((current) => current + 1);
      return;
    }
    setDraftActions((current) => ({
      ...current,
      [key]: {
        ...current[key],
        busy: undefined,
        error: result.error ?? t.actionFailed,
      },
    }));
  };

  const validateDraft = async (proposal: LearningGenerationProposal) => {
    const key = proposal.spec.spec_id;
    const strategyId = draftActions[key]?.strategyId;
    if (!strategyId || !splitLive) return;
    const confirmText = t.validateConfirm
      .replace("{count}", String(proposal.source_count))
      .replace("{start}", String(proposal.validation_start_pos))
      .replace("{cost}", proposal.source_cost_r.toFixed(2));
    if (!window.confirm(confirmText)) return;
    setDraftActions((current) => ({
      ...current,
      [key]: { ...current[key], busy: "validating", error: undefined },
    }));
    const result = await api.validateLearningDraft(strategyId, {
      source: "mt5",
      count: proposal.source_count,
      start_pos: proposal.validation_start_pos,
      cost_r: proposal.source_cost_r,
    });
    if (result.ok && result.data.ok) {
      setDraftActions((current) => ({
        ...current,
        [key]: {
          ...current[key],
          busy: undefined,
          validation: {
            passed: result.data.result.report.passed,
            stage: result.data.result.stage,
            trades: result.data.result.trades,
          },
        },
      }));
      setVersion((current) => current + 1);
      return;
    }
    setDraftActions((current) => ({
      ...current,
      [key]: {
        ...current[key],
        busy: undefined,
        error: result.error ?? t.actionFailed,
      },
    }));
  };

  const tabs = [
    { id: "records", label: t.recordsTab },
    { id: "split", label: t.splitTab },
    { id: "drift", label: t.driftTab },
    { id: "quality", label: t.qualityTab },
    { id: "review", label: t.reviewTab },
    { id: "autonomous", label: t.autonomousTab },
    { id: "recommendations", label: t.recommendationsTab },
    { id: "scorecards", label: t.scorecardsTab },
    { id: "agentic", label: t.agenticTab },
    { id: "breadth", label: t.breadthTab },
    { id: "identity", label: t.identityTab },
  ];

  const num2 = (x: unknown): string => Number(x ?? 0).toFixed(2);
  const fmtPct = (x: unknown): string => `${(Number(x ?? 0) * 100).toFixed(0)}%`;
  const fmtMs = (x: unknown): string => (x == null ? "—" : `${Number(x).toFixed(0)} ms`);
  const field = (v: unknown): string => (v == null || v === "" ? "—" : String(v));
  const generationReasonText = (reason: string | null): string => {
    const labels: Record<string, string> = {
      mt5_validation_source_required: t.generationReasonMt5,
      positive_modeled_cost_required: t.generationReasonCost,
      positive_source_count_required: t.generationReasonCount,
      non_negative_source_start_pos_required: t.generationReasonOffset,
      no_qualified_oos_buckets: t.generationReasonNoBuckets,
    };
    return (reason && labels[reason]) || field(reason);
  };
  const generationEmptyText = (): string => {
    const diagnostics = generationDrafts?.diagnostics;
    if (!diagnostics) return t.generationEmpty;
    return t.generationEmptyDetails
      .replace("{qualified}", String(diagnostics.qualified_buckets))
      .replace("{small}", String(diagnostics.insufficient_sample_buckets))
      .replace("{nonPositive}", String(diagnostics.non_positive_buckets))
      .replace("{unsupported}", String(diagnostics.unsupported_session_observations));
  };
  const kv = (o: unknown): Array<[string, number]> =>
    (o && typeof o === "object"
      ? Object.entries(o as Record<string, number>).sort((a, b) => b[1] - a[1])
      : []);

  const edgeRows = (edge: Record<string, number> | undefined): Array<[string, number]> => kv(edge);

  const research = splitLive ? split?.research : undefined;
  const execution = splitLive ? split?.execution : undefined;
  const generationDrafts = splitLive
    ? split?.generation_proposals ?? {
        eligible: false,
        reason: "api_upgrade_required",
        proposals: [],
        registered: false as const,
      }
    : undefined;
  const generationApiUnavailable =
    generationDrafts?.reason === "api_upgrade_required";
  const strategies = research?.strategies ?? [];
  const signals = driftLive ? (drift?.signals ?? []) : [];
  const proposals = driftLive ? (drift?.quarantine_proposals ?? []) : [];
  const recommendations = recomLive ? (recoms ?? []) : [];
  const qualityAreas = qualityLive ? Object.entries(quality?.areas ?? {}) : [];
  const reviewItems = reviewLive ? (review?.items ?? []) : [];
  const autonomous = autonomousLive ? autonomousStatus : null;

  const cards = [
    { label: t.recordsCount, value: xpsLive ? String(xps?.length ?? 0) : "—", color: "var(--foreground)" },
    { label: t.researchCount, value: splitLive ? String(research?.count ?? 0) : "—", color: "#3b82f6" },
    { label: t.executionCount, value: splitLive ? String(execution?.count ?? 0) : "—", color: "#f59e0b" },
    { label: t.driftWatch, value: driftLive ? String(drift?.watched ?? 0) : "—", color: "#22c55e" },
  ];

  return (
    <div>
      <PageHeader
        title={rtl ? "مركز التعلم" : "Learning Center"}
        subtitle={rtl ? "كل صفقة تصبح درساً، وكل توصية تمر من الحوكمة." : "Every trade becomes a lesson; every recommendation passes through governance."}
        lang={lang}
      />

      {/* Recommendation ≠ auto-application rail */}
      <Card style={{ borderLeft: "3px solid #f59e0b", borderRight: "none", marginBottom: "1.25rem" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "flex-start", flexWrap: "wrap" }}>
          <StateChip label={rtl ? "توصية فقط" : "RECOMMENDATION"} color="#f59e0b" />
          <div style={{ flex: 1, minWidth: 220 }}>
            <div style={{ fontSize: "0.85rem", fontFamily: fd(lang), fontWeight: 600, marginBottom: 4 }}>
              {t.bannerTitle}
            </div>
            <div style={{ fontSize: "0.75rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.5 }}>
              {t.bannerBody}
            </div>
          </div>
        </div>
      </Card>

      {/* Progress summary — every figure drops a live payload field */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "0.75rem", marginBottom: "1.25rem" }}>
        {cards.map((s) => (
          <Card key={s.label} style={{ padding: "0.9rem" }}>
            <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 6 }}>{s.label}</div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.3rem", fontWeight: 600, color: s.color }}>{s.value}</div>
          </Card>
        ))}
      </div>

      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: "0.75rem" }}>
        <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
          {t.accountsLabel}
        </div>
        <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>↻ {rtl ? "تحديث" : "Refresh"}</Btn>
      </div>

      <Tab tabs={tabs} active={tab} onChange={setTab} lang={lang} />

      {tab === "records" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10 }}>
            <SectionLabel lang={lang}>{t.recordsTab}</SectionLabel>
            <StateChip
              label={xpsLive ? (rtl ? "مباشر" : "LIVE") : source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
              color={xpsLive ? "#22c55e" : "#f59e0b"}
            />
          </div>
          {source === "loading" ? (
            <LoadingState label={t.loadingSplit} lang={lang} />
          ) : source === "mock" ? (
            <ErrorState title={t.errorRecordsTitle} hint={t.errorRecordsHint} lang={lang} />
          ) : (xps ?? []).length === 0 ? (
            <EmptyState title={t.emptyRecordsTitle} hint={t.emptyRecordsHint} lang={lang} />
          ) : (
            (xps ?? []).slice(0, 20).map((r) => (
              <Card key={r.id}>
                <div style={{ display: "flex", gap: 14, alignItems: "flex-start" }}>
                  <div
                    style={{
                      width: 44,
                      height: 44,
                      background: `${XP_COLORS[r.type]}12`,
                      border: `1px solid ${XP_COLORS[r.type]}30`,
                      borderRadius: 7,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      fontFamily: "var(--font-mono)",
                      fontSize: "0.68rem",
                      fontWeight: 700,
                      color: XP_COLORS[r.type],
                      flexShrink: 0,
                    }}
                  >
                    {r.type === "win" ? "✓" : r.type === "mistake" ? "✗" : "i"}
                  </div>
                  <div style={{ flex: 1 }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 5, flexWrap: "wrap" }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{r.id}</span>
                      <StateChip label={XP_LABEL[r.type][rtl ? 1 : 0]} color={XP_COLORS[r.type]} />
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
                        · {IMPACT_LABEL[r.impact][rtl ? 1 : 0]}
                      </span>
                      <span style={{ marginInlineStart: "auto", fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {r.at || r.id}
                      </span>
                    </div>
                    <div style={{ fontSize: "0.78rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.55 }}>
                      {`${r.title}${r.detail ? ` — ${r.detail}` : ""}${r.strategyId ? ` [${r.strategyId.slice(0, 12)}]` : ""}`}
                    </div>
                  </div>
                </div>
              </Card>
            ))
          )}
        </div>
      )}

      {tab === "split" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
              <SectionLabel lang={lang}>{t.splitTitle}</SectionLabel>
              <StateChip
                label={splitLive ? (rtl ? "مباشر" : "LIVE") : splitSource === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                color={splitLive ? "#22c55e" : "#f59e0b"}
              />
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 8 }}>
              {t.splitHint}
            </div>
            {splitSource === "loading" ? (
              <LoadingState label={t.loadingSplit} lang={lang} />
            ) : splitSource === "mock" ? (
              <ErrorState title={t.errorSplitTitle} hint={t.errorSplitHint} lang={lang} />
            ) : !research || !execution ? (
              <EmptyState title={t.emptySplitTitle} hint={t.emptySplitHint} lang={lang} />
            ) : (
              <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: "1rem" }}>
                {/* Research learning */}
                <div style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.75rem" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
                    <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{t.researchTrack}</span>
                    <StateChip label={String(research.count)} color="#3b82f6" />
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: "0.5rem", marginBottom: 8 }}>
                    {[
                      { label: t.winRateLabel, value: fmtPct(research.win_rate) },
                      { label: t.expectedValueLabel, value: num2(research.expected_value) },
                      { label: t.profitFactorLabel, value: num2(research.profit_factor) },
                      { label: t.storageLabel, value: field(research.storage) },
                    ].map((m) => (
                      <div key={m.label} style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                        <span style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.05em" }}>{m.label}</span>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.92rem", fontWeight: 600 }}>{m.value}</span>
                      </div>
                    ))}
                  </div>
                  {[
                    { label: t.byRegimeLabel, rows: edgeRows(research.by_regime_edge) },
                    { label: t.bySessionLabel, rows: edgeRows(research.by_session_edge) },
                  ].map((g) => (
                    <div key={g.label} style={{ marginBottom: 8 }}>
                      <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 4 }}>{g.label}</div>
                      {g.rows.length === 0 ? (
                        <span style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>—</span>
                      ) : (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
                          {g.rows.map(([k, v]) => (
                            <span key={k} style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", border: "1px solid var(--border)", borderRadius: 5, padding: "2px 6px" }}>
                              {k}: <span style={{ fontWeight: 700 }}>{num2(v)}</span>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                  <div style={{ marginTop: 6 }}>
                    <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.05em", marginBottom: 4 }}>{t.strategiesLabel}</div>
                    {strategies.length === 0 ? (
                      <span style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>—</span>
                    ) : (
                      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                        {strategies.map((srow) => (
                          <div key={srow.strategy_id} style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap", fontSize: "0.68rem", fontFamily: "var(--font-mono)", border: "1px solid var(--border)", borderRadius: 5, padding: "3px 6px" }}>
                            <span>{field(srow.strategy_id)}</span>
                            <StateChip label={srow.passed ? (rtl ? "اجتاز" : "Passed") : (rtl ? "راسب" : "Not passed")} color={srow.passed ? "#22c55e" : "#ef4444"} />
                            <span style={{ marginInlineStart: "auto", color: "var(--muted-foreground)" }}>
                              {t.expectedValueLabel}: <span style={{ fontWeight: 700, color: "#f59e0b" }}>{num2(srow.expected_value)}</span>
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>

                {/* Execution learning */}
                <div style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.75rem" }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
                    <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{t.executionTrack}</span>
                    <StateChip label={String(execution.count)} color="#f59e0b" />
                  </div>
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(110px, 1fr))", gap: "0.5rem" }}>
                    {[
                      { label: t.winRateLabel, value: fmtPct(execution.win_rate), color: "#22c55e" },
                      { label: t.winsLabel, value: String(execution.wins), color: "#22c55e" },
                      { label: t.lossesLabel, value: String(execution.losses), color: (execution.losses ?? 0) > 0 ? "#ef4444" : "#22c55e" },
                      { label: t.netPnlLabel, value: num2(execution.net_pnl), color: (execution.net_pnl ?? 0) < 0 ? "#ef4444" : "#22c55e" },
                      { label: t.avgPnlLabel, value: num2(execution.avg_pnl), color: (execution.avg_pnl ?? 0) < 0 ? "#ef4444" : "#22c55e" },
                      { label: t.avgSlippageLabel, value: num2(execution.avg_slippage), color: "#6b7280" },
                      { label: t.avgDelayLabel, value: fmtMs(execution.avg_delay_ms), color: "#6b7280" },
                      { label: t.avgFeesLabel, value: num2(execution.avg_fees), color: "#6b7280" },
                      { label: t.fillCountLabel, value: String(execution.fill_count), color: "#3b82f6" },
                      { label: t.storageLabel, value: field(execution.storage), color: "#6b7280" },
                      { label: t.errorCountsLabel, value: String(Object.keys(execution.error_counts ?? {}).length), color: (execution.error_counts && Object.keys(execution.error_counts).length > 0) ? "#ef4444" : "#22c55e" },
                    ].map((m) => (
                      <div key={m.label} style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                        <span style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.05em" }}>{m.label}</span>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.92rem", fontWeight: 600, color: m.color }}>{m.value}</span>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
            {generationDrafts && (
              <div style={{ marginTop: "0.85rem", borderTop: "1px solid var(--border)", paddingTop: "0.75rem" }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap", marginBottom: 5 }}>
                  <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>
                    {t.generationTitle}
                  </span>
                  <StateChip
                    label={generationDrafts.eligible ? t.generationEligible : t.generationBlocked}
                    color={generationDrafts.eligible ? "#3b82f6" : "#f59e0b"}
                  />
                </div>
                <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 8 }}>
                  {generationApiUnavailable
                    ? t.generationUnavailableHint
                    : generationDrafts.eligible
                      ? t.generationHint
                      : t.generationNeedsEvidence}
                </div>
                {generationDrafts.proposals.length === 0 ? (
                  !generationApiUnavailable && (
                    <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {generationDrafts.eligible ? generationEmptyText() : generationReasonText(generationDrafts.reason)}
                    </div>
                  )
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {generationDrafts.proposals.map((proposal) => (
                      <div key={proposal.spec.spec_id} style={{ border: "1px solid var(--border)", borderRadius: 6, padding: "0.65rem", display: "flex", flexDirection: "column", gap: 5 }}>
                        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
                          <span style={{ fontSize: "0.73rem", fontFamily: ff(lang), fontWeight: 600 }}>
                            {proposal.spec.title}
                          </span>
                          <StateChip
                            label={draftActions[proposal.spec.spec_id]?.validation
                              ? `${t.validationResult}: ${draftActions[proposal.spec.spec_id].validation?.stage}`
                              : draftActions[proposal.spec.spec_id]?.strategyId
                                ? `${t.registeredAtResearch}: ${draftActions[proposal.spec.spec_id].stage ?? "research"}`
                                : t.draftOnly}
                            color={draftActions[proposal.spec.spec_id]?.validation
                              ? (draftActions[proposal.spec.spec_id].validation?.passed ? "#22c55e" : "#f59e0b")
                              : draftActions[proposal.spec.spec_id]?.strategyId ? "#3b82f6" : "#f59e0b"}
                          />
                        </div>
                        <div style={{ fontSize: "0.67rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                          {t.sourceStrategyLabel}: {proposal.source_strategy_id} · {proposal.source_asset}
                        </div>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, fontSize: "0.67rem", fontFamily: "var(--font-mono)" }}>
                          <span>{t.bucketLabel}: {proposal.bucket.session} / {proposal.bucket.regime}</span>
                          <span>{t.oosSamplesLabel}: {proposal.bucket_oos_samples}</span>
                          <span>{t.oosEvLabel}: {num2(proposal.bucket_oos_expected_value)}R</span>
                        </div>
                        {(() => {
                          const action = draftActions[proposal.spec.spec_id];
                          return (
                            <>
                              <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", marginTop: 3 }}>
                                {!action?.strategyId ? (
                                  <Btn
                                    variant="primary"
                                    disabled={!splitLive || Boolean(action?.busy)}
                                    onClick={() => void buildDraft(proposal)}
                                  >
                                    {action?.busy === "building" ? t.registeringResearch : t.registerResearch}
                                  </Btn>
                                ) : (
                                  !action.validation && (
                                    <Btn
                                      disabled={!splitLive || Boolean(action.busy)}
                                      onClick={() => void validateDraft(proposal)}
                                    >
                                      {action.busy === "validating" ? t.testingInResearch : t.testInResearch}
                                    </Btn>
                                  )
                                )}
                                {action?.validation && (
                                  <StateChip
                                    label={`${t.validationResult}: ${action.validation.passed ? t.passed : t.notPassed} · ${t.stage}: ${action.validation.stage} · ${t.tradeCount}: ${action.validation.trades}`}
                                    color={action.validation.passed ? "#22c55e" : "#f59e0b"}
                                  />
                                )}
                                {action?.error && (
                                  <span style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "#ef4444" }}>
                                    {action.error}
                                  </span>
                                )}
                              </div>
                              {action?.strategyId && !action.validation && (
                                <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                                  {t.validationOverlapWarning}
                                </div>
                              )}
                            </>
                          );
                        })()}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
            {splitLive && (
              <div style={{ marginTop: "0.75rem", paddingTop: "0.6rem", borderTop: "1px solid var(--border)", fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                <span style={{ textTransform: "uppercase", letterSpacing: "0.05em" }}>{t.noteLabel}: </span>
                {split?.note}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "drift" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
              <SectionLabel lang={lang}>{t.driftTitle}</SectionLabel>
              <StateChip
                label={driftLive ? (rtl ? "مباشر" : "LIVE") : driftSource === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                color={driftLive ? "#22c55e" : "#f59e0b"}
              />
            </div>
            {driftSource === "loading" ? (
              <LoadingState label={t.loadingDrift} lang={lang} />
            ) : driftSource === "mock" ? (
              <ErrorState title={t.errorDriftTitle} hint={t.errorDriftHint} lang={lang} />
            ) : drift && drift.watched === 0 && proposals.length === 0 ? (
              <EmptyState title={t.emptyDriftTitle} hint={t.emptyDriftHint} lang={lang} />
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem" }}>
                  {[
                    { label: t.watchedLabel, value: String(drift?.watched), color: "#3b82f6" },
                    { label: t.alertsLabel, value: String(drift?.alerts), color: (drift?.alerts ?? 0) > 0 ? "#ef4444" : "#22c55e" },
                    { label: t.watchLabel, value: String(drift?.watch), color: (drift?.watch ?? 0) > 0 ? "#f59e0b" : "#22c55e" },
                    { label: t.quarantineLabel, value: String(proposals.length), color: proposals.length > 0 ? "#ef4444" : "#22c55e" },
                  ].map((s) => (
                    <div key={s.label} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "0.7rem", display: "flex", flexDirection: "column", gap: 6 }}>
                      <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{s.label}</div>
                      <div style={{ fontFamily: "var(--font-mono)", fontSize: "1.1rem", fontWeight: 600, color: s.color }}>{s.value}</div>
                    </div>
                  ))}
                </div>
                {drift?.contract && (
                  <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", borderLeft: "3px solid #f59e0b", borderRight: "none", paddingInlineStart: 8 }}>
                    {t.contractLabel}: {drift.contract}
                  </div>
                )}
                {proposals.length > 0 && (
                  <div>
                    <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 6 }}>
                      {t.quarantineLabel}
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      {proposals.map((p, i) => (
                        <Card key={p.strategy_id || i} style={{ padding: "0.7rem" }}>
                          <div style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", fontWeight: 600, marginBottom: 4 }}>
                            {field(p.strategy_id)}
                          </div>
                          <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                            {t.reasonsLabel}: {p.reasons.join(" · ") || "—"}
                          </div>
                        </Card>
                      ))}
                    </div>
                  </div>
                )}
                <div>
                  <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em", marginBottom: 6 }}>
                    {t.signalsLabel}
                  </div>
                  {signals.length === 0 ? (
                    <span style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>—</span>
                  ) : (
                    <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                      {signals.map((s, i) => (
                        <Card key={s.strategy_id || i} style={{ padding: "0.7rem" }}>
                          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 5 }}>
                            <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.75rem", fontWeight: 600 }}>{field(s.strategy_id)}</span>
                            <StateChip label={SIGNAL_COLOR[s.status] ? (rtl && s.status === "ok" ? "سليم" : s.status.toUpperCase()) : String(s.status)} color={SIGNAL_COLOR[s.status] ?? "#6b7280"} />
                            <span style={{ marginInlineStart: "auto", fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                              {t.observedLabel}: {String(s.observations)}
                            </span>
                          </div>
                          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))", gap: 5, fontSize: "0.68rem", fontFamily: "var(--font-mono)", marginBottom: 5 }}>
                            <div>
                              <span style={{ color: "var(--muted-foreground)" }}>{t.baselineLabel}: </span>
                              {kv(s.baseline).length === 0 ? "—" : kv(s.baseline).map(([k, v]) => `${k}=${num2(v)}`).join(", ")}
                            </div>
                            <div>
                              <span style={{ color: "var(--muted-foreground)" }}>{t.currentLabel}: </span>
                              {kv(s.current).length === 0 ? "—" : kv(s.current).map(([k, v]) => `${k}=${num2(v)}`).join(", ")}
                            </div>
                          </div>
                          {s.reasons.length > 0 && (
                            <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                              {t.reasonsLabel}: {s.reasons.join(" · ")}
                            </div>
                          )}
                        </Card>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "quality" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
              <SectionLabel lang={lang}>{t.qualityTitle}</SectionLabel>
              <StateChip
                label={qualityLive ? (rtl ? "مباشر" : "LIVE") : qualitySource === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                color={qualityLive ? "#22c55e" : "#f59e0b"}
              />
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 8 }}>
              {t.qualityHint}
            </div>
            {qualitySource === "loading" ? (
              <LoadingState label={t.loadingQuality} lang={lang} />
            ) : qualitySource === "mock" ? (
              <ErrorState title={t.errorQualityTitle} hint={t.errorQualityHint} lang={lang} />
            ) : !quality || qualityAreas.length === 0 ? (
              <EmptyState title={t.emptyQualityTitle} hint={t.emptyQualityHint} lang={lang} />
            ) : (
              <div>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
                  <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.06em" }}>{t.qualityStatusLabel}</span>
                    <StateChip label={quality.status} color={QUALITY_COLOR[quality.status] ?? "var(--muted-foreground)"} />
                  </div>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.62rem", color: "var(--muted-foreground)" }}>
                    {t.generatedLabel}: {Number.isFinite(quality.generated_at) ? new Date(quality.generated_at * 1000).toISOString().slice(0, 16).replace("T", " ") : "—"}
                  </span>
                </div>
                <div style={{ display: "flex", flexDirection: "column" }}>
                  {qualityAreas.map(([key, area]) => (
                    <div
                      key={key}
                      style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, padding: "6px 0", borderTop: "1px solid var(--border)" }}
                    >
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.74rem", color: "var(--foreground)", textTransform: "capitalize" }}>
                        {key.replace(/_/g, " ")}
                      </span>
                      <StateChip label={area.status} color={QUALITY_COLOR[area.status] ?? "var(--muted-foreground)"} />
                    </div>
                  ))}
                </div>
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "review" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
              <SectionLabel lang={lang}>{t.reviewTitle}</SectionLabel>
              <StateChip
                label={reviewLive ? (rtl ? "مباشر" : "LIVE") : reviewSource === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                color={reviewLive ? "#22c55e" : "#f59e0b"}
              />
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 8 }}>
              {t.reviewHint}
            </div>
            {reviewSource === "loading" ? (
              <LoadingState label={t.loadingReview} lang={lang} />
            ) : reviewSource === "mock" ? (
              <ErrorState title={t.errorReviewTitle} hint={t.errorReviewHint} lang={lang} />
            ) : !review || review.count === 0 ? (
              <EmptyState title={t.emptyReviewTitle} hint={t.emptyReviewHint} lang={lang} />
            ) : (
              <div>
                <div style={{ display: "flex", alignItems: "baseline", gap: 6 }}>
                  <span style={{ fontFamily: "var(--font-mono)", fontSize: "1.5rem", fontWeight: 600 }}>{review.count}</span>
                  <span style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{t.queuedLabel}</span>
                </div>
                <div style={{ display: "flex", gap: 10, fontSize: "0.7rem", fontFamily: "var(--font-mono)", flexWrap: "wrap", margin: "6px 0" }}>
                  <span style={{ color: "#22c55e" }}>{review.safe} {t.safeLabel}</span>
                  <span style={{ color: "#f59e0b" }}>{review.promotion_candidates} {t.promoteLabel}</span>
                  <span style={{ color: "#ef4444" }}>{review.quarantine_proposals} {t.quarantineLabel}</span>
                </div>
                {reviewItems.length > 0 && (
                  <div style={{ display: "flex", flexDirection: "column" }}>
                    {reviewItems.map((it, i) => (
                      <div key={`${it.strategy_id || "item"}-${i}`} style={{ display: "flex", flexDirection: "column", gap: 5, padding: "8px 0", borderTop: "1px solid var(--border)" }}>
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                          <StateChip label={it.kind} color={it.kind === "quarantine" ? "#ef4444" : it.eligible ? "#f59e0b" : "#64748b"} />
                          <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.74rem", fontWeight: 600 }}>{field(it.strategy_id)}</span>
                          {it.asset ? <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{it.asset}</span> : null}
                          <span style={{ marginInlineStart: "auto", fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                            {t.transitionLabel}: {field(it.from_stage)} → {field(it.to_stage)}
                          </span>
                        </div>
                        <div style={{ display: "flex", gap: 10, fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", flexWrap: "wrap" }}>
                          <span>{t.eligibleLabel}: {it.eligible ? (rtl ? "نعم" : "yes") : (rtl ? "لا" : "no")}</span>
                          <span>{t.engineLabel}: {it.engine_running ? t.runningLabel : t.idleLabel}</span>
                        </div>
                        {it.reasons.length > 0 && (
                          <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                            {t.reasonsLabel}: {it.reasons.join(" · ")}
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "autonomous" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
              <SectionLabel lang={lang}>{t.autonomousTitle}</SectionLabel>
              <StateChip
                label={autonomous
                  ? (autonomous.running ? t.runningLabel : t.idleLabel)
                  : autonomousSource === "loading"
                    ? (rtl ? "جارٍ" : "LOADING")
                    : (rtl ? "متوقف" : "DOWN")}
                color={autonomous?.running ? "#22c55e" : "#f59e0b"}
              />
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 8 }}>
              {t.autonomousHint}
            </div>
            {autonomousSource === "loading" ? (
              <LoadingState label={t.loadingAutonomous} lang={lang} />
            ) : autonomousSource === "mock" ? (
              <ErrorState title={t.errorAutonomousTitle} hint={t.errorAutonomousHint} lang={lang} />
            ) : !autonomous ? (
              <EmptyState title={t.errorAutonomousTitle} hint={t.errorAutonomousHint} lang={lang} />
            ) : (
              <div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(130px, 1fr))", gap: "0.6rem", marginBottom: 12 }}>
                  {[
                    { label: t.enabledLabel, value: autonomous.enabled_by_env ? t.enabledState : t.disabledState },
                    { label: t.intervalLabel, value: `${autonomous.interval_seconds} s` },
                    { label: t.cyclesLabel, value: String(autonomous.cycles) },
                    { label: t.appliedTotalLabel, value: String(autonomous.applied_total) },
                  ].map((metric) => (
                    <div key={metric.label} style={{ border: "1px solid var(--border)", borderRadius: 6, padding: "0.6rem" }}>
                      <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", marginBottom: 4 }}>
                        {metric.label}
                      </div>
                      <div style={{ fontSize: "0.9rem", fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {metric.value}
                      </div>
                    </div>
                  ))}
                </div>

                {autonomous.last ? (
                  <div style={{ borderTop: "1px solid var(--border)", paddingTop: 10 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
                      <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", fontWeight: 600 }}>
                        {t.lastCycleLabel} #{autonomous.last.cycle}
                      </span>
                      <span style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {Number.isFinite(autonomous.last.at)
                          ? `${new Date(autonomous.last.at * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC`
                          : "—"}
                      </span>
                    </div>
                    {autonomous.last.error ? (
                      <div style={{ color: "#ef4444", fontSize: "0.7rem", fontFamily: ff(lang), marginBottom: 8 }}>
                        {t.lastErrorLabel}: {autonomous.last.error}
                      </div>
                    ) : null}
                    <div style={{ display: "flex", gap: 10, flexWrap: "wrap", fontSize: "0.68rem", fontFamily: "var(--font-mono)", marginBottom: 8 }}>
                      <span>{t.queueCountLabel}: {field(autonomous.last.queued)}</span>
                      <span style={{ color: "#22c55e" }}>{t.appliedLabel}: {autonomous.last.applied?.length ?? 0}</span>
                      <span style={{ color: "#f59e0b" }}>{t.deferredLabel}: {autonomous.last.deferred?.length ?? 0}</span>
                      <span style={{ color: "#ef4444" }}>{t.refusedLabel}: {autonomous.last.refused?.length ?? 0}</span>
                    </div>
                    {[...(autonomous.last.applied ?? []), ...(autonomous.last.deferred ?? []), ...(autonomous.last.refused ?? [])].map((item, index) => (
                      <div key={`${item.kind}-${item.strategy_id}-${index}`} style={{ borderTop: "1px solid var(--border)", padding: "6px 0", fontSize: "0.68rem", fontFamily: "var(--font-mono)" }}>
                        <StateChip label={item.kind} color={item.kind === "quarantine" ? "#ef4444" : "#f59e0b"} />
                        <span style={{ marginInlineStart: 8 }}>{field(item.strategy_id)}</span>
                        {item.from_stage || item.to_stage
                          ? <span style={{ marginInlineStart: 8, color: "var(--muted-foreground)" }}>{field(item.from_stage)} → {field(item.to_stage)}</span>
                          : null}
                        {item.reason ? <span style={{ display: "block", color: "var(--muted-foreground)", marginTop: 3 }}>{item.reason}</span> : null}
                      </div>
                    ))}
                  </div>
                ) : (
                  <EmptyState title={t.noCycleTitle} hint={t.noCycleHint} lang={lang} />
                )}

                <div style={{ borderTop: "1px solid var(--border)", paddingTop: 8, marginTop: 8 }}>
                  <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", marginBottom: 4 }}>
                    {t.reportedErrorsLabel}
                  </div>
                  {autonomous.errors.length === 0 ? (
                    <span style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.noReportedErrors}</span>
                  ) : autonomous.errors.map((error, index) => (
                    <div key={`${index}-${error}`} style={{ color: "#ef4444", fontSize: "0.68rem", fontFamily: ff(lang), padding: "3px 0" }}>
                      {error}
                    </div>
                  ))}
                </div>
                {autonomous.contract ? (
                  <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 8 }}>
                    {t.contractLabel}: {autonomous.contract}
                  </div>
                ) : null}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "recommendations" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
          <Card>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4 }}>
              <SectionLabel lang={lang}>{t.recommTitle}</SectionLabel>
              <StateChip
                label={recomLive ? (rtl ? "مباشر" : "LIVE") : recomSource === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                color={recomLive ? "#22c55e" : "#f59e0b"}
              />
            </div>
            {recomSource === "loading" ? (
              <LoadingState label={t.loadingRecom} lang={lang} />
            ) : recomSource === "mock" ? (
              <ErrorState title={t.errorRecomTitle} hint={t.errorRecomHint} lang={lang} />
            ) : recommendations.length === 0 ? (
              <EmptyState title={t.emptyRecommTitle} hint={t.emptyRecommHint} lang={lang} />
            ) : (
              recommendations.map((r) => (
                <Card key={r.id} style={{ marginBottom: "0.6rem" }}>
                  <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 5 }}>
                        <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{r.id}</span>
                        <StateChip label={PRIORITY_LABEL[r.priority]?.[rtl ? 1 : 0] ?? String(r.priority)} color={PRIORITY_COLOR[r.priority] ?? "#6b7280"} />
                      </div>
                      <div style={{ fontSize: "0.82rem", fontFamily: fd(lang), fontWeight: 500, marginBottom: 4 }}>{r.title}</div>
                      <div style={{ fontSize: "0.74rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.5 }}>
                        {r.detail}
                      </div>
                    </div>
                    <div style={{ flexShrink: 0, display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 6 }}>
                      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", letterSpacing: "0.05em" }}>{r.cta}</span>
                      <span style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--primary)" }}>→ {r.page}</span>
                    </div>
                  </div>
                </Card>
              ))
            )}
          </Card>
        </div>
      )}

      {tab === "scorecards" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card style={{ borderTop: "3px solid #c9a227" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4, flexWrap: "wrap" }}>
              <SectionLabel lang={lang}>{t.scorecardsTitle}</SectionLabel>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <StateChip label={t.visibilityOnlyLabel} color="#c9a227" />
                {scorecardData?.december_monitor_only ? (
                  <StateChip label={t.decemberMonitorLabel} color="#0c2d4d" />
                ) : null}
                <StateChip
                  label={scorecardData ? field(scorecardData.state) : scorecardsLoading ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                  color={scorecardData?.enabled ? "#22c55e" : "#f59e0b"}
                />
              </div>
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 10 }}>
              {t.scorecardsHint}
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 10, flexWrap: "wrap" }}>
              <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase" }}>
                {t.scorecardAccountLabel}
              </span>
              {accountRows.map((a) => (
                <Btn
                  key={a.account_id}
                  variant={selectedScorecardAccount?.account_id === a.account_id ? "primary" : "ghost"}
                  onClick={() => setScorecardAccountId(a.account_id)}
                >
                  {field(a.venue_login)}
                </Btn>
              ))}
              {scorecardData ? (
                <span style={{ fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                  {scorecardData.scorecard_keys.join(" · ")} · {field(scorecardData.as_of)}
                </span>
              ) : null}
            </div>
            {scorecardsLoading ? (
              <LoadingState label={t.loadingScorecards} lang={lang} />
            ) : !scorecardData ? (
              <ErrorState title={t.errorScorecardsTitle} hint={t.errorScorecardsHint} lang={lang} />
            ) : !scorecardData.enabled ? (
              <EmptyState title={t.disabledScorecardsTitle} hint={t.disabledScorecardsHint} lang={lang} />
            ) : scorecardData.scorecards.length === 0 ? (
              <EmptyState title={t.emptyScorecardsTitle} hint={t.emptyScorecardsHint} lang={lang} />
            ) : (
              <div>
                <div style={{ marginBottom: 12 }}>
                  <SectionLabel lang={lang}>{t.safetyAlertsTitle}</SectionLabel>
                  {scorecardData.safety_alerts.length === 0 ? (
                    <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                      {t.noSafetyAlerts}
                    </div>
                  ) : scorecardData.safety_alerts.map((alert, i) => (
                    <div key={`${alert.code}-${alert.trade_ref ?? i}`} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", padding: "6px 0", borderTop: "1px solid var(--border)" }}>
                      <StateChip label={alert.code} color="#ef4444" />
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.7rem" }}>{field(alert.trade_ref)}</span>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{field(alert.symbol)}</span>
                      <span style={{ fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{field(alert.authority)}</span>
                    </div>
                  ))}
                </div>
                <div style={{ marginBottom: 12 }}>
                  <SectionLabel lang={lang}>{t.patternAlertsTitle}</SectionLabel>
                  <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 6 }}>
                    {scorecardData.pattern.sample_state === "insufficient_sample"
                      ? t.insufficientSampleLabel
                      : field(scorecardData.pattern.sample_state)}
                    {" · "}{scorecardData.pattern.trades_in_window} {t.tradesInWindowLabel}
                    {scorecardData.pattern.alerts_suppressed_by_cap > 0
                      ? ` · +${scorecardData.pattern.alerts_suppressed_by_cap}`
                      : ""}
                  </div>
                  {scorecardData.pattern.alerts.map((alert) => (
                    <div key={alert.code} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", padding: "6px 0", borderTop: "1px solid var(--border)" }}>
                      <StateChip label={alert.code} color="#f59e0b" />
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.7rem" }}>
                        {alert.deviation_count}/{alert.trades_in_window}
                      </span>
                      <span style={{ fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {field(alert.trigger)} · {field(alert.authority)}
                      </span>
                    </div>
                  ))}
                </div>
                {scorecardData.scorecards.map((card) => (
                  <div key={card.scorecard_id} style={{ borderTop: "1px solid var(--border)", padding: "10px 0" }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 6 }}>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.74rem", fontWeight: 600 }}>{field(card.trade_ref)}</span>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{field(card.symbol)}</span>
                      <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>{field(card.strategy_id)}</span>
                      <span style={{ marginInlineStart: "auto", fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.modeLabel}: {field(card.mode)} · {new Date(card.created_at * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC
                      </span>
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: "0.45rem" }}>
                      {SCORECARD_STAGES.map((stage) => {
                        const verdict = card.stages[stage]?.verdict ?? "unmeasurable_named";
                        const code = card.stages[stage]?.deviation_code ?? "";
                        return (
                          <div key={stage} style={{ border: "1px solid var(--border)", borderRadius: 6, padding: "0.5rem" }}>
                            <div style={{ fontSize: "0.6rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", textTransform: "uppercase", marginBottom: 4 }}>
                              {STAGE_LABEL[stage][rtl ? 1 : 0]}
                            </div>
                            <StateChip
                              label={VERDICT_LABEL[verdict]?.[rtl ? 1 : 0] ?? verdict}
                              color={VERDICT_COLOR[verdict] ?? "#64748b"}
                            />
                            {code && code !== "unmeasurable_named" ? (
                              <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "#ef4444", marginTop: 4 }}>{code}</div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                    <div style={{ display: "flex", gap: 12, flexWrap: "wrap", fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginTop: 6 }}>
                      <span>{t.deviationsLabel}: {card.deviations.length ? card.deviations.join(" · ") : "—"}</span>
                      <span>{t.unmeasurableLabel}: {card.unmeasurable.length ? card.unmeasurable.join(" · ") : "—"}</span>
                    </div>
                  </div>
                ))}
                {scorecardData.note ? (
                  <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 8 }}>
                    {scorecardData.note}
                  </div>
                ) : null}
              </div>
            )}
          </Card>
        </div>
      )}


      {tab === "agentic" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card style={{ borderTop: "3px solid #c9a227" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4, flexWrap: "wrap" }}>
              <SectionLabel lang={lang}>{t.agenticTitle}</SectionLabel>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <StateChip label={t.agenticShadowLabel} color="#c9a227" />
                <StateChip label={t.decemberMonitorLabel} color="#0c2d4d" />
                <StateChip
                  label={agenticData ? field(agenticData.state) : agentic.source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                  color={agenticData?.enabled ? "#22c55e" : "#f59e0b"}
                />
              </div>
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 10 }}>
              {t.agenticHint}
            </div>
            {agentic.source === "loading" ? (
              <LoadingState label={t.loadingAgentic} lang={lang} />
            ) : !agenticData ? (
              <ErrorState title={t.errorAgenticTitle} hint={t.errorAgenticHint} lang={lang} />
            ) : !agenticData.enabled ? (
              <div>
                <EmptyState title={t.disabledAgenticTitle} hint={t.disabledAgenticHint} lang={lang} />
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "0.6rem", marginTop: 10 }}>
                  {agenticData.teams.map((team) => (
                    <div key={team.team_id} style={{ border: "1px solid var(--border)", borderTop: "3px solid #0c2d4d", borderRadius: 6, padding: "0.6rem" }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 4 }}>
                        <span style={{ fontFamily: ff(lang), fontSize: "0.78rem", fontWeight: 600 }}>{rtl ? team.name_ar : team.name_en}</span>
                        <StateChip label={field(team.state)} color="#c9a227" />
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.agenticOwnsLabel}: {team.owns.join(" · ")}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "#ef4444" }}>
                        {t.agenticNeverLabel}: {team.never.join(" · ")}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.agenticOutputLabel}: {field(team.output)} · {field(team.authority)} · {field(team.live_effect)}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                        {t.agenticGapLabel}: {field(team.named_gap)}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div>
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "0.6rem", marginBottom: 12 }}>
                  {agenticData.teams.map((team) => (
                    <div key={team.team_id} style={{ border: "1px solid var(--border)", borderTop: "3px solid #0c2d4d", borderRadius: 6, padding: "0.6rem" }}>
                      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 4 }}>
                        <span style={{ fontFamily: ff(lang), fontSize: "0.78rem", fontWeight: 600 }}>{rtl ? team.name_ar : team.name_en}</span>
                        <StateChip label={field(team.state)} color="#c9a227" />
                        <span style={{ marginInlineStart: "auto", fontFamily: "var(--font-mono)", fontSize: "0.7rem" }}>
                          {team.messages_in_window ?? 0}
                        </span>
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.agenticOwnsLabel}: {team.owns.join(" · ")}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "#ef4444" }}>
                        {t.agenticNeverLabel}: {team.never.join(" · ")}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.agenticOutputLabel}: {field(team.output)} · {field(team.authority)} · {field(team.live_effect)}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.agenticLiveLabel}: {team.live_components.join(" · ")}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {t.agenticDepartmentsLabel}: {team.departments.join(" · ")}
                      </div>
                      <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>
                        {t.agenticGapLabel}: {field(team.named_gap)}
                      </div>
                    </div>
                  ))}
                </div>
                {agenticData.resource_guard ? (
                  <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginBottom: 10 }}>
                    {t.agenticResourceLabel}: {agenticData.resource_guard.min_free_mb}MB · {agenticData.resource_guard.max_concurrent_shadow_agents} · {agenticData.resource_guard.priority_teams.join(" · ")}
                  </div>
                ) : null}

                {agenticData.employment ? (
                  <div style={{ marginBottom: 12 }}>
                    <SectionLabel lang={lang}>{t.agenticEmploymentTitle}</SectionLabel>
                    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "0.6rem" }}>
                      {agenticData.employment.specialists.map((spec) => (
                        <div key={spec.specialist_id} style={{ border: "1px solid var(--border)", borderTop: "3px solid #c9a227", borderRadius: 6, padding: "0.6rem" }}>
                          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 4 }}>
                            <span style={{ fontFamily: ff(lang), fontSize: "0.78rem", fontWeight: 600 }}>{rtl ? spec.name_ar : spec.name_en}</span>
                            <StateChip label={field(spec.assignment_state)} color="#0c2d4d" />
                            <span style={{ marginInlineStart: "auto", fontFamily: "var(--font-mono)", fontSize: "0.7rem" }}>{spec.assigned}/{spec.waiting_evidence}</span>
                          </div>
                          <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                            {t.agenticSpecialistLabel}: {field(spec.team_id)} · {field(spec.goal)} · {field(spec.input_register)}
                          </div>
                          <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                            {t.agenticOutputLabel}: {field(spec.output)} · {spec.max_per_pass}/{spec.daily_cap} · {field(spec.live_effect)}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                ) : null}
                <SectionLabel lang={lang}>{t.agenticWaitingTitle}</SectionLabel>
                {agenticData.waiting_queue.length === 0 ? (
                  <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 10 }}>
                    {t.agenticNoWaiting}
                  </div>
                ) : agenticData.waiting_queue.map((msg) => (
                  <div key={msg.message_id} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", padding: "6px 0", borderTop: "1px solid var(--border)" }}>
                    <StateChip label={field(msg.team_id)} color="#0c2d4d" />
                    <StateChip label={field(msg.status)} color="#c9a227" />
                    <span style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>{field(msg.summary)}</span>
                    <span style={{ fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {t.agenticEvidenceLabel}: {field(msg.evidence_ref)} · {field(msg.account_id)} · {field(msg.mode)}
                    </span>
                  </div>
                ))}
                <SectionLabel lang={lang}>{t.agenticLogTitle}</SectionLabel>
                {agenticData.messages.length === 0 ? (
                  <EmptyState title={t.emptyAgenticTitle} hint={t.emptyAgenticHint} lang={lang} />
                ) : agenticData.messages.map((msg) => (
                  <div key={msg.message_id} style={{ borderTop: "1px solid var(--border)", padding: "8px 0" }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 4 }}>
                      <StateChip label={field(msg.team_id)} color="#0c2d4d" />
                      <StateChip label={field(msg.kind)} color="#c9a227" />
                      <StateChip label={field(msg.status)} color="#64748b" />
                      <span style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>{field(msg.summary)}</span>
                      <span style={{ marginInlineStart: "auto", fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {new Date(msg.created_at * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC
                      </span>
                    </div>
                    <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {field(msg.goal)} · {t.agenticEvidenceLabel}: {field(msg.evidence_ref)} · {field(msg.account_id)} · {field(msg.requested_action)} · {field(msg.mode)} · {field(msg.live_effect)}
                    </div>
                  </div>
                ))}
                {agenticData.note ? (
                  <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 8 }}>
                    {agenticData.note}
                  </div>
                ) : null}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "breadth" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card style={{ borderTop: "3px solid #c9a227" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4, flexWrap: "wrap" }}>
              <SectionLabel lang={lang}>{t.breadthTitle}</SectionLabel>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <StateChip label={t.breadthProposeOnlyLabel} color="#c9a227" />
                <StateChip label={t.decemberMonitorLabel} color="#0c2d4d" />
                <StateChip
                  label={breadthData ? field(breadthData.state) : breadth.source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                  color={breadthData?.enabled ? "#22c55e" : "#f59e0b"}
                />
              </div>
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 10 }}>
              {t.breadthHint}
            </div>
            {breadth.source === "loading" ? (
              <LoadingState label={t.loadingBreadth} lang={lang} />
            ) : !breadthData ? (
              <ErrorState title={t.errorBreadthTitle} hint={t.errorBreadthHint} lang={lang} />
            ) : !breadthData.enabled ? (
              <EmptyState title={t.disabledBreadthTitle} hint={t.disabledBreadthHint} lang={lang} />
            ) : breadthData.proposals.length === 0 ? (
              <EmptyState title={t.emptyBreadthTitle} hint={t.emptyBreadthHint} lang={lang} />
            ) : (
              <div>
                <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginBottom: 10 }}>
                  {Object.entries(breadthData.counts_by_status).map(([k, v]) => `${k}: ${v}`).join(" · ")}
                  {" · "}{t.breadthNextGateLabel}: {field(breadthData.next_gate)} · {field(breadthData.authority)} · {field(breadthData.live_effect)}
                </div>
                {breadthData.proposals.map((p) => (
                  <div key={p.proposal_id} style={{ borderTop: "1px solid var(--border)", padding: "8px 0" }}>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 4 }}>
                      <StateChip label={field(p.symbol)} color="#0c2d4d" />
                      <StateChip label={field(p.timeframe)} color="#c9a227" />
                      <StateChip label={field(p.status)} color="#64748b" />
                      <span style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>{field(p.family)} · {field(p.strategy_id)}</span>
                      <span style={{ marginInlineStart: "auto", fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                        {new Date(p.created_at * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC
                      </span>
                    </div>
                    <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {t.breadthCellLabel}: {field(p.cell_id)} · {p.trades} · EV {num2(p.ev_r)}R · PF {num2(p.pf)} · {t.breadthNextGateLabel}: {field(p.next_gate)} · {field(p.live_effect)}
                    </div>
                  </div>
                ))}
                {breadthData.note ? (
                  <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 8 }}>
                    {breadthData.note}
                  </div>
                ) : null}
              </div>
            )}
          </Card>
        </div>
      )}

      {tab === "identity" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          <Card style={{ borderTop: "3px solid #c9a227" }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 10, marginBottom: 4, flexWrap: "wrap" }}>
              <SectionLabel lang={lang}>{t.identityTitle}</SectionLabel>
              <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <StateChip label={t.identityMonitoringLabel} color="#c9a227" />
                <StateChip
                  label={identityData ? field(identityData.state) : identity.source === "loading" ? (rtl ? "جارٍ" : "LOADING") : (rtl ? "متوقف" : "DOWN")}
                  color={identityData?.enabled ? "#22c55e" : "#f59e0b"}
                />
              </div>
            </div>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginBottom: 10 }}>
              {t.identityHint}
            </div>
            {identity.source === "loading" ? (
              <LoadingState label={t.loadingIdentity} lang={lang} />
            ) : !identityData ? (
              <ErrorState title={t.errorIdentityTitle} hint={t.errorIdentityHint} lang={lang} />
            ) : !identityData.enabled ? (
              <EmptyState title={t.disabledIdentityTitle} hint={t.disabledIdentityHint} lang={lang} />
            ) : (
              <div>
                <SectionLabel lang={lang}>{t.identityOwnersTitle}</SectionLabel>
                {identityData.owners.length === 0 ? (
                  <EmptyState title={t.emptyIdentityTitle} hint={t.emptyIdentityHint} lang={lang} />
                ) : (
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(240px, 1fr))", gap: "0.6rem", marginBottom: 12 }}>
                    {identityData.owners.map((o) => (
                      <div key={o.alias} style={{ border: "1px solid var(--border)", borderTop: "3px solid #0c2d4d", borderRadius: 6, padding: "0.6rem" }}>
                        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 4 }}>
                          <span style={{ fontFamily: ff(lang), fontSize: "0.78rem", fontWeight: 600 }}>{field(o.alias)}</span>
                          <StateChip label={field(o.state)} color="#c9a227" />
                        </div>
                        <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                          {field(o.plan)} · {field(o.plan_status)} · {t.identityCapLabel}: {o.account_cap ?? "—"} · {t.identityGenerationLabel}: {o.generation} · {field(o.live_effect)}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
                <SectionLabel lang={lang}>{t.identitySyncTitle} · {identityData.pending_count} {t.identityPendingLabel}</SectionLabel>
                {identityData.sync_requests.map((r, i) => (
                  <div key={`${r.alias}-${r.kind}-${i}`} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", padding: "6px 0", borderTop: "1px solid var(--border)" }}>
                    <StateChip label={field(r.alias)} color="#0c2d4d" />
                    <StateChip label={field(r.kind)} color="#c9a227" />
                    <StateChip label={field(r.status)} color="#64748b" />
                    <span style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {field(r.plan)} · {field(r.plan_status)} · {field(r.outcome_code)} · {r.attempts} · {field(r.live_effect)}
                    </span>
                  </div>
                ))}
                <SectionLabel lang={lang}>{t.identityAuditTitle}</SectionLabel>
                {identityData.audit.map((a, i) => (
                  <div key={`${a.alias}-${a.event}-${i}`} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", padding: "6px 0", borderTop: "1px solid var(--border)" }}>
                    <StateChip label={field(a.alias)} color="#0c2d4d" />
                    <StateChip label={field(a.event)} color="#c9a227" />
                    <span style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {field(a.outcome_code)} · {field(a.request_ref)} · {field(a.live_effect)}
                    </span>
                    <span style={{ marginInlineStart: "auto", fontSize: "0.64rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                      {new Date(a.created_at * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC
                    </span>
                  </div>
                ))}
                <div style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginTop: 8 }}>
                  {field(identityData.authority)} · {field(identityData.live_effect)}
                </div>
                {identityData.note ? (
                  <div style={{ fontSize: "0.66rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 8 }}>
                    {identityData.note}
                  </div>
                ) : null}
              </div>
            )}
          </Card>
        </div>
      )}

      <div style={{ marginTop: "1rem", fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)", borderTop: "1px solid var(--border)", paddingTop: "0.6rem" }}>
        {t.authority}
      </div>
    </div>
  );
}
