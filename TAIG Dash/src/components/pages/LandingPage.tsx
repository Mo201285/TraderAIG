import { useEffect, useRef, useState } from "react";
import { motion, useInView, useReducedMotion } from "framer-motion";
import { Canvas, useFrame, useThree } from "@react-three/fiber";
import { RGBELoader } from "three/examples/jsm/loaders/RGBELoader.js";
import * as THREE from "three";
import { toneColors } from "../../design/tokens";
import type { Language } from "../../types";
import { Btn, Card, SectionLabel, StateChip, ff, isRtl } from "../ui/shared";

interface Props {
  lang: Language;
  onOpenApp: () => void;
  onRequestAccess: () => void;
  onLangToggle: () => void;
}

// Self-hosted HDRI environment (2026-12-26): same "Potsdamer Platz" 1k
// asset the drei preset="city" fetched at runtime from raw.githack.com
// (redirect raw.githubusercontent.com), now served from our own origin
// so CSP connect-src needs no third-party hosts. Poly Haven CC0; see
// public/env/potsdamer-platz.LICENSE.txt. Loads async without
// suspending: scene lights render first, environment reflections join
// when ready, and a failed fetch leaves the lit scene intact.
const HDRI_ENV_URL = "/env/potsdamer-platz-1k-7afe4c2f.hdr";

function SelfHostedEnvironment() {
  const gl = useThree((state) => state.gl);
  const scene = useThree((state) => state.scene);
  useEffect(() => {
    let cancelled = false;
    let renderTarget: THREE.WebGLRenderTarget | null = null;
    new RGBELoader().load(
      HDRI_ENV_URL,
      (texture) => {
        if (cancelled) {
          texture.dispose();
          return;
        }
        texture.mapping = THREE.EquirectangularReflectionMapping;
        const pmrem = new THREE.PMREMGenerator(gl);
        renderTarget = pmrem.fromEquirectangular(texture);
        scene.environment = renderTarget.texture;
        texture.dispose();
        pmrem.dispose();
      },
      undefined,
      () => {
        // Environment is an enhancement over the scene lights; a failed
        // fetch must never blank the landing scene.
      },
    );
    return () => {
      cancelled = true;
      scene.environment = null;
      renderTarget?.dispose();
    };
  }, [gl, scene]);
  return null;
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
    heroTitlePrefix: "Where a trading decision is built ",
    heroTitleGold: "on evidence",
    heroTitleSuffix: ", not intuition.",
    heroSub:
      "An institutional multi-layer investment operating system — research proposes, governance decides, disciplined execution, clear entitlements — turning decisions from intuition into documented evidence.",
    heroCta: "Discover the platform",
    heroSecondary: "Explore the platform",
    stats: [
      { value: "6", label: "Truth Chain links", count: 6 },
      { value: "4", label: "System layers", count: 4 },
      { value: "22", label: "Closed round trips", count: 22 },
      { value: "1% / 3% / 10%", label: "Risk policy", count: null },
    ],
    layersTitle: "The four system layers",
    layers: [
      { title: "Governance", desc: "alone decides", detail: "Approvals, vetoes, quarantines — no surface bypasses it", featured: true },
      { title: "Research", desc: "proposes", detail: "Testable theses with recorded sources", featured: false },
      { title: "Execution", desc: "disciplined, one engine per account", detail: "Live execution behind a governed gate", featured: false },
      { title: "Entitlements", desc: "governed access", detail: "Free, Pro and Institutional plans with clear permissions", featured: false },
    ],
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
      "20 setup families run every bar. Each observation is scored, gated by trigger confirmations, grouped by regime and session, and promoted only when the numbers clear. Platform members see the full pipeline.",
    pricingTitle: "Plans & entitlements — launch pending",
    tiers: [
      { name: "FREE", price: "Free", desc: "Opens at launch — not available for purchase yet. No payment, no activation, no return promise.", features: ["Read-only view"], cta: "Create an account to follow", featured: false },
      { name: "STARTER", price: "Price announced at launch", desc: "Opens at launch — not available for purchase yet. No payment, no activation, no return promise.", features: ["Governed trading"], cta: "Create an account to follow", featured: false },
      { name: "PRO", price: "Price announced at launch", desc: "Opens at launch — not available for purchase yet. No payment, no activation, no return promise.", features: ["Governed trading", "Strategy copying", "Multi-account"], cta: "Create an account to follow", featured: false },
      { name: "INSTITUTIONAL", price: "Price announced at launch", desc: "Opens at launch — not available for purchase yet. No payment, no activation, no return promise.", features: ["Read-only view", "Governed trading", "Strategy copying", "Multi-account", "Risk policy management", "API access", "Challenge management"], cta: "Create an account to follow", featured: true },
    ],
    faq: [
      { q: "Is this a brokerage or a signal service?", a: "Neither. It is an operating core: research, validation, paper execution, and learning live in one governed workflow. You keep your own execution venue." },
      { q: "How are strategies validated?", a: "Deterministic replay over real M1 history, split in-sample/out-of-sample, grouped by regime and session, gated by trigger confirmations and risk review. Only survivors get promoted." },
      { q: "What does paper-first mean exactly?", a: "Approved strategies move through a promotion queue into a paper executor that respects the same risk policy as live — but trades no real capital." },
      { q: "Can I upgrade later?", a: "Plans are launch pending and not for sale yet; pricing and upgrade paths will be announced only after the launch gates." },
      { q: "How do I get access?", a: "Create an account from the sign-in screen (name, email and password, then an email confirmation code). Your account starts free and inactive; institutional setup is reviewed manually after you sign in." },
    ],
    finalTitle: "Stop trading on vibes.",
    finalBody: "Start operating on process.",
    footerRights: "© 2026 TraderAIG. Paper-first. Audit-everything.",
    pricingFeatured: "LAUNCH PENDING",
  },
  ar: {
    nav: ["المنصة", "البحث", "الحوكمة", "التنفيذ", "الأسعار"],
    badge: "نظام التداول القائم على الأدلة",
    visualTitle: "سير عمل محكوم",
    visualCaption: "مشهد توضيحي؛ لا يعرض بيانات حساب حيّة",
    evidencePillar: "الأدلة",
    evidenceValue: "مصادر مسجلة",
    researchPillar: "البحث",
    researchValue: "فرضيات قابلة للاختبار",
    governancePillar: "الحوكمة",
    governanceValue: "مراجعة قبل الترقية",
    heroTitlePrefix: "حيث يُبنى قرار التداول ",
    heroTitleGold: "على دليل",
    heroTitleSuffix: "، لا على حدس.",
    heroSub: "نظام تشغيل استثماري مؤسسي متعدد الطبقات — بحث يقترح، حوكمة تقرّر، تنفيذ منضبط، واستحقاقات واضحة — يحوّل القرار من حدس إلى دليل موثّق.",
    heroCta: "تعرّف على المنصة",
    heroSecondary: "استكشف المنصة",
    stats: [
      { value: "6", label: "حلقات سلسلة الحقيقة", count: 6 },
      { value: "4", label: "طبقات النظام", count: 4 },
      { value: "22", label: "صفقة مكتملة", count: 22 },
      { value: "1٪/3٪/10٪", label: "سياسة المخاطر", count: null },
    ],
    layersTitle: "طبقات النظام الأربع",
    layers: [
      { title: "الحوكمة", desc: "وحدها تقرّر", detail: "موافقات ورفض وحجر — لا سطح يتجاوزها", featured: true },
      { title: "البحث", desc: "يقترح", detail: "أطروحات قابلة للاختبار بمصادر مسجّلة", featured: false },
      { title: "التنفيذ", desc: "منضبط بمحرك لكل حساب", detail: "تنفيذ حيّ خلف بوابة محكومة", featured: false },
      { title: "الاستحقاقات", desc: "وصول محكوم", detail: "خطط مجانية وPro ومؤسسية بصلاحيات واضحة", featured: false },
    ],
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
      "20 عائلة إعدادات تعمل كل شمعة. كل مشاهدة تُقيّم، وتُمَر عبر تأكيدات الإشارات، وتُجمّع حسب النظام والجلسة، ولا تُرقّى إلا إذا اجتازت الأرقام. أعضاء المنصة يرون خط الإنتاج كاملاً.",
    pricingTitle: "الخطط والحقوق — قيد الإطلاق",
    tiers: [
      { name: "المجانية", price: "مجانية", desc: "تُتاح عند الإطلاق — غير متاحة للشراء بعد. لا دفع ولا تفعيل ولا وعد بعائد.", features: ["عرض للقراءة فقط"], cta: "أنشئ حساباً للمتابعة", featured: false },
      { name: "الابتدائية", price: "يُعلن السعر عند الإطلاق", desc: "تُتاح عند الإطلاق — غير متاحة للشراء بعد. لا دفع ولا تفعيل ولا وعد بعائد.", features: ["تداول محكوم بالمخاطر"], cta: "أنشئ حساباً للمتابعة", featured: false },
      { name: "الاحترافية", price: "يُعلن السعر عند الإطلاق", desc: "تُتاح عند الإطلاق — غير متاحة للشراء بعد. لا دفع ولا تفعيل ولا وعد بعائد.", features: ["تداول محكوم بالمخاطر", "نسخ الاستراتيجيات", "تعدد الحسابات"], cta: "أنشئ حساباً للمتابعة", featured: false },
      { name: "المؤسسية", price: "يُعلن السعر عند الإطلاق", desc: "تُتاح عند الإطلاق — غير متاحة للشراء بعد. لا دفع ولا تفعيل ولا وعد بعائد.", features: ["عرض للقراءة فقط", "تداول محكوم بالمخاطر", "نسخ الاستراتيجيات", "تعدد الحسابات", "إدارة سياسة المخاطر", "الوصول البرمجي", "إدارة حسابات المسابقات"], cta: "أنشئ حساباً للمتابعة", featured: true },
    ],
    faq: [
      { q: "هل هذا وسيط أو خدمة إشارات؟", a: "لا شيء منهما. إنه نظام تشغيل: البحث والتحقق والتنفيذ الورقي والتعلم في سير عمل واحد محكوم. وتبقي على منصة تنفيذك الخاصة." },
      { q: "كيف تُتحقق الاستراتيجيات؟", a: "إعادة تشغيل محدّدة على تاريخ M1 حقيقي، تقسيم داخل/خارج العينة، تجميع حسب النظام والجلسة، مرور عبر تأكيدات الإشارات ومراجعة المخاطر. فقط الناجي يُرقّى." },
      { q: "ماذا يعني الورق أولاً بالضبط؟", a: "الاستراتيجيات المعتمدة تمر عبر قائمة ترقية إلى منفذ ورقي يحترم نفس سياسة المخاطر كالتداول المباشر — لكن دون رأس مال حقيقي." },
      { q: "هل يمكنني الترقية لاحقاً؟", a: "الخطط قيد الإطلاق وغير متاحة للبيع بعد؛ ستُعلن الأسعار ومسارات الترقية بعد بوابات الإطلاق فقط." },
      { q: "كيف أحصل على الوصول؟", a: "أنشئ حسابك من شاشة تسجيل الدخول (الاسم والبريد وكلمة المرور ثم رمز تأكيد بالبريد). يبدأ حسابك مجانياً وغير مُفعَّل، والإعداد المؤسسي يُراجع يدوياً بعد تسجيل الدخول." },
    ],
    finalTitle: "توقف عن التداول على الأحاسيس.",
    finalBody: "ابدأ بالعمل على العملية.",
    footerRights: "© 2026 TraderAIG. ورق أولاً. تدقيق لكل شيء.",
    pricingFeatured: "قيد الإطلاق",
  },
} as const;

function CandleSeparator() {
  const candles = [
    { cx: 22, bodyY: 30, bodyH: 10, wickTop: 24, wickBottom: 44 },
    { cx: 57, bodyY: 26, bodyH: 12, wickTop: 20, wickBottom: 42 },
    { cx: 92, bodyY: 22, bodyH: 14, wickTop: 16, wickBottom: 40 },
    { cx: 127, bodyY: 18, bodyH: 16, wickTop: 12, wickBottom: 38 },
    { cx: 162, bodyY: 14, bodyH: 18, wickTop: 8, wickBottom: 36 },
    { cx: 197, bodyY: 10, bodyH: 20, wickTop: 4, wickBottom: 34 },
  ];
  return (
    <div className="candle-separator" aria-hidden="true">
      <span className="candle-line" />
      <svg className="candle-sep-svg" viewBox="0 0 220 48" width="220" height="48" fill="none">
        {candles.map((c) => (
          <g key={c.cx}>
            <line x1={c.cx} y1={c.wickTop} x2={c.cx} y2={c.wickBottom} stroke="#c9a227" strokeWidth="2" strokeLinecap="round" />
            <rect x={c.cx - 5} y={c.bodyY} width="10" height={c.bodyH} rx="2" fill="#c9a227" />
          </g>
        ))}
      </svg>
      <span className="candle-line" />
    </div>
  );
}

/* Six ascending golden candlesticks — the six Execution Truth Chain links —
   over one algorithmic wave. Code-built hero figure, no image. */
const HERO_CANDLES = [
  { cx: 44, bodyY: 224, bodyH: 36, wickTop: 206, wickBottom: 272 },
  { cx: 132, bodyY: 192, bodyH: 52, wickTop: 174, wickBottom: 256 },
  { cx: 220, bodyY: 160, bodyH: 68, wickTop: 142, wickBottom: 240 },
  { cx: 308, bodyY: 128, bodyH: 84, wickTop: 110, wickBottom: 224 },
  { cx: 396, bodyY: 96, bodyH: 100, wickTop: 78, wickBottom: 208 },
  { cx: 484, bodyY: 64, bodyH: 116, wickTop: 46, wickBottom: 192 },
];
const HERO_WAVE =
  "M 0 292 C 47 274, 93 310, 140 292 C 187 274, 233 310, 280 292 C 327 274, 373 310, 420 292 C 467 274, 513 310, 560 292";

function HeroFigure({ reducedMotion }: { reducedMotion: boolean }) {
  return (
    <div className={`hero-figure${reducedMotion ? "" : " hero-anim"}`} aria-hidden="true">
      <svg className="hero-figure-svg" viewBox="0 0 560 340" fill="none" role="presentation">
        <g className="hero-wave">
          <path d={HERO_WAVE} stroke="#c9a227" strokeWidth="7" strokeLinecap="round" opacity="0.16" />
          <path d={HERO_WAVE} stroke="#c9a227" strokeWidth="2" strokeLinecap="round" opacity="0.55" />
        </g>
        {HERO_CANDLES.map((c, i) => (
          <g key={c.cx} className="hero-candle" style={{ animationDelay: `${i * 120}ms` }}>
            <g className="hero-candle-glow" style={{ animationDelay: `${i * 0.5}s` }}>
              <line x1={c.cx} y1={c.wickTop} x2={c.cx} y2={c.wickBottom} stroke="#c9a227" strokeWidth="2.5" strokeLinecap="round" />
              <rect x={c.cx - 14} y={c.bodyY} width="28" height={c.bodyH} rx="3" fill="#c9a227" />
            </g>
          </g>
        ))}
      </svg>
    </div>
  );
}

/* Subtle floating gold sparkles over the hero band (positions in % of the band). */
const HERO_PARTICLES = [
  { left: 10, top: 68, size: 5, delay: 0, duration: 9 },
  { left: 22, top: 78, size: 4, delay: 1.6, duration: 10.5 },
  { left: 34, top: 62, size: 6, delay: 3.1, duration: 8 },
  { left: 47, top: 74, size: 4, delay: 0.9, duration: 11 },
  { left: 60, top: 66, size: 5, delay: 2.4, duration: 9.5 },
  { left: 72, top: 80, size: 4, delay: 4.2, duration: 10 },
  { left: 84, top: 70, size: 5, delay: 1.2, duration: 8.5 },
];

function CountUp({ target, active, reducedMotion }: { target: number; active: boolean; reducedMotion: boolean }) {
  const [value, setValue] = useState(reducedMotion ? target : 0);

  useEffect(() => {
    if (!active || reducedMotion) return;
    let raf = 0;
    const start = performance.now();
    const duration = 1200;
    const tick = (now: number) => {
      const progress = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      setValue(Math.round(eased * target));
      if (progress < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [active, reducedMotion, target]);

  return <>{value}</>;
}

function StatItem({
  stat,
  active,
  reducedMotion,
}: {
  stat: { value: string; label: string; count: number | null };
  active: boolean;
  reducedMotion: boolean;
}) {
  return (
    <div className="stat-item">
      <div className="stat-value">
        {stat.count !== null ? (
          <CountUp target={stat.count} active={active} reducedMotion={reducedMotion} />
        ) : (
          <motion.span
            initial={reducedMotion ? false : { opacity: 0 }}
            animate={{ opacity: active || reducedMotion ? 1 : 0 }}
            transition={{ duration: 0.6 }}
          >
            {stat.value}
          </motion.span>
        )}
      </div>
      <div className="stat-caption">{stat.label}</div>
    </div>
  );
}

export default function LandingPage({ lang, onOpenApp, onRequestAccess, onLangToggle }: Props) {
  const t = C[lang];
  const rtl = isRtl(lang);
  const reducedMotion = useReducedMotion() ?? false;
  const [openFaq, setOpenFaq] = useState<number | null>(0);
  const [activeStep, setActiveStep] = useState(0);
  const sceneRef = useRef<HTMLDivElement>(null);
  const sceneInView = useInView(sceneRef, { amount: 0.1 });
  const statsRef = useRef<HTMLElement | null>(null);
  const statsInView = useInView(statsRef, { once: true, margin: "-40px" });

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
            <img src="/brand/traderaig-logo-512.png" alt="TraderAIG" className="brand-mark" />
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
          <div className="hero-image-band" role="img" aria-label="TraderAIG">
            <HeroFigure reducedMotion={reducedMotion} />
            <div className="hero-sun-glow" aria-hidden="true" />
            {!reducedMotion && (
              <div className="hero-particles" aria-hidden="true">
                {HERO_PARTICLES.map((p, i) => (
                  <span
                    key={i}
                    className="hero-particle"
                    style={{
                      left: `${p.left}%`,
                      top: `${p.top}%`,
                      width: p.size,
                      height: p.size,
                      animationDelay: `${p.delay}s`,
                      animationDuration: `${p.duration}s`,
                    }}
                  />
                ))}
              </div>
            )}
          </div>
          <motion.div
            className="hero-copy"
            initial={reducedMotion ? false : { opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: reducedMotion ? 0 : 0.6, ease: "easeOut" }}
          >
            <span className="eyebrow">{t.badge}</span>
            <h1>
              {t.heroTitlePrefix}
              <span className="hero-gold">{t.heroTitleGold}</span>
              {t.heroTitleSuffix}
            </h1>
            <p>{t.heroSub}</p>
            <div className="cta-row">
              <Btn variant="primary" onClick={onOpenApp}>{t.heroCta}</Btn>
              <button type="button" className="hero-secondary-link" onClick={onOpenApp}>
                {t.heroSecondary} {rtl ? "\u2190" : "\u2192"}
              </button>
            </div>
          </motion.div>

          <motion.div
            className="hero-visual glass-panel"
            initial={reducedMotion ? false : { opacity: 0, scale: 0.96 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: reducedMotion ? 0 : 0.7, ease: "easeOut" }}
          >
            <div className="visual-pill-row">
              <span style={{ fontFamily: rtl ? ff(lang) : "var(--font-mono)", letterSpacing: rtl ? 0 : undefined }}>
                {t.visualTitle}
              </span>
              <span className="visual-illustration-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>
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
                <SelfHostedEnvironment />
                <CandlestickScene reducedMotion={reducedMotion} />
              </Canvas>
            </div>
            <div className="visual-pillars" aria-label={t.visualTitle}>
              <div>
                <span className="pillar-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>{t.evidencePillar}</span>
                <strong style={{ fontFamily: ff(lang) }}>{t.evidenceValue}</strong>
              </div>
              <div>
                <span className="pillar-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>{t.researchPillar}</span>
                <strong style={{ fontFamily: ff(lang) }}>{t.researchValue}</strong>
              </div>
              <div>
                <span className="pillar-label" style={{ fontFamily: ff(lang), letterSpacing: rtl ? 0 : undefined }}>{t.governancePillar}</span>
                <strong style={{ fontFamily: ff(lang) }}>{t.governanceValue}</strong>
              </div>
            </div>
          </motion.div>
        </section>

        <section className="stats-strip" aria-label="TraderAIG" ref={statsRef}>
          {t.stats.map((s) => (
            <StatItem key={s.label} stat={s} active={statsInView} reducedMotion={reducedMotion} />
          ))}
        </section>

        <section className="layers-section">
          <h2>{t.layersTitle}</h2>
          <div className="layers-bento">
            {t.layers.map((layer, index) => (
              <Card
                key={layer.title}
                className={`glass-panel layer-card ${layer.featured ? "layer-featured" : ""} ${index === t.layers.length - 1 ? "layer-wide" : ""}`}
              >
                <h3>{layer.title}</h3>
                <p>{layer.desc}</p>
                <p className="layer-detail">{layer.detail}</p>
              </Card>
            ))}
          </div>
        </section>

        <CandleSeparator />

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
                <Btn variant={tier.featured ? "primary" : "ghost"} style={{ width: "100%" }} onClick={onRequestAccess}>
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
