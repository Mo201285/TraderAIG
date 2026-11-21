import { useRef, useState } from "react";
import { motion, useInView, useReducedMotion } from "framer-motion";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { Environment } from "@react-three/drei";
import * as THREE from "three";
import type { Language } from "../../types";
import { toneColors } from "../../design/tokens";
import { Btn, Card, SectionLabel, StateChip, ff, fd, isRtl } from "../ui/shared";

interface Props {
  lang: Language;
  onOpenApp: () => void;
  onRequestAccess: () => void;
  onLangToggle: () => void;
}

const CANDLE_COUNT = 30;
const CANDLE_LAYOUT = Array.from({ length: CANDLE_COUNT }, (_, index) => {
  const progress = index / (CANDLE_COUNT - 1);
  const angle = progress * Math.PI * 5.5;
  const radius = 1.08 - progress * 0.72;
  const trend = Math.sin(index * 0.48) * 0.14;
  const open = trend + Math.sin(index * 1.17) * 0.12;
  const close = trend + Math.sin(index * 1.17 + 1.2) * 0.12;
  const high = Math.max(open, close) + 0.12 + (index % 3) * 0.035;
  const low = Math.min(open, close) - 0.1 - (index % 4) * 0.025;
  const center = (high + low) / 2;

  return {
    x: Math.sin(angle) * radius,
    y: -1.15 + progress * 2.3 + Math.sin(angle) * 0.12 + center,
    z: Math.cos(angle) * radius * 0.48,
    body: Math.max(Math.abs(close - open), 0.075),
    bodyOffset: (open + close) / 2 - center,
    wick: high - low,
    isBull: close >= open,
  };
});

const VORTEX_CURVES = [0, Math.PI].map((phase) =>
  new THREE.CatmullRomCurve3(
    Array.from({ length: 97 }, (_, index) => {
      const progress = index / 96;
      const angle = progress * Math.PI * 5.5 + phase;
      const radius = 1.2 - progress * 0.84;
      return new THREE.Vector3(
        Math.sin(angle) * radius,
        -1.3 + progress * 2.6,
        Math.cos(angle) * radius * 0.48,
      );
    }),
  ),
);

function AnimatedCandles({ reducedMotion }: { reducedMotion: boolean }) {
  const group = useRef<THREE.Group>(null);
  const pulseLight = useRef<THREE.PointLight>(null);
  const pulseSpark = useRef<THREE.Group>(null);
  const { width, height } = useThree((state) => state.size);
  const horizontalScale = Math.min(1.8, Math.max(1, width / Math.max(height, 1) / 0.94));

  useFrame((state) => {
    if (!group.current || reducedMotion) return;

    const pulseProgress = (state.clock.elapsedTime * 0.18) % 1;
    const pulseCenter = pulseProgress * (CANDLE_COUNT - 1);
    group.current.children.forEach((child, index) => {
      const candle = CANDLE_LAYOUT[index];
      if (!child || !candle) return;

      const pulse = Math.max(0, 1 - Math.abs(index - pulseCenter));
      const wickMesh = child.children[0] as THREE.Mesh | undefined;
      const bodyMesh = child.children[1] as THREE.Mesh | undefined;
      const wickMaterial = wickMesh?.material as THREE.MeshStandardMaterial | undefined;
      const bodyMaterial = bodyMesh?.material as THREE.MeshStandardMaterial | undefined;
      if (wickMaterial) wickMaterial.emissiveIntensity = 0.2 + pulse * 1.2;
      if (bodyMaterial) bodyMaterial.emissiveIntensity = 0.24 + pulse * 1.8;
    });

    if (pulseLight.current) {
      const lowerIndex = Math.floor(pulseCenter);
      const upperIndex = Math.min(lowerIndex + 1, CANDLE_COUNT - 1);
      const lower = CANDLE_LAYOUT[lowerIndex];
      const upper = CANDLE_LAYOUT[upperIndex];
      if (lower && upper) {
        pulseLight.current.position.set(
          THREE.MathUtils.lerp(lower.x, upper.x, pulseCenter - lowerIndex) * horizontalScale,
          THREE.MathUtils.lerp(lower.y, upper.y, pulseCenter - lowerIndex),
          THREE.MathUtils.lerp(lower.z, upper.z, pulseCenter - lowerIndex) + 0.3,
        );
        pulseSpark.current?.position.copy(pulseLight.current.position);
      }
    }
  });

  return (
    <group position={[0, 0, 0.2]}>
      <pointLight
        ref={pulseLight}
        position={[0, -1.15, 0.5]}
        color={toneColors.ok}
        intensity={1.6}
        distance={2.2}
        decay={2}
      />
      <group ref={pulseSpark} position={[0, -1.15, 0.5]}>
        <mesh>
          <sphereGeometry args={[0.11, 16, 16]} />
          <meshBasicMaterial
            color={toneColors.ok}
            transparent
            opacity={0.14}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </mesh>
        <mesh>
          <sphereGeometry args={[0.035, 12, 12]} />
          <meshBasicMaterial color={toneColors.ok} toneMapped={false} />
        </mesh>
      </group>
      <group ref={group} scale={[horizontalScale, 1, 1]}>
        {CANDLE_LAYOUT.map((candle, index) => (
          <group key={index} position={[candle.x, candle.y, candle.z]}>
            <mesh scale={[1, candle.wick, 1]}>
              <boxGeometry args={[0.025, 1, 0.025]} />
              <meshStandardMaterial
                color={candle.isBull ? toneColors.ok : toneColors.danger}
                emissive={candle.isBull ? toneColors.ok : toneColors.danger}
                emissiveIntensity={0.2}
                metalness={0.2}
                roughness={0.32}
              />
            </mesh>
            <mesh position={[0, candle.bodyOffset, 0]} scale={[1, candle.body, 1]}>
              <boxGeometry args={[0.08, 1, 0.08]} />
              <meshStandardMaterial
                color={candle.isBull ? toneColors.ok : toneColors.danger}
                emissive={candle.isBull ? toneColors.ok : toneColors.danger}
                emissiveIntensity={0.24}
                metalness={0.1}
                roughness={0.3}
              />
            </mesh>
          </group>
        ))}
      </group>
    </group>
  );
}

function AnimatedVortex({ reducedMotion }: { reducedMotion: boolean }) {
  const group = useRef<THREE.Group>(null);

  useFrame((state) => {
    if (!group.current || reducedMotion) return;
    group.current.rotation.y = state.clock.elapsedTime * 0.08;
  });

  return (
    <group ref={group}>
      {VORTEX_CURVES.map((curve, index) => (
        <group key={index} position={[0, 0, 0.2]}>
          <mesh>
            <tubeGeometry args={[curve, 120, 0.065, 6, false]} />
            <meshBasicMaterial
              color={index === 0 ? toneColors.info : toneColors.ok}
              transparent
              opacity={0.1}
              blending={THREE.AdditiveBlending}
              depthWrite={false}
            />
          </mesh>
          <mesh>
            <tubeGeometry args={[curve, 120, 0.022, 6, false]} />
            <meshBasicMaterial
              color={index === 0 ? toneColors.info : toneColors.ok}
              transparent
              opacity={0.62}
              blending={THREE.AdditiveBlending}
              depthWrite={false}
            />
          </mesh>
        </group>
      ))}
    </group>
  );
}

function CandlestickScene({ reducedMotion }: { reducedMotion: boolean }) {
  return (
    <group>
      <AnimatedVortex reducedMotion={reducedMotion} />
      <AnimatedCandles reducedMotion={reducedMotion} />
    </group>
  );
}

const C = {
  en: {
    nav: ["Platform", "Research", "Governance", "Execution", "Pricing"],
    badge: "EVIDENCE-DRIVEN TRADING SYSTEM",
    visualTitle: "Governed workflow",
    visualCaption: "Illustrative scene; no live account data",
    evidencePillar: "Evidence",
    evidenceValue: "Recorded sources",
    researchPillar: "Research",
    researchValue: "Testable theses",
    governancePillar: "Governance",
    governanceValue: "Review before promotion",
    heroTitle: "The institutional operating core for disciplined capital allocation.",
    heroSub:
      "TraderAIG fuses research intelligence, validation, governance, and execution into one auditable operating loop built for serious operators who demand process over guesswork.",
    heroCta: "Open the operating core",
    heroSecondary: "Request access",
    thesisSection: "The thesis",
    thesisTitle: "The highest-conviction systems are built on evidence, not intuition.",
    thesisBody:
      "Markets reward operators with process, not promises. TraderAIG turns raw research into structured strategies, applies rigorous paper validation, and enforces governance before any live exposure. The result is a premium execution framework designed to learn, verify, and improve with discipline.",
    howTitle: "The eight-step core loop",
    howHint: "Click a step to walk the loop every decision runs through.",
    journey: [
      { step: "01", title: "Observe", desc: "Market structure, liquidity, session context and evidence are collected into the research workspace — nothing enters the loop without a recorded source." },
      { step: "02", title: "Understand", desc: "Each setup becomes a readable thesis: scenarios, probabilities and the evidence behind them — reasoning you can follow, not a signal to trust." },
      { step: "03", title: "Verify", desc: "Every candidate is replayed deterministically over real M1 history — in-sample and out-of-sample — before it earns any trust." },
      { step: "04", title: "Decide", desc: "Score, risk and allocation checks decide what advances. Every decision carries its reason." },
      { step: "05", title: "Govern", desc: "Approvals, vetoes and quarantines run through one governed control plane — no surface can bypass it, and no AI can promote itself." },
      { step: "06", title: "Execute", desc: "Approved strategies run paper-first through a promotion queue; live execution stays behind a governed gate." },
      { step: "07", title: "Learn", desc: "Every trade becomes a learning record — wins, mistakes and patterns with the regime and session that produced them." },
      { step: "08", title: "Improve", desc: "Learning feeds the next research cycle, so the loop measurably sharpens instead of drifting." },
    ],
    paperTitle: "Why paper-first matters",
    paperBody:
      "Most traders burn capital calibrating a strategy. Paper execution isolates process quality from market luck: the same promotion queue, the same risk gates, the same audit trail — before a single real dollar moves.",
    auditTitle: "Explainable. Auditable. Accountable.",
    auditBody:
      "Every promotion, veto, handoff, and execution is written to an append-only audit trail. Strategy Lab maps each validation to its trade observations, regimes, and sessions — so results are provable, not vibes.",
    teaserTitle: "Strategy Lab preview",
    teaserBody:
      "20 setup families run every bar. Each observation is scored, gated by trigger confirmations, grouped by regime and session, and promoted only when the numbers clear. Subscribers see the full pipeline.",
    pricingTitle: "Pricing & entitlements",
    tiers: [
      { name: "Free", price: "$0", desc: "Observe the workspace. See validated research in read-only mode.", features: ["Evidence board", "Read-only theses", "Public audit trail", "Weekly digest"], cta: "Start observing", featured: false },
      { name: "Pro", price: "$129/mo", desc: "Run paper workflows and replay your own observations.", features: ["Paper workflow center", "Observation builder", "Replay on own symbols", "Learning clusters"], cta: "Go Pro", featured: false },
      { name: "Institutional", price: "$399/mo", desc: "Full Strategy Lab control, promotions, and replay intelligence.", features: ["Strategy Lab full validation", "Promotion queue control", "Multi-asset watchlist (10)", "What-you-unlock-next roadmap"], cta: "Talk to us", featured: true },
    ],
    faq: [
      { q: "Is this a brokerage or a signal service?", a: "Neither. It is an operating core: research, validation, paper execution, and learning live in one governed workflow. You keep your own execution venue." },
      { q: "How are strategies validated?", a: "Deterministic replay over real M1 history, split in-sample/out-of-sample, grouped by regime and session, gated by trigger confirmations and risk review. Only survivors get promoted." },
      { q: "What does paper-first mean exactly?", a: "Approved strategies move through a promotion queue into a paper executor that respects the same risk policy as live — but trades no real capital." },
      { q: "Can I upgrade later?", a: "Yes. Your saved strategies, learning records, and audit history carry across tiers." },
      { q: "How do I get access?", a: "Request access on the login screen. Institutional onboarding is reviewed manually." },
    ],
    finalTitle: "Stop trading on vibes.",
    finalBody: "Start operating on process.",
    footerRights: "© 2026 TraderAIG. Paper-first. Audit-everything.",
    pricingFeatured: "FEATURED",
  },
  ar: {
    nav: ["المنصة", "البحث", "الحوكمة", "التنفيذ", "الأسعار"],
    badge: "نظام التداول القائم على الأدلة",
    visualTitle: "سير عمل محكوم",
    visualCaption: "مشهد توضيحي؛ لا يعرض بيانات حساب حيّة",
    evidencePillar: "الأدلة",
    evidenceValue: "مصادر مسجّلة",
    researchPillar: "البحث",
    researchValue: "أطروحات قابلة للاختبار",
    governancePillar: "الحوكمة",
    governanceValue: "مراجعة قبل الترقية",
    heroTitle: "نظام التشغيل المؤسسي للقرارات المنظمة ورأس المال المدروس.",
    heroSub: "يجمع TraderAIG بين البحث الذكي والتحقق والحوكمة والتنفيذ في حلقة تشغيلية موثقة مصممة للمتداولين الجادين الذين يفضلون النظام على التخمين.",
    heroCta: "افتح نظام التشغيل",
    heroSecondary: "طلب وصول",
    thesisSection: "الأطروحة",
    thesisTitle: "أقوى الأنظمة تتشكل من أدلة لا من أحاسيس.",
    thesisBody:
      "السوق يكافئ العمليات المدروسة لا الوعود. يحوّل TraderAIG البحث إلى استراتيجيات منظمة، ويطبق تحققًا ورقيًا صارمًا، ويضع الحوكمة قبل أي تعرض حقيقي. النتيجة هي إطار تنفيذ فاخر مصمم للتعلّم والتحقق والتحسين بشكل منضبط.",
    howTitle: "حلقة النواة بثماني خطوات",
    howHint: "اضغط أي خطوة لتتصفّح الحلقة التي يمرّ بها كل قرار.",
    journey: [
      { step: "01", title: "راقب", desc: "بنية السوق والسيولة وسياق الجلسة والأدلة تُجمع في مساحة البحث — لا شيء يدخل الحلقة دون مصدر مسجَّل." },
      { step: "02", title: "افهم", desc: "كل إعداد يصير أطروحة قابلة للقراءة: سيناريوهات واحتمالات وأدلتها — منطق تتبعه، لا إشارة تثق بها." },
      { step: "03", title: "تحقق", desc: "كل مرشح يُعاد تشغيله بشكل حتمي على تاريخ M1 حقيقي — داخل وخارج العينة — قبل أن يكسب أي ثقة." },
      { step: "04", title: "قرّر", desc: "الدرجة والمخاطر وفحص التوزيع تقرّر ما يتقدّم. كل قرار يحمل سببه." },
      { step: "05", title: "احكُم", desc: "الموافقات والرفض والحجر تمرّ عبر لوحة تحكم واحدة محكومة — لا سطح يتجاوزها، ولا ذكاء اصطناعي يرقّي نفسه." },
      { step: "06", title: "نفّذ", desc: "الاستراتيجيات المعتمدة تعمل ورقياً أولاً عبر قائمة الترقية؛ التنفيذ الحيّ يبقى خلف بوابة محكومة." },
      { step: "07", title: "تعلّم", desc: "كل صفقة تصبح سجل تعلّم — أرباح وأخطاء وأنماط مع النظام والجلسة التي أنتجتها." },
      { step: "08", title: "حسّن", desc: "التعلّم يغذّي دورة البحث التالية، فتصبح الحلقة أكثر حدة بدل أن تتلاشى." },
    ],
    paperTitle: "لماذا الورق أولاً؟",
    paperBody:
      "معظم المتداولين يحرقون رأس المال لضبط استراتيجية. التنفيذ الورقي يعزل جودة العملية عن حظ السوق: نفس قائمة الترقية، نفس بوابات المخاطر، نفس مسار التدقيق — قبل أن يتحرك أي دولار حقيقي.",
    auditTitle: "قابل للتفسير. موثّق. محاسب عليه.",
    auditBody:
      "كل ترقية أو رفض أو تسليم أو تنفيذ يُكتب في سجل تدقيق لا يُستبدل. مختبر الاستراتيجيات يربط كل تحقق بمشاهداته وأنظمته وجلساته — نتائج قابلة للإثبات.",
    teaserTitle: "معاينة مختبر الاستراتيجيات",
    teaserBody:
      "20 عائلة إعدادات تعمل كل شمعة. كل مشاهدة تُقيّم، وتُمَر عبر تأكيدات الإشارات، وتُجمّع حسب النظام والجلسة، ولا تُرقّى إلا إذا اجتازت الأرقام. المشتركون يرون خط الإنتاج كاملاً.",
    pricingTitle: "الأسعار والمزايا",
    tiers: [
      { name: "مجاني", price: "$0", desc: "راقب مساحة العمل. شاهد الأبحاث الموثّقة للقراءة فقط.", features: ["لوحة الأدلة", "رؤى للقراءة فقط", "مسار تدقيق عام", "نشرة أسبوعية"], cta: "ابدأ الملاحظة", featured: false },
      { name: "Pro", price: "$129/شهر", desc: "شغّل سير عمل الورق وأعد تشغيل مشاهداتك.", features: ["مركز سير عمل الورق", "بناء المشاهدات", "إعادة التشغيل على أصولك", "تجميعات التعلم"], cta: "ترقية", featured: false },
      { name: "مؤسسي", price: "$399/شهر", desc: "تحكم كامل بالمختبر والترقيات وذكاء إعادة التشغيل.", features: ["تحقق كامل بالمختبر", "قائمة ترقية محكومة", "متابعة متعددة الأصول (10)", "خارطة ما تفتحه لاحقاً"], cta: "تواصل معنا", featured: true },
    ],
    faq: [
      { q: "هل هذا وسيط أو خدمة إشارات؟", a: "لا شيء منهما. إنه نظام تشغيل: البحث والتحقق والتنفيذ الورقي والتعلم في سير عمل واحد محكوم. وتبقي على منصة تنفيذك الخاصة." },
      { q: "كيف تُتحقق الاستراتيجيات؟", a: "إعادة تشغيل محدّدة على تاريخ M1 حقيقي، تقسيم داخل/خارج العينة، تجميع حسب النظام والجلسة، مرور عبر تأكيدات الإشارات ومراجعة المخاطر. فقط الناجي يُرقّى." },
      { q: "ماذا يعني الورق أولاً بالضبط؟", a: "الاستراتيجيات المعتمدة تمر عبر قائمة ترقية إلى منفذ ورقي يحترم نفس سياسة المخاطر كالتداول المباشر — لكن دون رأس مال حقيقي." },
      { q: "هل يمكنني الترقية لاحقاً؟", a: "نعم. استراتيجياتك وسجلات تعلمك ومسار تدقيقك تنتقل عبر الباقات." },
      { q: "كيف أحصل على الوصول؟", a: "اطلب الوصول من شاشة تسجيل الدخول. الإعداد المؤسسي يُراجع يدوياً." },
    ],
    finalTitle: "توقف عن التداول على الأحاسيس.",
    finalBody: "ابدأ بالعمل على العملية.",
    footerRights: "© 2026 TraderAIG. ورق أولاً. تدقيق لكل شيء.",
    pricingFeatured: "مميز",
  },
} as const;

export default function LandingPage({ lang, onOpenApp, onRequestAccess, onLangToggle }: Props) {
  const t = C[lang];
  const rtl = isRtl(lang);
  const reducedMotion = useReducedMotion() ?? false;
  const sceneRef = useRef<HTMLDivElement>(null);
  const sceneInView = useInView(sceneRef, { amount: 0.1 });
  const [openFaq, setOpenFaq] = useState<number | null>(0);
  const [activeStep, setActiveStep] = useState(0);

  return (
    <div className="landing-shell" dir={rtl ? "rtl" : "ltr"}>
      <div className="background-blur bg-blur-one" />
      <div className="background-blur bg-blur-two" />
      <div className="background-blur bg-blur-three" />

      <motion.header
        className="landing-topbar"
        initial={reducedMotion ? false : { opacity: 0, y: -18 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: reducedMotion ? 0 : 0.55, ease: "easeOut" }}
      >
        <div className="landing-topbar-inner">
          <div className="brand-block">
            <svg className="brand-mark" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <path d="M3 14L7 8L11 11L15 5L17 7" stroke="var(--primary)" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span className="brand-name">TraderAIG</span>
          </div>
          <span className="brand-badge">{t.badge}</span>
          <div className="topbar-spacer" />
          <nav className="topbar-nav" aria-label="Main navigation">
            {t.nav.map((n) => (
              <span key={n}>{n}</span>
            ))}
          </nav>
          <button className="lang-toggle" onClick={onLangToggle} type="button">
            {lang === "en" ? "ع" : "EN"}
          </button>
          <Btn variant="primary" onClick={onOpenApp} style={{ fontSize: "0.72rem" }}>
            {lang === "ar" ? "دخول" : "Sign in"}
          </Btn>
        </div>
      </motion.header>

      <main className="landing-content">
        <section className="hero-section">
          <motion.div
            className="hero-copy"
            initial={reducedMotion ? false : { opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: reducedMotion ? 0 : 0.6, ease: "easeOut" }}
          >
            <span className="eyebrow">{t.badge}</span>
            <h1>{t.heroTitle}</h1>
            <p>{t.heroSub}</p>
            <div className="cta-row">
              <Btn variant="primary" onClick={onOpenApp}>{t.heroCta}</Btn>
              <Btn variant="ghost" onClick={onRequestAccess}>{t.heroSecondary}</Btn>
            </div>
            <div className="hero-pills" aria-label="Feature keywords">
              <StateChip label="EVIDENCE" color="#7dd3fc" />
              <StateChip label="PAPER" color="#f59e0b" />
              <StateChip label="RISK" color="#22c55e" />
              <StateChip label="AUDIT" color="#a78bfa" />
            </div>
          </motion.div>

          <motion.div
            className="hero-visual glass-panel"
            initial={reducedMotion ? false : { opacity: 0, scale: 0.96 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: reducedMotion ? 0 : 0.7, ease: "easeOut" }}
          >
            <div className="visual-pill-row">
              <span
                style={{
                  fontFamily: rtl ? ff(lang) : "var(--font-mono)",
                  letterSpacing: rtl ? 0 : undefined,
                }}
              >
                {t.visualTitle}
              </span>
              <span
                className="visual-illustration-label"
                style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}
              >
                {t.visualCaption}
              </span>
            </div>
            <div ref={sceneRef} className="scene-frame" aria-hidden="true">
              <Canvas
                camera={{ position: [0, 0, 4.4], fov: 48 }}
                frameloop={reducedMotion || !sceneInView ? "demand" : "always"}
                dpr={[1, 1.5]}
                gl={{ alpha: true }}
                style={{ position: "absolute", inset: 0, width: "100%", height: "100%" }}
              >
                <ambientLight intensity={1.2} />
                <directionalLight position={[2, 2, 2]} intensity={1.6} color={toneColors.info} />
                <directionalLight position={[-2, -1, 2]} intensity={0.8} color={toneColors.ok} />
                <Environment preset="city" />
                <CandlestickScene reducedMotion={reducedMotion} />
              </Canvas>
            </div>
            <div className="visual-pillars" aria-label={t.visualTitle}>
              <div>
                <span className="pillar-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>
                  {t.evidencePillar}
                </span>
                <strong style={{ fontFamily: ff(lang) }}>{t.evidenceValue}</strong>
              </div>
              <div>
                <span className="pillar-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>
                  {t.researchPillar}
                </span>
                <strong style={{ fontFamily: ff(lang) }}>{t.researchValue}</strong>
              </div>
              <div>
                <span className="pillar-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>
                  {t.governancePillar}
                </span>
                <strong style={{ fontFamily: ff(lang) }}>{t.governanceValue}</strong>
              </div>
            </div>
          </motion.div>
        </section>

        <section className="thesis-section">
          <Card className="glass-panel thesis-card">
            <SectionLabel lang={lang}>{t.thesisSection}</SectionLabel>
            <h2>{t.thesisTitle}</h2>
            <p>{t.thesisBody}</p>
          </Card>
        </section>

        <section className="loop-section">
          <h2>{t.howTitle}</h2>
          <p className="section-muted">{t.howHint}</p>
          <div className="journey-grid">
            {t.journey.map((j, i) => (
              <button
                key={j.step}
                type="button"
                className={`journey-step ${activeStep === i ? "active" : ""}`}
                onClick={() => setActiveStep(i)}
              >
                <span className="journey-step-index">{j.step}</span>
                <span className="journey-step-title">{j.title}</span>
              </button>
            ))}
          </div>
          <Card className="glass-panel journey-detail">
            <div className="journey-detail-head">
              <span className="journey-step-index detail-index">{t.journey[activeStep].step}</span>
              <h3>{t.journey[activeStep].title}</h3>
            </div>
            <p>{t.journey[activeStep].desc}</p>
          </Card>
        </section>

        <section className="info-grid">
          <Card className="glass-panel info-card">
            <SectionLabel lang={lang}>{lang === "ar" ? "لماذا الورق أولاً" : "WHY PAPER-FIRST"}</SectionLabel>
            <h3>{t.paperTitle}</h3>
            <p>{t.paperBody}</p>
          </Card>
          <Card className="glass-panel info-card">
            <SectionLabel lang={lang}>{lang === "ar" ? "التدقيق" : "AUDIT"}</SectionLabel>
            <h3>{t.auditTitle}</h3>
            <p>{t.auditBody}</p>
          </Card>
        </section>

        <section className="preview-section">
          <Card className="glass-panel preview-card">
            <SectionLabel lang={lang}>STRATEGY LAB</SectionLabel>
            <h3>{t.teaserTitle}</h3>
            <p>{t.teaserBody}</p>
            <div className="preview-tags">
              {[
                "ob_mitigation",
                "session_high_low_sweep",
                "compression_expansion",
                "breaker_retest",
                "put_sweep_reclaim",
              ].map((tag) => (
                <StateChip key={tag} label={tag} color="#f59e0b" />
              ))}
            </div>
          </Card>
        </section>

        <section className="pricing-section">
          <h2>{t.pricingTitle}</h2>
          <div className="pricing-grid">
            {t.tiers.map((tier) => (
              <Card key={tier.name} className={`glass-panel pricing-card ${tier.featured ? "featured" : ""}`}>
                {tier.featured && <div className="pricing-badge">{t.pricingFeatured}</div>}
                <div className="tier-name">{tier.name}</div>
                <div className="tier-price">{tier.price}</div>
                <div className="tier-desc">{tier.desc}</div>
                <ul className="tier-features">
                  {tier.features.map((feature) => (
                    <li key={feature}>
                      <span>✓</span>
                      <span>{feature}</span>
                    </li>
                  ))}
                </ul>
                <Btn variant={tier.featured ? "primary" : "ghost"} style={{ width: "100%" }}>
                  {tier.cta}
                </Btn>
              </Card>
            ))}
          </div>
        </section>

        <section className="faq-section">
          <h2>{lang === "ar" ? "الأسئلة الشائعة" : "FAQ"}</h2>
          <div className="faq-list">
            {t.faq.map((item, index) => (
              <Card
                key={item.q}
                className="glass-panel faq-item"
                onClick={() => setOpenFaq(openFaq === index ? null : index)}
              >
                <div className="faq-question-row">
                  <span>{item.q}</span>
                  <span className="faq-toggle">{openFaq === index ? "−" : "+"}</span>
                </div>
                {openFaq === index && <p>{item.a}</p>}
              </Card>
            ))}
          </div>
        </section>

        <section className="final-cta">
          <h2>{t.finalTitle}</h2>
          <p>{t.finalBody}</p>
          <Btn variant="primary" onClick={onOpenApp} style={{ fontSize: "0.85rem", padding: "10px 22px" }}>
            {t.heroCta}
          </Btn>
        </section>
      </main>

      <footer className="landing-footer">{t.footerRights}</footer>
    </div>
  );
}
