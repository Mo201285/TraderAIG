import type { Language } from "../../types";
import { Card, PageHeader, SectionLabel, StateChip, ff, fd, isRtl } from "../ui/shared";
import { EmptyState, ErrorState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";

// Recommendations unification (2026-12-17): the recommended-research
// queue lives ONLY here, inside the التوصيات section beside the live
// recommendations and their register. It used to be a duplicate tab in
// the Learning Center; learning now reads outcomes only (scorecards,
// records, drift) and never carries a second recommendations surface.
// Read-only: every item is a proposal for the RESEARCH → VALIDATION →
// GOVERNANCE rail; nothing here places trades or changes anything.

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

const UI: Record<string, Record<string, string>> = {
  en: {
    title: "Recommended Research",
    subtitle:
      "One recommendations section: live recommendations, their register, and this research queue. Learning reads outcomes only.",
    recommTitle: "Recommended research",
    loadingRecom: "Reading recommendations…",
    emptyRecommTitle: "No recommendations pending",
    emptyRecommHint:
      "Recommendations come from the opportunity board and governance rejections — nothing is invented here.",
    errorRecomTitle: "Recommendations unavailable",
    errorRecomHint: "The list reads /recommendations and it could not be reached.",
    proposeOnly: "PROPOSE ONLY",
    railNote:
      "Every recommendation enters the RESEARCH → VALIDATION → GOVERNANCE rail before anything changes. No action here places trades.",
  },
  ar: {
    title: "البحث الموصى به",
    subtitle:
      "قسم توصيات واحد: التوصيات الحية وسجلها وقائمة البحث هذه. التعلم يقرأ النتائج فقط.",
    recommTitle: "البحث الموصى به",
    loadingRecom: "جارٍ قراءة التوصيات…",
    emptyRecommTitle: "لا توصيات معلّقة",
    emptyRecommHint:
      "التوصيات تأتي من لوحة الفرص ومن رفضات الحوكمة — لا شيء مُختلَق هنا.",
    errorRecomTitle: "التوصيات غير متاحة",
    errorRecomHint: "القائمة تقرأ /recommendations ويتعذر الوصول إليها.",
    proposeOnly: "اقتراح فقط",
    railNote:
      "كل توصية تدخل مسار RESEARCH → VALIDATION → GOVERNANCE قبل أي تغيير. لا إجراء هنا يضع صفقات.",
  },
};

export default function RecommendedResearchPage({ lang }: { lang: Language }) {
  const rtl = isRtl(lang);
  const t = UI[rtl ? "ar" : "en"];
  const { data: recoms, source: recomSource } = useData(
    () => api.getRecommendations(),
    0,
  );
  const recomLive = recomSource === "live";
  const recommendations = recomLive ? (recoms ?? []) : [];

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
  );
}
