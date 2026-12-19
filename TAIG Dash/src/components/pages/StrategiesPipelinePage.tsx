import { useState } from "react";
import type { Language } from "../../types";
import {
  Card,
  PageHeader,
  SectionLabel,
  StateChip,
  StatusBadge,
  ff,
  fd,
  isRtl,
  type SurfaceStatus,
} from "../ui/shared";
import { EmptyState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";

// Strategies as one stage pipeline (approved prototype, 2026-12-17):
// فرضية ← توليد ← محاكاة ← تصريح ← ورق ← تعلّم, instead of five
// scattered surfaces (lab / builder / research / intelligence /
// learning). This page is the section landing: every count is read
// live from its real source -- the device-pushed lab summary mirror
// (/mirror/lab-summary) for registry stages, the research queue
// summary for hypotheses, the edge-breadth surface for simulation
// proposals, and learning stats for recorded experience. A source
// that cannot be read is named unavailable, never shown as a silent
// zero. Read-only: nothing here promotes, clears, or trades --
// learning proposes, governance alone decides, and no stage can be
// skipped.

type StageId =
  | "hypothesis"
  | "generation"
  | "simulation"
  | "clearance"
  | "paper"
  | "learning";

interface StageView {
  id: StageId;
  nameAr: string;
  nameEn: string;
  status: SurfaceStatus;
  count: number | null;
  countLabelAr: string;
  countLabelEn: string;
  unavailableAr: string;
  unavailableEn: string;
  reasonAr: string;
  reasonEn: string;
  gateAr: string;
  gateEn: string;
  nextAr: string;
  nextEn: string;
  targetPage: string;
  targetAr: string;
  targetEn: string;
}

const UI = {
  ar: {
    title: "الاستراتيجيات — خط المراحل",
    subtitle:
      "خط واحد: فرضية ← توليد ← محاكاة ← تصريح ← ورق ← تعلّم. كل عدد من مصدره الحي، وغير المتاح مسمّى بسببه — لا أصفار صامتة.",
    proposeOnly: "اقتراح فقط",
    railNote:
      "لا قفز فوق مرحلة: العبور ببوابة مسجلة، والعودة عند الفشل دون حذف. التعلّم يقترح والحوكمة وحدها تقرّر — لا ترقية ولا تصريح من هذه الصفحة.",
    pipelineTitle: "مراحل الخط",
    loading: "جارٍ قراءة مصادر المراحل…",
    unavailable: "غير متاح",
    reason: "سبب الوقوف",
    gate: "بوابة العبور",
    next: "القياس القادم",
    openSurface: "افتح السطح",
    knownTitle: "أين تقف الاستراتيجيات المعروفة؟",
    knownEmptyTitle: "قائمة الورق غير متاحة",
    knownEmptyHint:
      "قائمة استراتيجيات الورق تأتي من ملخص المختبر المنعكس من الجهاز (/mirror/lab-summary) ولم تصل بعد.",
    paperStage: "ورق",
    production: "إنتاج",
    noProduction: "لا إنتاج بعد",
    registryTitle: "سجل المختبر",
    registryEntries: "مدخلاً في السجل",
    gateCardTitle: "بوابة العبور",
    gateCard:
      "كل انتقال ببوابة مسجلة قبل القياس: تعريف مثبت، أدلة صافية من التكاليف بإطار زمني موسوم، ومحاكاة بث حي قبل أي تصريح جديد.",
    returnCardTitle: "العودة دون قفز",
    returnCard:
      "الفشل يعيد الاستراتيجية مرحلة أو يحجرها بسبب مسمى — لا حذف صامت ولا قفز فوق بوابة لم تُجتز.",
    okxTitle: "نموذج OKX الموحد — 10 USDT",
    okxAllPlans: "لكل مستخدمي OKX حسب خطة كل مستخدم",
    okxShadow: "ورقي/ظلي على حسابك التجريبي — لا أوامر",
    okxUnavailable: "نموذج OKX الموحد غير متاح (/models/okx-10usdt)",
    okxBody:
      "نموذج عقود دائمة واحد للجميع: Donchian-20 + EMA50 على H1، هامش معزول حتى 2x، مخاطرة كلية حتى 1% شاملة الرسوم والتمويل. البدء بالتجريبي، ولا تصريح ولا موافقة حية ولا تنفيذ.",
    okxPersonal:
      "كل مستخدم على حساب OKX الشخصي الخاص به فقط ويرى ملخص حسابه وحده — دون بوابة ترخيص بيانات مشتركة؛ أسعار التجريبي ليست دليل سوق للترقية.",
    okxLearning: "التعلم اقتراحي فقط",
    okxPlan: "خطتك",
    okxLocked: "مقفل بخطتك",
    learningCardTitle: "التعلّم يقترح والحوكمة تقرّر",
    learningCard:
      "بطاقات تقييم التنفيذ واقتراحات التوليد اقتراح فقط؛ الترقية والتصريح قرار حوكمة بنقرة محمد وحدها.",
  },
  en: {
    title: "Strategies — Stage Pipeline",
    subtitle:
      "One pipeline: hypothesis → generation → simulation → clearance → paper → learning. Every count from its live source; unavailable is named, never a silent zero.",
    proposeOnly: "PROPOSE ONLY",
    railNote:
      "No skipping a stage: crossing is by a registered gate, failure returns without deletion. Learning proposes, governance alone decides — no promotion or clearance from this page.",
    pipelineTitle: "Pipeline stages",
    loading: "Reading stage sources…",
    unavailable: "Unavailable",
    reason: "Why it stands here",
    gate: "Crossing gate",
    next: "Next measurement",
    openSurface: "Open surface",
    knownTitle: "Where do the known strategies stand?",
    knownEmptyTitle: "Paper list unavailable",
    knownEmptyHint:
      "The paper strategy list comes from the device-pushed lab summary mirror (/mirror/lab-summary) and has not arrived yet.",
    paperStage: "Paper",
    production: "Production",
    noProduction: "No production yet",
    registryTitle: "Lab registry",
    registryEntries: "registry entries",
    gateCardTitle: "The crossing gate",
    gateCard:
      "Every transition crosses a gate registered before measurement: a fixed definition, timeframe-tagged evidence net of costs, and live-stream simulation before any new clearance.",
    returnCardTitle: "Return without skipping",
    returnCard:
      "Failure sends a strategy back a stage or quarantines it with a named reason — no silent deletion, no jumping a gate not passed.",
    okxTitle: "Unified OKX model — 10 USDT",
    okxAllPlans: "For every OKX user according to their plan",
    okxShadow: "Paper/shadow on your demo account — no orders",
    okxUnavailable: "Unified OKX model unavailable (/models/okx-10usdt)",
    okxBody:
      "One perpetual model for everyone: Donchian-20 + EMA50 on H1, isolated margin up to 2x, total risk up to 1% incl. fees and funding. Demo first; no clearance, live consent or execution.",
    okxPersonal:
      "Each user operates only their own personal OKX account and sees only their own summary — no shared-data licence gate; demo prices are not market evidence for promotion.",
    okxLearning: "Learning propose-only",
    okxPlan: "Your plan",
    okxLocked: "Locked by your plan",
    learningCardTitle: "Learning proposes, governance decides",
    learningCard:
      "Per-execution scorecards and generation proposals are propose-only; promotion and clearance are a governance decision on Mohamed's tap alone.",
  },
} as const;

export default function StrategiesPipelinePage({
  lang,
  onNavigate,
}: {
  lang: Language;
  onNavigate?: (page: string) => void;
}) {
  const rtl = isRtl(lang);
  const t = UI[rtl ? "ar" : "en"];
  const [selected, setSelected] = useState<StageId>("simulation");

  const lab = useData(() => api.getLabSummary(), 0);
  const queue = useData(() => api.getResearchQueueSummary(), 0);
  const breadth = useData(() => api.getEdgeBreadth(), 0);
  const learning = useData(() => api.getLearningStats(), 0);
  const okxModel = useData(() => api.getOkx10UsdtModel(), 0);

  const labPayload =
    lab.source === "live" ? (lab.data?.payload ?? null) : null;
  const stages = labPayload?.registry.stages ?? null;
  const stageCount = (name: string): number | null =>
    stages ? (stages[name] ?? 0) : null;
  const queueLive = queue.source === "live" ? queue.data : null;
  const breadthLive = breadth.source === "live" ? breadth.data : null;
  const simulationProposals = breadthLive
    ? Object.values(breadthLive.counts_by_status ?? {}).reduce(
        (a, b) => a + b,
        0,
      )
    : null;
  const learningLive = learning.source === "live" ? learning.data : null;
  const okxLive = okxModel.source === "live" ? okxModel.data : null;
  const anyLoading = [lab, queue, breadth, learning].some(
    (s) => s.source === "loading",
  );

  const labUnavailableAr =
    "ملخص المختبر المنعكس من الجهاز لم يصل (/mirror/lab-summary)";
  const labUnavailableEn =
    "device lab-summary mirror has not arrived (/mirror/lab-summary)";

  const views: StageView[] = [
    {
      id: "hypothesis",
      nameAr: "فرضية",
      nameEn: "Hypothesis",
      status: "propose_only",
      count: queueLive ? queueLive.total : null,
      countLabelAr: "في قائمة البحث",
      countLabelEn: "in the research queue",
      unavailableAr: "ملخص قائمة البحث غير متاح (/research/queue/summary)",
      unavailableEn: "research queue summary unavailable (/research/queue/summary)",
      reasonAr:
        "الفرضية تدخل بتعريف قابل للقياس مثبت قبل الاختبار؛ ما لا تعريف له لا يدخل الخط.",
      reasonEn:
        "A hypothesis enters with a measurable definition fixed before testing; undefined ideas never enter the pipeline.",
      gateAr: "تعريف مسجل مسبقاً وبروتوكول قياس معلن",
      gateEn: "Pre-registered definition and declared measurement protocol",
      nextAr: "القائمة تُعمل من الأعلى أولوية؛ القياس الأسبوعي الأحد 20 ديسمبر",
      nextEn: "Queue worked top-down by priority; weekly measurement Sun Dec 20",
      targetPage: "research",
      targetAr: "البحث",
      targetEn: "Research",
    },
    {
      id: "generation",
      nameAr: "توليد",
      nameEn: "Generation",
      status: "propose_only",
      count: stageCount("research"),
      countLabelAr: "متغيراً في مرحلة البحث بالسجل",
      countLabelEn: "variants at research stage in the registry",
      unavailableAr: labUnavailableAr,
      unavailableEn: labUnavailableEn,
      reasonAr:
        "التوليد بإطار M15/H1 وصافي التكاليف؛ الأدلة القديمة غير الموسومة محظورة من الترقية والتصريح الجديد.",
      reasonEn:
        "Generation is M15/H1 and net of costs; legacy untagged evidence is blocked from promotion and new clearance.",
      gateAr: "أدلة موسومة الإطار صافية من التكاليف تتجاوز بوابات المختبر",
      gateEn: "Timeframe-tagged net-of-cost evidence passing the lab gates",
      nextAr: "دورة المختبر الأحد 20 ديسمبر 05:00 واتساع الحافة 06:30",
      nextEn: "Lab cycle Sun Dec 20 05:00, edge breadth 06:30",
      targetPage: "strategy-lab",
      targetAr: "مختبر الاستراتيجيات",
      targetEn: "Strategy Lab",
    },
    {
      id: "simulation",
      nameAr: "محاكاة",
      nameEn: "Simulation",
      status: "propose_only",
      count: stageCount("candidate"),
      countLabelAr: "مرشحاً بانتظار التحقق والمحاكاة",
      countLabelEn: "candidates awaiting validation and simulation",
      unavailableAr: labUnavailableAr,
      unavailableEn: labUnavailableEn,
      reasonAr:
        simulationProposals === null
          ? "اقتراحات محاكاة اتساع الحافة غير متاحة على هذا السطح (/ops/edge-breadth)؛ المحاكاة بأشرطة المنصة دون نظر مستقبلي وبكاليف مشددة."
          : `اقتراحات محاكاة اتساع الحافة: ${simulationProposals}. المحاكاة بأشرطة المنصة دون نظر مستقبلي وبكاليف مشددة.`,
      reasonEn:
        simulationProposals === null
          ? "Edge-breadth simulation proposals unavailable on this surface (/ops/edge-breadth); simulation uses venue bars, no lookahead, stressed costs."
          : `Edge-breadth simulation proposals: ${simulationProposals}. Simulation uses venue bars, no lookahead, stressed costs.`,
      gateAr:
        "محاكاة بث حي: ‎≥30 صفقة، EV>0، PF>1.1، تراجع <8%، ‎≥90 يوماً منها 30 خارج العينة",
      gateEn:
        "Live-stream simulation: ≥30 trades, EV>0, PF>1.1, DD<8%, ≥90 days incl. 30 out-of-sample",
      nextAr: "أول قياس بأدلة M15/H1 صافية التكاليف الأحد 20 ديسمبر",
      nextEn: "First M15/H1 net-of-cost measurement Sun Dec 20",
      targetPage: "strategy-lab",
      targetAr: "مختبر الاستراتيجيات",
      targetEn: "Strategy Lab",
    },
    {
      id: "clearance",
      nameAr: "تصريح",
      nameEn: "Clearance",
      status: "monitoring_only",
      count: stageCount("validated"),
      countLabelAr: "موثّقة مؤهلة لطلب تصريح",
      countLabelEn: "validated, eligible to request clearance",
      unavailableAr: labUnavailableAr,
      unavailableEn: labUnavailableEn,
      reasonAr:
        "التصريح نفسه لكل حساب على الجهاز ويُقرأ من ملف التصريح لا من السجل؛ عدده غير متاح على هذا السطح.",
      reasonEn:
        "Clearance itself is per account on the device, read from the clearance file, never the registry; its count is unavailable on this surface.",
      gateAr: "نجاح محاكاة سارٍ وقرار حوكمة مسجل لكل حساب",
      gateEn: "Valid simulation pass plus a recorded governance decision per account",
      nextAr: "لا تصريح جديد قبل قياس 20 ديسمبر وإعادة التحقق",
      nextEn: "No new clearance before the Dec 20 measurement and revalidation",
      targetPage: "governance",
      targetAr: "مركز الحوكمة",
      targetEn: "Governance Center",
    },
    {
      id: "paper",
      nameAr: "ورق",
      nameEn: "Paper",
      status: "monitoring_only",
      count: stageCount("paper"),
      countLabelAr: "استراتيجية على الورق",
      countLabelEn: "strategies on paper",
      unavailableAr: labUnavailableAr,
      unavailableEn: labUnavailableEn,
      reasonAr:
        "الورق يقيس التنفيذ الحقيقي دون مال حقيقي؛ الإنتاج صفر حتى تتحقق بوابة الإنتاج.",
      reasonEn:
        "Paper measures real execution without real money; production stays zero until the production gate is met.",
      gateAr: "بوابة إنتاج: ‎≥3 استراتيجيات، ‎≥3 رموز، ‎≥20 إشارة حية لكل واحدة، EV>0 وPF>1",
      gateEn: "Production gate: ≥3 strategies, ≥3 symbols, ≥20 live signals each, EV>0, PF>1",
      nextAr: "قراءة ديسمبر وقياس الأحد 20 ديسمبر",
      nextEn: "December reading and the Sun Dec 20 measurement",
      targetPage: "accounts",
      targetAr: "حساباتي ← الاستراتيجية والمكتب",
      targetEn: "My Accounts → Strategy & desk",
    },
    {
      id: "learning",
      nameAr: "تعلّم",
      nameEn: "Learning",
      status: "on_device",
      count: learningLive ? learningLive.total : null,
      countLabelAr: "خبرة تعلم مسجلة",
      countLabelEn: "recorded learning experiences",
      unavailableAr: "إحصاء التعلم غير متاح (/learning/stats)؛ بطاقات التنفيذ على الجهاز",
      unavailableEn: "learning stats unavailable (/learning/stats); scorecards live on the device",
      reasonAr:
        "بطاقات تقييم كل تنفيذ على الجهاز؛ التعلم يقترح توليداً جديداً بحد أدلة ولا يغيّر شيئاً بنفسه.",
      reasonEn:
        "Per-execution scorecards live on the device; learning proposes new generation at an evidence threshold and changes nothing itself.",
      gateAr: "اقتراح بحد أدلة مسجل — والقرار للحوكمة وحدها",
      gateEn: "Proposal at a registered evidence threshold — decision is governance alone",
      nextAr: "رابط التعلم اليومي ومراجعة الأحد 20 ديسمبر",
      nextEn: "Daily learning link and the Sun Dec 20 review",
      targetPage: "learning",
      targetAr: "مركز التعلم",
      targetEn: "Learning Center",
    },
  ];

  const active = views.find((v) => v.id === selected) ?? views[2];
  const production = stageCount("production");

  return (
    <div>
      <PageHeader title={t.title} subtitle={t.subtitle} lang={lang} />
      <Card style={{ borderTop: "3px solid #c9a227", marginBottom: "1rem" }}>
        <div style={{ display: "flex", gap: 10, alignItems: "flex-start", flexWrap: "wrap" }}>
          <StateChip label={t.proposeOnly} color="#c9a227" />
          <div style={{ flex: 1, minWidth: 220, fontSize: "0.78rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.6 }}>
            {t.railNote}
          </div>
        </div>
      </Card>

      <Card style={{ marginBottom: "1rem" }}>
        <SectionLabel lang={lang}>{t.pipelineTitle}</SectionLabel>
        {anyLoading && <LoadingState label={t.loading} lang={lang} />}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            gap: 10,
            marginTop: 8,
          }}
        >
          {views.map((v, i) => (
            <button
              key={v.id}
              type="button"
              onClick={() => setSelected(v.id)}
              aria-pressed={selected === v.id}
              style={{
                textAlign: rtl ? "right" : "left",
                cursor: "pointer",
                borderRadius: 10,
                padding: "0.8rem",
                background:
                  selected === v.id
                    ? "rgba(201,162,39,0.10)"
                    : "var(--card)",
                border:
                  selected === v.id
                    ? "1px solid #c9a227"
                    : "1px solid var(--border)",
                color: "inherit",
              }}
            >
              <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "#c9a227" }}>
                {i + 1} {rtl ? "←" : "→"}
              </div>
              <div style={{ fontSize: "0.95rem", fontFamily: fd(lang), fontWeight: 600, color: "#0c2d4d" }}>
                {rtl ? v.nameAr : v.nameEn}
              </div>
              <div style={{ fontSize: "1.4rem", fontFamily: "var(--font-mono)", fontWeight: 700, lineHeight: 1.2 }}>
                {v.count === null ? "—" : v.count}
              </div>
              <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.5, minHeight: "2.1em" }}>
                {v.count === null
                  ? `${t.unavailable}: ${rtl ? v.unavailableAr : v.unavailableEn}`
                  : rtl
                    ? v.countLabelAr
                    : v.countLabelEn}
              </div>
              <StatusBadge status={v.status} lang={lang} />
            </button>
          ))}
        </div>

        <div style={{ marginTop: "1rem", borderTop: "1px solid var(--border)", paddingTop: "0.8rem" }}>
          <div style={{ fontSize: "0.9rem", fontFamily: fd(lang), fontWeight: 600, marginBottom: 6 }}>
            {rtl ? active.nameAr : active.nameEn}
            {" — "}
            {active.count === null
              ? t.unavailable
              : `${active.count} ${rtl ? active.countLabelAr : active.countLabelEn}`}
          </div>
          {[
            [t.reason, rtl ? active.reasonAr : active.reasonEn],
            [t.gate, rtl ? active.gateAr : active.gateEn],
            [t.next, rtl ? active.nextAr : active.nextEn],
          ].map(([label, value]) => (
            <div key={label} style={{ display: "flex", gap: 10, fontSize: "0.78rem", fontFamily: ff(lang), lineHeight: 1.6, marginBottom: 4 }}>
              <span style={{ flexShrink: 0, color: "#c9a227", fontWeight: 600, minWidth: 110 }}>{label}</span>
              <span style={{ color: "var(--muted-foreground)" }}>{value}</span>
            </div>
          ))}
          {onNavigate && (
            <button
              type="button"
              onClick={() => onNavigate(active.targetPage)}
              style={{
                marginTop: 8,
                cursor: "pointer",
                borderRadius: 8,
                padding: "0.45rem 0.9rem",
                background: "#0c2d4d",
                color: "#c9a227",
                border: "1px solid #c9a227",
                fontFamily: ff(lang),
                fontSize: "0.78rem",
                fontWeight: 600,
              }}
            >
              {t.openSurface}: {rtl ? active.targetAr : active.targetEn}
            </button>
          )}
        </div>
      </Card>

      <Card style={{ marginBottom: "1rem" }}>
        <SectionLabel lang={lang}>{t.knownTitle}</SectionLabel>
        {labPayload ? (
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
            {labPayload.paper.map((p) => (
              <span
                key={p.strategy_id}
                style={{
                  border: "1px solid var(--border)",
                  borderRadius: 999,
                  padding: "0.35rem 0.8rem",
                  fontSize: "0.76rem",
                  fontFamily: ff(lang),
                }}
              >
                {p.asset} · {p.family} — {t.paperStage}
              </span>
            ))}
            <span
              style={{
                border: "1px solid #c9a227",
                borderRadius: 999,
                padding: "0.35rem 0.8rem",
                fontSize: "0.76rem",
                fontFamily: ff(lang),
                color: "#c9a227",
                fontWeight: 600,
              }}
            >
              {t.production}: {production ?? "—"}
              {production === 0 ? ` — ${t.noProduction}` : ""}
            </span>
            <span style={{ fontSize: "0.74rem", fontFamily: ff(lang), color: "var(--muted-foreground)", alignSelf: "center" }}>
              {t.registryTitle}: {labPayload.registry.entries} {t.registryEntries}
            </span>
          </div>
        ) : (
          <EmptyState title={t.knownEmptyTitle} hint={t.knownEmptyHint} lang={lang} />
        )}
      </Card>

      <Card style={{ marginBottom: "1rem", borderTop: "3px solid #c9a227" }}>
        <SectionLabel lang={lang}>{t.okxTitle}</SectionLabel>
        {okxLive ? (
          <div style={{ marginTop: 8 }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
              <StateChip label={t.okxAllPlans} color="#c9a227" />
              <StateChip label={t.okxShadow} color="#0c2d4d" />
              <StateChip label={t.okxLearning} color="#c9a227" />
              {okxLive.cells.map((cell) => (
                <span
                  key={cell}
                  style={{
                    border: "1px solid var(--border)",
                    borderRadius: 999,
                    padding: "0.35rem 0.8rem",
                    fontSize: "0.76rem",
                    fontFamily: "var(--font-mono)",
                  }}
                >
                  {cell}
                </span>
              ))}
            </div>
            <div style={{ fontSize: "0.78rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.6 }}>
              {t.okxBody}
            </div>
            <div style={{ fontSize: "0.78rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.6, marginTop: 4 }}>
              {t.okxPersonal}
              {" · "}
              {t.okxLearning}: {okxLive.learning.closed_shadow_trades}/
              {okxLive.learning.governance_review_threshold}
            </div>
            <div style={{ fontSize: "0.78rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.6, marginTop: 4 }}>
              {t.okxPlan}: {okxLive.caller_access.plan ?? "—"}
              {Object.entries(okxLive.caller_access.features)
                .filter(([, f]) => !f.enabled)
                .map(([name]) => ` · ${name}: ${t.okxLocked}`)
                .join("")}
            </div>
          </div>
        ) : (
          <EmptyState title={t.okxTitle} hint={t.okxUnavailable} lang={lang} />
        )}
      </Card>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10 }}>
        {[
          [t.gateCardTitle, t.gateCard],
          [t.returnCardTitle, t.returnCard],
          [t.learningCardTitle, t.learningCard],
        ].map(([title, body]) => (
          <Card key={title}>
            <div style={{ fontSize: "0.85rem", fontFamily: fd(lang), fontWeight: 600, color: "#0c2d4d", marginBottom: 5 }}>
              {title}
            </div>
            <div style={{ fontSize: "0.76rem", fontFamily: ff(lang), color: "var(--muted-foreground)", lineHeight: 1.6 }}>
              {body}
            </div>
          </Card>
        ))}
      </div>
    </div>
  );
}
