import type { Language } from "../../types";
import {
  Btn,
  Card,
  PageHeader,
  SectionLabel,
  StateChip,
  StatusBadge,
  ff,
} from "../ui/shared";
import { EmptyState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";

// Honest services / launch-pending surface (approved prototype,
// 2026-12-18): the four declared plans and the service catalog are
// shown as قيد الإطلاق -- not commercially launched, prices
// unannounced, no payment and no activation from here, and no return
// promise anywhere. Plan entitlements below mirror the server-side
// PLAN_ENTITLEMENTS map exactly; the acting identity's current plan,
// effective entitlements and recorded product ledger are read live
// from their named sources. Incomplete commercial surfaces (offers,
// referrals, economy, developer, reverse engineering) stay hidden
// behind operator mode. Read-only: nothing here buys, activates,
// renews, grants an entitlement, or authorises trading.

const PLAN_CATALOG = [
  {
    id: "free",
    nameEn: "FREE",
    nameAr: "المجانية",
    entitlements: ["read_only"],
  },
  {
    id: "starter",
    nameEn: "STARTER",
    nameAr: "الابتدائية",
    entitlements: ["can_trade"],
  },
  {
    id: "pro",
    nameEn: "PRO",
    nameAr: "الاحترافية",
    entitlements: ["can_trade", "can_copy", "multi_account"],
  },
  {
    id: "institutional",
    nameEn: "INSTITUTIONAL",
    nameAr: "المؤسسية",
    entitlements: [
      "read_only",
      "can_trade",
      "can_copy",
      "multi_account",
      "can_manage_risk",
      "api_access",
      "challenge_management",
    ],
  },
] as const;

const ENTITLEMENT_LABELS: Record<string, { ar: string; en: string }> = {
  read_only: { ar: "عرض للقراءة فقط", en: "Read-only view" },
  can_trade: { ar: "تداول محكوم بالمخاطر", en: "Governed trading" },
  can_copy: { ar: "نسخ الاستراتيجيات", en: "Strategy copying" },
  multi_account: { ar: "تعدد الحسابات", en: "Multi-account" },
  can_manage_risk: { ar: "إدارة سياسة المخاطر", en: "Risk policy management" },
  api_access: { ar: "الوصول البرمجي", en: "API access" },
  challenge_management: { ar: "إدارة حسابات المسابقات", en: "Challenge management" },
};

const UI = {
  ar: {
    title: "الخدمات — قيد الإطلاق",
    subtitle:
      "الخطط والخدمات معلنة هنا بصدق: لا إطلاق تجاري بعد، الأسعار غير معلنة، ولا دفع ولا تفعيل من هذه الصفحة، ولا وعد بعائد أبداً.",
    launchPending: "قيد الإطلاق",
    priceUnannounced: "السعر غير معلن",
    notForSale: "غير متاحة للشراء بعد",
    currentPlan: "خطتك الحالية",
    planUnavailable: "الخطة الحالية غير متاحة (/users/current/plan)",
    entitlementsUnavailable: "الحقوق الفعلية غير متاحة (/entitlements/status)",
    productsUnavailable: "كتالوج الخدمات غير متاح (/payments/products)",
    loading: "جارٍ قراءة المصادر…",
    source: "المصدر",
    plansTitle: "الخطط الأربع",
    plansNote:
      "الحقوق لكل خطة كما هي معرفة في الخادم (PLAN_ENTITLEMENTS). الخطة وحدها لا تمنح إذن تنفيذ: الموافقة الحية والتصريح وبوابات المخاطر قرارات منفصلة.",
    worksTitle: "ما يعمل الآن داخلياً للقياس",
    works: [
      ["الهوية وربط الحسابات", "مراقبة فقط؛ الربط لا يمنح تنفيذاً"],
      ["التوصيات وسجلها", "مراقبة وتسوية مقاسة؛ اليدوي استشاري فقط"],
      ["خط مراحل الاستراتيجيات", "اقتراح فقط؛ لا إنتاج بعد"],
      ["المخاطر والحوكمة الموحدة", "مراقبة فقط؛ الحوكمة على الجهاز"],
      ["التعلم لكل تنفيذ", "على الجهاز؛ يقترح ولا يقرر"],
    ],
    gatesTitle: "بوابات الإطلاق التجاري",
    gates: [
      "حافة مثبتة: ثلاث استراتيجيات إنتاج على الأقل بقياس حي، أو قرار مسجل بالمراقبة والتوصيات فقط",
      "قياس 20 ديسمبر وقراءة اتساع الحافة قبل أي دعوة",
      "تجربة عشرة مستخدمين مقاسة ببواباتها قبل التوسع",
      "سياسات قانونية مراجعة قبل أي دفع",
      "تجهيز دفع حقيقي وقرار تسعير معلن",
      "قاعدة بيانات سحابية إنتاجية قبل المستخدم التجريبي الثاني",
      "دعم مقاس بزمن استجابة معلن",
    ],
    catalogTitle: "كتالوج الخدمات",
    catalogEmpty: "لا خدمات في الكتالوج الحالي",
    catalogEmptyHint: "المصدر /payments/products لم يُرجع منتجات.",
    effectiveTitle: "حقوقك الفعلية الآن",
    effectiveEmpty: "لا حقوق خدمة فعلية مسجلة لهذه الهوية",
    recordedTitle: "سجلات استحقاق مسجلة",
    recordedEmpty: "لا سجلات استحقاق منتجات في سجل الفوترة",
    grantsNoTrade: "لا يمنح إذن تداول",
    hiddenTitle: "خدمات غير مكتملة",
    hiddenNote:
      "العروض والإحالات والاقتصاد وبوابة المطور والهندسة العكسية غير مكتملة تجارياً، فهي مخفية عن المستخدم العادي وتظهر في وضع المشغّل فقط — لا تُعرض كأنها تعمل.",
    boundaryTitle: "حد الخدمة",
    boundary:
      "لا وعد بعائد، ولا رصيد يشتري تجاوزاً للمخاطر أو الحوكمة أو الموافقة أو التصريح. التعلم يقترح والحوكمة وحدها تقرر، والسحابة تعرض وتدير فقط ولا تحكم أبداً.",
    openSubscriber: "افتح لوحة المشترك",
    openServices: "افتح مركز الخدمات",
  },
  en: {
    title: "Services — Launch Pending",
    subtitle:
      "Plans and services stated honestly: no commercial launch yet, prices unannounced, no payment and no activation from this page, and no return promise ever.",
    launchPending: "Launch pending",
    priceUnannounced: "Price unannounced",
    notForSale: "Not available for purchase yet",
    currentPlan: "Your current plan",
    planUnavailable: "current plan unavailable (/users/current/plan)",
    entitlementsUnavailable: "effective entitlements unavailable (/entitlements/status)",
    productsUnavailable: "service catalog unavailable (/payments/products)",
    loading: "Reading sources…",
    source: "Source",
    plansTitle: "The four plans",
    plansNote:
      "Entitlements per plan exactly as defined server-side (PLAN_ENTITLEMENTS). A plan alone grants no execution: live consent, clearance and risk gates are separate decisions.",
    worksTitle: "What works now, internally, for measurement",
    works: [
      ["Identity & account linking", "Monitoring only; linking grants no execution"],
      ["Recommendations & register", "Monitoring with measured settlement; manual venues advisory only"],
      ["Strategies stage pipeline", "Propose only; no production strategy yet"],
      ["Unified risk & governance", "Monitoring only; governance on the device"],
      ["Per-execution learning", "On device; proposes, never decides"],
    ],
    gatesTitle: "Commercial launch gates",
    gates: [
      "Proven edge: at least three production strategies with live measurement, or a recorded monitoring/recommendations-only decision",
      "20 December measurement and edge-breadth reading before any invitation",
      "Measured ten-user pilot behind its gates before expansion",
      "Legally reviewed policies before any payment",
      "Real payment provisioning and an announced pricing decision",
      "Production cloud database before the second pilot user",
      "Measured support with a declared response time",
    ],
    catalogTitle: "Service catalog",
    catalogEmpty: "No services in the current catalog",
    catalogEmptyHint: "The /payments/products source returned no products.",
    effectiveTitle: "Your effective entitlements now",
    effectiveEmpty: "No effective service entitlements recorded for this identity",
    recordedTitle: "Recorded entitlement records",
    recordedEmpty: "No product-entitlement records in the billing ledger",
    grantsNoTrade: "Grants no trade permission",
    hiddenTitle: "Incomplete services",
    hiddenNote:
      "Offers, referrals, economy, developer hub and reverse engineering are commercially incomplete, so they are hidden from regular users and shown in operator mode only — never presented as working.",
    boundaryTitle: "Service boundary",
    boundary:
      "No return promise, and no credit buys a bypass of risk, governance, consent or clearance. Learning proposes, governance alone decides, and the cloud displays and manages only — it never governs.",
    openSubscriber: "Open subscriber dashboard",
    openServices: "Open services center",
  },
} as const;

function Unavailable({ label, lang }: { label: string; lang: Language }) {
  const t = UI[lang];
  return (
    <div role="status" style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
      <StateChip label={lang === "ar" ? "غير متاح" : "Unavailable"} color="#f59e0b" />
      <span style={{ fontSize: "0.78rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
        {label}
      </span>
      <span style={{ display: "none" }}>{t.source}</span>
    </div>
  );
}

export default function ServicesLaunchPage({
  lang,
  onNavigate,
}: {
  lang: Language;
  onNavigate?: (page: string) => void;
}) {
  const en = lang === "en";
  const t = UI[lang];
  const plan = useData(() => api.getSubscriberPlan());
  const entitlements = useData(() => api.getEntitlementsStatus());
  const products = useData(() => api.getProducts());

  const currentPlanId =
    plan.source === "live" && plan.data?.name
      ? plan.data.name.toLowerCase()
      : null;
  const effective = entitlements.data?.product_entitlements ?? [];
  const catalog = products.data?.catalog ?? [];
  const recorded = products.data?.entitlements?.entitlements ?? [];

  return (
    <div>
      <PageHeader
        title={t.title}
        subtitle={t.subtitle}
        lang={lang}
        actions={<StatusBadge status="launch_pending" lang={lang} />}
      />

      <Card style={{ marginBottom: "1rem", borderColor: "#c9a227" }}>
        <SectionLabel lang={lang}>{t.currentPlan}</SectionLabel>
        {plan.source === "loading" ? (
          <LoadingState label={t.loading} lang={lang} />
        ) : plan.source === "live" && plan.data?.name ? (
          <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
            <span style={{ fontWeight: 700, fontFamily: ff(lang) }}>{plan.data.name}</span>
            {plan.data.status && (
              <StateChip label={plan.data.status.toUpperCase()} color="#3b82f6" />
            )}
            <StatusBadge status="launch_pending" lang={lang} />
            <span style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
              {t.source}: /users/current/plan
            </span>
          </div>
        ) : (
          <Unavailable label={t.planUnavailable} lang={lang} />
        )}
      </Card>

      <SectionLabel lang={lang}>{t.plansTitle}</SectionLabel>
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
          gap: "1rem",
          marginBottom: "0.75rem",
        }}
      >
        {PLAN_CATALOG.map((planDef) => (
          <Card
            key={planDef.id}
            style={
              currentPlanId === planDef.id
                ? { borderColor: "#c9a227" }
                : undefined
            }
          >
            <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
              <span style={{ fontWeight: 700, fontFamily: ff(lang) }}>
                {en ? planDef.nameEn : planDef.nameAr}
              </span>
              <StatusBadge status="launch_pending" lang={lang} />
            </div>
            <div style={{ fontSize: "0.78rem", color: "var(--muted-foreground)", margin: "8px 0", fontFamily: ff(lang) }}>
              {t.priceUnannounced} · {t.notForSale}
            </div>
            {planDef.entitlements.map((entitlement) => (
              <div
                key={entitlement}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  gap: 8,
                  padding: "6px 0",
                  borderBottom: "1px solid var(--border)",
                  fontSize: "0.78rem",
                  fontFamily: ff(lang),
                }}
              >
                <span>{ENTITLEMENT_LABELS[entitlement][lang]}</span>
                <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "var(--muted-foreground)" }}>
                  {entitlement}
                </span>
              </div>
            ))}
          </Card>
        ))}
      </div>
      <div style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", marginBottom: "1rem", fontFamily: ff(lang) }}>
        {t.plansNote}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: "1rem", alignItems: "start" }}>
        <Card>
          <SectionLabel lang={lang}>{t.worksTitle}</SectionLabel>
          {t.works.map(([name, note]) => (
            <div key={name} style={{ padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
              <div style={{ fontSize: "0.82rem", fontWeight: 600, fontFamily: ff(lang) }}>{name}</div>
              <div style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{note}</div>
            </div>
          ))}
        </Card>

        <Card>
          <SectionLabel lang={lang}>{t.gatesTitle}</SectionLabel>
          {t.gates.map((gate) => (
            <div key={gate} style={{ display: "flex", gap: 8, padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
              <StateChip label={t.launchPending} color="#c9a227" />
              <span style={{ fontSize: "0.78rem", fontFamily: ff(lang) }}>{gate}</span>
            </div>
          ))}
        </Card>

        <Card>
          <SectionLabel lang={lang}>{t.catalogTitle}</SectionLabel>
          {products.source === "loading" ? (
            <LoadingState label={t.loading} lang={lang} />
          ) : products.source !== "live" || !products.data ? (
            <Unavailable label={t.productsUnavailable} lang={lang} />
          ) : catalog.length ? (
            catalog.map((product) => (
              <div key={product.product_id} style={{ padding: "8px 0", borderBottom: "1px solid var(--border)" }}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "center" }}>
                  <span style={{ fontSize: "0.82rem", fontWeight: 600, fontFamily: ff(lang) }}>{product.name}</span>
                  <StatusBadge status="launch_pending" lang={lang} />
                </div>
                <div style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                  {t.priceUnannounced} · {t.notForSale}
                  {product.grants_trade_permission ? "" : ` · ${t.grantsNoTrade}`}
                </div>
                <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                  {product.entitlement} · {t.source}: /payments/products
                </div>
              </div>
            ))
          ) : (
            <EmptyState title={t.catalogEmpty} hint={t.catalogEmptyHint} />
          )}

          <SectionLabel lang={lang}>{t.effectiveTitle}</SectionLabel>
          {entitlements.source === "loading" ? (
            <LoadingState label={t.loading} lang={lang} />
          ) : entitlements.source !== "live" || !entitlements.data ? (
            <Unavailable label={t.entitlementsUnavailable} lang={lang} />
          ) : effective.length ? (
            effective.map((entitlement) => (
              <div key={entitlement} style={{ display: "flex", justifyContent: "space-between", gap: 8, padding: "6px 0", borderBottom: "1px solid var(--border)", fontSize: "0.78rem", fontFamily: ff(lang) }}>
                <span>{ENTITLEMENT_LABELS[entitlement]?.[lang] ?? entitlement}</span>
                <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "var(--muted-foreground)" }}>{entitlement}</span>
              </div>
            ))
          ) : (
            <EmptyState title={t.effectiveEmpty} hint={`${t.source}: /entitlements/status`} />
          )}

          <SectionLabel lang={lang}>{t.recordedTitle}</SectionLabel>
          {products.source === "live" && products.data ? (
            recorded.length ? (
              recorded.map((row) => (
                <div key={row.entitlement_id} style={{ display: "flex", justifyContent: "space-between", gap: 8, padding: "6px 0", borderBottom: "1px solid var(--border)", fontSize: "0.78rem", fontFamily: ff(lang) }}>
                  <span>{row.entitlement}</span>
                  <StateChip label={row.state.toUpperCase()} color="#3b82f6" />
                </div>
              ))
            ) : (
              <EmptyState title={t.recordedEmpty} hint={`${t.source}: /payments/products`} />
            )
          ) : null}
        </Card>

        <Card>
          <SectionLabel lang={lang}>{t.hiddenTitle}</SectionLabel>
          <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
            <StatusBadge status="in_development" lang={lang} />
            <span style={{ fontSize: "0.78rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
              {t.hiddenNote}
            </span>
          </div>
          <SectionLabel lang={lang}>{t.boundaryTitle}</SectionLabel>
          <div style={{ fontSize: "0.78rem", fontFamily: ff(lang) }}>{t.boundary}</div>
          {onNavigate && (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
              <Btn onClick={() => onNavigate("subscriber")}>{t.openSubscriber}</Btn>
              <Btn onClick={() => onNavigate("services")}>{t.openServices}</Btn>
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
