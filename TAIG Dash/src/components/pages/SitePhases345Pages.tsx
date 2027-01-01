// Site phases 3-5 (Mohamed approval 2027-01-01): reports publishing
// path, chart honesty, launch readiness. Arabic RTL, navy/gold.
// No prices, no activation button, no trading/clearance/consent.
// Missing data renders «غير متاح», never zero; stale and corrected
// reports stay visibly labelled; chart layers are hypotheses with
// source and age, never truth.
import { useEffect, useState } from "react";
import {
  fetchChartHonesty,
  fetchLaunchStatus,
  fetchSiteReports,
  type ChartHonestyPayload,
  type LaunchStatusPayload,
  type SiteReportsPayload,
} from "../../lib/api";

const shell: React.CSSProperties = {
  background: "#0c2d4d",
  color: "#fff",
  minHeight: "100vh",
  padding: "2rem 1rem",
  fontFamily: "system-ui, sans-serif",
};
const card: React.CSSProperties = {
  border: "1px solid #c9a227",
  borderRadius: 12,
  padding: "1rem",
  margin: "1rem auto",
  maxWidth: 760,
  background: "rgba(255,255,255,0.04)",
};

function usePayload<T>(load: () => Promise<T>): T | null {
  const [data, setData] = useState<T | null>(null);
  useEffect(() => {
    let mounted = true;
    load()
      .then((value) => {
        if (mounted) setData(value);
      })
      .catch(() => {
        if (mounted) setData(null);
      });
    return () => {
      mounted = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return data;
}

const KIND_AR: Record<string, string> = {
  daily: "يومي",
  weekly: "أسبوعي",
  recommendation: "توصية",
  conference: "مؤتمر",
};
const STATUS_AR: Record<string, string> = {
  current: "حالي",
  stale: "قديم — تجاوز حد الحداثة",
  corrected: "مصحّح",
};

export function ReportsPage() {
  const data = usePayload<SiteReportsPayload>(fetchSiteReports);
  return (
    <section dir="rtl" lang="ar" style={shell}>
      <h1>التقارير</h1>
      <p>قيد الإطلاق — مسار نشر واحد، وكل تقرير بمصدره وتاريخه وحالته.</p>
      {data === null ? (
        <p>غير متاح</p>
      ) : data.reports.length === 0 ? (
        <p>لا تقارير منشورة بعد — غير متاح، لا أرقام مخترعة.</p>
      ) : (
        data.reports.map((r) => (
          <article key={r.report_id} style={card}>
            <h2>{r.title_ar}</h2>
            <p>
              النوع: {KIND_AR[r.kind] ?? r.kind} · الحالة:{" "}
              {STATUS_AR[r.status] ?? r.status}
              {r.correction_of ? ` · يصحّح: ${r.correction_of}` : ""}
            </p>
            <p>
              المصدر: {r.source} · آخر تحديث: {r.as_of ?? "غير متاح"}
            </p>
            {r.summary_ar ? <p>{r.summary_ar}</p> : null}
          </article>
        ))
      )}
    </section>
  );
}

export function ChartHonestyPage() {
  const data = usePayload<ChartHonestyPayload>(fetchChartHonesty);
  return (
    <section dir="rtl" lang="ar" style={shell}>
      <h1>صدق الشارت</h1>
      <p>
        الشارت نظيف افتراضياً. كل طبقة فرضية مستنتجة بمصدر وعمر وحداثة،
        وليست حقيقة، ولا طبقة جديدة قبل حاجة مقاسة.
      </p>
      {data === null ? (
        <p>غير متاح</p>
      ) : data.layers.length === 0 ? (
        <p>لا طبقات منشورة بعد — غير متاح.</p>
      ) : (
        data.layers.map((layer) => (
          <article key={layer.layer_id} style={card}>
            <h2>{layer.label_ar}</h2>
            <p>
              المصدر: {layer.source} · آخر تحديث: {layer.as_of ?? "غير متاح"}
              {" · "}العمر:{" "}
              {layer.age_seconds === null
                ? "غير متاح"
                : `${Math.round(layer.age_seconds)} ثانية`}
            </p>
            <p>
              الحداثة: {layer.freshness} · مستنتجة:{" "}
              {layer.inferred ? "نعم — فرضية" : "لا"} · مفعّلة:{" "}
              {layer.enabled ? "نعم" : "لا"}
            </p>
          </article>
        ))
      )}
    </section>
  );
}

export function LaunchStatusPage() {
  const data = usePayload<LaunchStatusPayload>(fetchLaunchStatus);
  return (
    <section dir="rtl" lang="ar" style={shell}>
      <h1>حالة الإطلاق</h1>
      {data === null ? (
        <p>غير متاح</p>
      ) : (
        <article style={card}>
          <h2>{data.status_ar}</h2>
          <p>استراتيجيات الإنتاج: {data.production_strategies}</p>
          <p>الناجون: {data.survivors} · الاحتجاز مفتوح: لا</p>
          <p>خانات التوليد فارغة بصدق، وBF1 ظلي فقط.</p>
          <p>
            لا أسعار، لا زر تفعيل، لا تصريح، ولا موافقة تداول على هذه
            الصفحة، ولا وعد بإنتاج أو تاريخ.
          </p>
          <p>
            المصدر: {data.source} · آخر تحديث: {data.as_of}
          </p>
        </article>
      )}
    </section>
  );
}
