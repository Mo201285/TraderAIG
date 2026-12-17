import type { Language } from "../types";

// The analysis journey shown in the single chart tab of القيادة (approved
// prototype, 2026-12-17): one signal's path, stage by stage, each
// stage named with what decides it. This strip explains the pipeline;
// the per-trade truth lives in the register and the scorecards, and
// no stage here claims a live result.
const STAGES = [
  { ar: "إشارة", en: "Signal", noteAr: "M15/H1 من بيانات المنصة", noteEn: "M15/H1 from venue bars" },
  { ar: "بوابات", en: "Gates", noteAr: "اتجاه وبنية وهندسة وتكلفة", noteEn: "Trend, structure, geometry, cost" },
  { ar: "توصية", en: "Recommendation", noteAr: "من ملف التصريح فقط", noteEn: "From the clearance file only" },
  { ar: "تنفيذ", en: "Execution", noteAr: "داخل حدود المخاطرة 1%/3%/10%", noteEn: "Inside 1%/3%/10% risk limits" },
  { ar: "إدارة", en: "Management", noteAr: "وقف وهدف ومتابعة", noteEn: "Stop, target, follow-through" },
  { ar: "خروج", en: "Exit", noteAr: "بسبب مسمّى", noteEn: "With a named reason" },
  { ar: "تسوية", en: "Settlement", noteAr: "من شموع المنصة كل 5 دقائق", noteEn: "From venue bars every 5 minutes" },
  { ar: "تعلّم", en: "Learning", noteAr: "اقتراح فقط — الحوكمة تقرر", noteEn: "Propose only — governance decides" },
] as const;

export default function AnalysisJourney({ lang }: { lang: Language }) {
  const rtl = lang === "ar";
  const ff = rtl ? "var(--font-arabic)" : "var(--font-body)";
  return (
    <ol
      aria-label={rtl ? "رحلة التحليل" : "Analysis journey"}
      style={{
        display: "flex",
        flexWrap: "wrap",
        gap: 8,
        listStyle: "none",
        margin: "12px 0 0",
        padding: 0,
        fontFamily: ff,
      }}
    >
      {STAGES.map((stage, i) => (
        <li
          key={stage.en}
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            padding: "8px 12px",
            border: "1px solid var(--border)",
            borderRadius: 8,
            background: "var(--card)",
          }}
        >
          <span
            aria-hidden="true"
            style={{
              width: 20,
              height: 20,
              borderRadius: "50%",
              background: "var(--primary)",
              color: "var(--primary-foreground)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              fontSize: "0.68rem",
              fontWeight: 700,
              flexShrink: 0,
            }}
          >
            {i + 1}
          </span>
          <span>
            <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600 }}>
              {rtl ? stage.ar : stage.en}
            </span>
            <span style={{ display: "block", fontSize: "0.68rem", color: "var(--muted-foreground)" }}>
              {rtl ? stage.noteAr : stage.noteEn}
            </span>
          </span>
          {i < STAGES.length - 1 && (
            <span aria-hidden="true" style={{ color: "var(--primary)", fontWeight: 700 }}>
              {rtl ? "←" : "→"}
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}
