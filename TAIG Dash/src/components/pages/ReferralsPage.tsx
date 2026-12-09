import { useState } from "react";
import type {
  Language,
  ReferralFunnel,
  ReferralJourney,
  ReferralTrackingAlerts,
} from "../../types";
import {
  Btn,
  Card,
  EmptyState,
  LoadingState,
  PageHeader,
  SectionLabel,
  StateChip,
  UnreachableState,
  ff,
  fd,
} from "../ui/shared";
import { useData, api } from "../../lib/useData";

// Referral tracking (referral-tracking bundle, §6 Phase 3): the operator's
// read-only view of the referral loop. The funnel counts codes and events;
// clicks are a separate column and are never folded into signups. Nothing
// here grants, verifies, or authorises a trade -- every payload says so,
// and the Risk Governor stays the only trade authority.
//
// The daily series is a creation-day cohort: a row created on that day is
// counted by its *current* status, because the store keeps no attribution
// timestamp. The page says so rather than implying a transition-day series.

const FUNNEL_DEFS: { key: keyof Pick<ReferralFunnel, "issued" | "attributed" | "verified" | "rewarded" | "declined" | "pending" | "events_received" | "reward_failed" | "orphaned_events">; en: string; ar: string }[] = [
  { key: "issued", en: "Codes issued", ar: "أكواد صادرة" },
  { key: "attributed", en: "Codes with a referred account linked", ar: "أكواد رُبط بها حساب مُحال" },
  { key: "verified", en: "Attributions confirmed after a qualifying purchase", ar: "إحالات مؤكدة بعد شراء مؤهل" },
  { key: "rewarded", en: "Events whose reward product was granted", ar: "أحداث مُنح منتج مكافأتها" },
  { key: "declined", en: "Codes the sponsor declined or cancelled", ar: "أكواد رفضها الراعي أو ألغاها" },
  { key: "pending", en: "Codes issued, not yet attributed", ar: "أكواد صادرة لم تُربط بعد" },
  { key: "events_received", en: "External registrations reported under a code", ar: "تسجيلات خارجية وردت تحت كود" },
  { key: "reward_failed", en: "Events whose reward grant failed", ar: "أحداث فشل منح مكافأتها" },
  { key: "orphaned_events", en: "Events whose provider, referral, or account is no longer known — listed, never dropped", ar: "أحداث لم يعد مزوّدها أو إحالتها أو حسابها معروفاً — تُدرج ولا تُحذف" },
];

const GAP_LABELS: Record<string, { en: string; ar: string }> = {
  no_event: { en: "No registration event arrived for this code", ar: "لم يصل حدث تسجيل لهذا الكود" },
  event_not_attributed: { en: "An event arrived but was never linked to an account", ar: "وصل حدث ولم يُربط بحساب" },
  attributed_not_verified: { en: "Attributed but not verified", ar: "مُحال لكنه غير موثّق" },
  verified_no_reward: { en: "Verified but the reward was not granted", ar: "موثّق لكن المكافأة لم تُمنح" },
  orphaned: { en: "An event for this code is orphaned", ar: "حدث لهذا الكود يتيم" },
};

function fmtTs(value: number | null, lang: Language): string {
  if (!value) return "—";
  try {
    return new Date(value * 1000).toLocaleString(lang === "ar" ? "ar" : "en");
  } catch {
    return String(value);
  }
}

export default function ReferralsPage({ lang }: { lang: Language }) {
  const en = lang === "en";

  const [version, setVersion] = useState(0);
  const [providerId, setProviderId] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");

  const tracking = useData(
    async () =>
      api.getReferralTracking({
        provider_id: providerId || undefined,
        since: since || undefined,
        until: until || undefined,
      }),
    version,
  );
  const funnel = tracking.data?.tracking ?? null;

  const [journey, setJourney] = useState<ReferralJourney | null>(null);
  const [journeyBusy, setJourneyBusy] = useState<string | null>(null);
  const [journeyError, setJourneyError] = useState<string | null>(null);

  const [alerts, setAlerts] = useState<ReferralTrackingAlerts | null>(null);
  const [alertsBusy, setAlertsBusy] = useState(false);
  const [alertsError, setAlertsError] = useState<string | null>(null);

  const loadJourney = async (provider: string, code: string) => {
    setJourney(null);
    setJourneyError(null);
    setJourneyBusy(code);
    const res = await api.getReferralJourney(provider, code);
    setJourneyBusy(null);
    if (!res.ok || !res.data?.journey) {
      setJourneyError(res.error ?? (en ? "Journey could not be loaded" : "تعذّر تحميل المسار"));
      return;
    }
    setJourney(res.data.journey);
  };

  const checkAlerts = async () => {
    setAlerts(null);
    setAlertsError(null);
    setAlertsBusy(true);
    const res = await api.checkReferralTrackingAlerts();
    setAlertsBusy(false);
    if (!res.ok || !res.data?.alerts) {
      setAlertsError(res.error ?? (en ? "Alert check failed" : "فشل فحص التنبيهات"));
      return;
    }
    setAlerts(res.data.alerts);
    setVersion((v) => v + 1);
  };

  const source = tracking.source;

  return (
    <div>
      <PageHeader
        title={en ? "Referrals" : "الإحالات"}
        subtitle={
          en
            ? "Operator tracking of the referral loop: codes, registrations, rewards — and the events that no longer resolve. Read-only; nothing here grants a product or a trade permission."
            : "تتبع المشغّل لحلقة الإحالات: الأكواد والتسجيلات والمكافآت — والأحداث التي لم تعد تُحلّ. للقراءة فقط؛ لا شيء هنا يمنح منتجاً أو إذن تداول."
        }
        lang={lang}
        actions={
          <StateChip
            label={source === "live" ? "● LIVE" : source === "loading" ? (en ? "● LOADING" : "● تحميل") : en ? "● DOWN" : "● متوقف"}
            color={source === "live" ? "#22c55e" : "#f59e0b"}
          />
        }
      />

      <Card style={{ marginBottom: "1.25rem" }}>
        <SectionLabel lang={lang}>{en ? "FILTERS" : "عوامل التصفية"}</SectionLabel>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
          <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>provider_id</span>
            <input
              value={providerId}
              onChange={(e) => setProviderId(e.target.value)}
              placeholder="fortraders"
              style={{ padding: "6px 8px", borderRadius: 6, border: "1px solid var(--border)", background: "var(--background)", color: "var(--foreground)", fontFamily: "var(--font-mono)", fontSize: "0.78rem" }}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{en ? "since" : "من"}</span>
            <input
              type="date"
              value={since}
              onChange={(e) => setSince(e.target.value)}
              style={{ padding: "6px 8px", borderRadius: 6, border: "1px solid var(--border)", background: "var(--background)", color: "var(--foreground)", fontFamily: "var(--font-mono)", fontSize: "0.78rem" }}
            />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
            <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{en ? "until" : "إلى"}</span>
            <input
              type="date"
              value={until}
              onChange={(e) => setUntil(e.target.value)}
              style={{ padding: "6px 8px", borderRadius: 6, border: "1px solid var(--border)", background: "var(--background)", color: "var(--foreground)", fontFamily: "var(--font-mono)", fontSize: "0.78rem" }}
            />
          </label>
          <Btn variant="primary" onClick={() => setVersion((v) => v + 1)}>
            {en ? "Apply" : "تطبيق"}
          </Btn>
          <Btn onClick={checkAlerts} disabled={alertsBusy}>
            {alertsBusy ? (en ? "Checking…" : "جارٍ الفحص…") : en ? "Check alerts" : "فحص التنبيهات"}
          </Btn>
        </div>
        <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 8 }}>
          {en
            ? "Scope: Wednesday round 261202, December, and The5ers. Dates are inclusive creation days (YYYY-MM-DD)."
            : "النطاق: جولة الأربعاء 261202 وديسمبر وThe5ers. التواريخ أيام إنشاء شاملة (YYYY-MM-DD)."}
        </div>
        {alertsError && (
          <div style={{ marginTop: 8, fontSize: "0.72rem", color: "#f87171", fontFamily: ff(lang) }}>{alertsError}</div>
        )}
        {alerts && (
          <div style={{ marginTop: 8, fontSize: "0.74rem", fontFamily: ff(lang) }}>
            {en
              ? `Orphaned events today: ${alerts.orphans_today} (alert at ${alerts.orphan_threshold}) · Webhook failures in 24h: ${alerts.webhook_failures_24h} (alert at ${alerts.webhook_failure_threshold})${alerts.alerted.length > 0 ? ` · Alerted: ${alerts.alerted.join(", ")}` : " · Nothing breached."}`
              : `الأحداث اليتيمة اليوم: ${alerts.orphans_today} (التنبيه عند ${alerts.orphan_threshold}) · فشل الويبهوك خلال 24 ساعة: ${alerts.webhook_failures_24h} (التنبيه عند ${alerts.webhook_failure_threshold})${alerts.alerted.length > 0 ? ` · تم التنبيه: ${alerts.alerted.join("، ")}` : " · لا تجاوز."}`}
          </div>
        )}
      </Card>

      {source === "loading" && (
        <LoadingState lang={lang} label={en ? "Loading referral tracking…" : "جارٍ تحميل تتبع الإحالات…"} />
      )}

      {source !== "loading" && source !== "live" && (
        <UnreachableState
          lang={lang}
          hint={
            en
              ? `Referral tracking is computed live and is operator-only. The API could not be reached, so nothing is shown — no funnel is fabricated.${tracking.error ? ` (${tracking.error})` : ""}`
              : `يُحسب تتبع الإحالات مباشرةً وهو للمشغّل فقط. تعذّر الوصول إلى الواجهة، لذا لا يُعرض شيء — لا يُختلق قمع.${tracking.error ? ` (${tracking.error})` : ""}`
          }
        />
      )}

      {source === "live" && funnel && (
        <>
          <Card style={{ marginBottom: "1.25rem" }}>
            <SectionLabel lang={lang}>{en ? "FUNNEL" : "القمع"}</SectionLabel>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(180px, 1fr))", gap: 12 }}>
              {FUNNEL_DEFS.map((def) => (
                <div key={def.key} style={{ border: "1px solid var(--border)", borderRadius: 8, padding: "10px 12px" }}>
                  <div style={{ fontFamily: fd(lang), fontWeight: 700, fontSize: "1.35rem" }}>
                    {funnel[def.key]}
                  </div>
                  <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 2 }}>
                    {en ? def.en : def.ar}
                  </div>
                </div>
              ))}
            </div>
            <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 10 }}>
              {en
                ? "A code counts as attributed once it is attributed or verified. Rewarded counts events whose reward was granted, not codes."
                : "يُحسب الكود مُحالاً بمجرد إحالته أو توثيقه. والمكافأ يُحسب من الأحداث التي مُنحت مكافأتها، لا من الأكواد."}
            </div>
          </Card>

          <Card style={{ marginBottom: "1.25rem", borderColor: "rgba(56,189,248,0.4)" }}>
            <SectionLabel lang={lang}>{en ? "CLICKS — NOT SIGNUPS" : "النقرات — ليست تسجيلات"}</SectionLabel>
            {funnel.clicks ? (
              <div style={{ fontSize: "0.78rem", fontFamily: ff(lang) }}>
                <div>
                  {en ? "Redirect requests: " : "طلبات إعادة التوجيه: "}
                  <strong>{funnel.clicks.redirect_requests}</strong>
                </div>
                <div style={{ color: "var(--muted-foreground)", marginTop: 4, fontSize: "0.72rem" }}>
                  {en
                    ? `Last redirect: ${fmtTs(funnel.clicks.last_redirect_at, lang)} · Provider: ${funnel.clicks.provider_id} · Clicks are a provider-level aggregate only; they are not this page's signups and never become one.`
                    : `آخر إعادة توجيه: ${fmtTs(funnel.clicks.last_redirect_at, lang)} · المزوّد: ${funnel.clicks.provider_id} · النقرات إجمالي على مستوى المزوّد فقط؛ ليست تسجيلات هذه الصفحة ولا تصبح كذلك أبداً.`}
                </div>
              </div>
            ) : (
              <div style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                {en
                  ? "Click tracking is unavailable for this view (owner-scoped, a non-ForTraders provider, or the aggregate could not be read). A missing number is shown as missing, never as zero."
                  : "تتبع النقرات غير متاح لهذا العرض (نطاق مالك، أو مزوّد غير ForTraders، أو تعذّرت قراءة الإجمالي). الرقم الغائب يُعرض غائباً، لا صفراً."}
              </div>
            )}
          </Card>

          <Card style={{ marginBottom: "1.25rem" }}>
            <SectionLabel lang={lang}>{en ? "BY PROVIDER" : "حسب المزوّد"}</SectionLabel>
            {Object.values(funnel.by_provider).length === 0 ? (
              <EmptyState lang={lang} title={en ? "No providers in scope" : "لا مزوّدين في النطاق"} hint={en ? "Issue a code and it appears here." : "أصدر كوداً وسيظهر هنا."} />
            ) : (
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.78rem", fontFamily: ff(lang) }}>
                <thead>
                  <tr style={{ textAlign: "left", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", fontSize: "0.66rem" }}>
                    <th style={{ padding: "4px 6px" }}>provider</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "issued" : "صادر"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "attributed" : "مُحال"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "verified" : "موثّق"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "rewarded" : "مكافأ"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "orphaned" : "يتيم"}</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.values(funnel.by_provider).map((row) => (
                    <tr key={row.provider_id} style={{ borderTop: "1px solid var(--border)" }}>
                      <td style={{ padding: "6px", fontFamily: "var(--font-mono)" }}>{row.provider_id}</td>
                      <td style={{ padding: "6px" }}>{row.issued}</td>
                      <td style={{ padding: "6px" }}>{row.attributed}</td>
                      <td style={{ padding: "6px" }}>{row.verified}</td>
                      <td style={{ padding: "6px" }}>{row.rewarded}</td>
                      <td style={{ padding: "6px" }}>{row.orphaned_events}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card style={{ marginBottom: "1.25rem" }}>
            <SectionLabel lang={lang}>{en ? "BY CODE" : "حسب الكود"}</SectionLabel>
            {funnel.by_code.length === 0 ? (
              <EmptyState lang={lang} title={en ? "No codes in scope" : "لا أكواد في النطاق"} hint={en ? "Issue a code and it appears here." : "أصدر كوداً وسيظهر هنا."} />
            ) : (
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.78rem", fontFamily: ff(lang) }}>
                <thead>
                  <tr style={{ textAlign: "left", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", fontSize: "0.66rem" }}>
                    <th style={{ padding: "4px 6px" }}>{en ? "code" : "الكود"}</th>
                    <th style={{ padding: "4px 6px" }}>provider</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "attributed" : "مُحال"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "verified" : "موثّق"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "rewarded" : "مكافأ"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "orphaned" : "يتيم"}</th>
                    <th style={{ padding: "4px 6px" }} />
                  </tr>
                </thead>
                <tbody>
                  {funnel.by_code.map((row) => (
                    <tr key={`${row.provider_id}:${row.referral_code}`} style={{ borderTop: "1px solid var(--border)" }}>
                      <td style={{ padding: "6px", fontFamily: "var(--font-mono)" }}>{row.referral_code}</td>
                      <td style={{ padding: "6px", fontFamily: "var(--font-mono)" }}>{row.provider_id}</td>
                      <td style={{ padding: "6px" }}>{row.attributed}</td>
                      <td style={{ padding: "6px" }}>{row.verified}</td>
                      <td style={{ padding: "6px" }}>{row.rewarded}</td>
                      <td style={{ padding: "6px" }}>{row.orphaned_events}</td>
                      <td style={{ padding: "6px" }}>
                        <Btn onClick={() => loadJourney(row.provider_id, row.referral_code)} disabled={journeyBusy === row.referral_code}>
                          {journeyBusy === row.referral_code ? (en ? "Loading…" : "جارٍ التحميل…") : en ? "Journey" : "المسار"}
                        </Btn>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          {journeyError && (
            <Card style={{ marginBottom: "1.25rem", borderColor: "rgba(239,68,68,0.4)" }}>
              <div style={{ fontSize: "0.75rem", color: "#f87171", fontFamily: ff(lang) }}>{journeyError}</div>
            </Card>
          )}

          {journey && (
            <Card style={{ marginBottom: "1.25rem", borderColor: "rgba(56,189,248,0.4)" }}>
              <SectionLabel lang={lang}>
                {en ? `JOURNEY — ${journey.referral_code}` : `المسار — ${journey.referral_code}`}
              </SectionLabel>
              <div style={{ fontSize: "0.78rem", fontFamily: ff(lang) }}>
                <div>
                  {en ? "Status: " : "الحالة: "}
                  <strong>{String((journey.referral as Record<string, unknown>).attribution_status ?? "—")}</strong>
                  {" · "}
                  {en ? "Provider: " : "المزوّد: "}
                  <span style={{ fontFamily: "var(--font-mono)" }}>{journey.provider_id}</span>
                </div>
                <div style={{ marginTop: 6 }}>
                  {en ? "Events: " : "الأحداث: "}
                  <strong>{journey.events.length}</strong>
                  {" · "}
                  {en ? "Reward: " : "المكافأة: "}
                  <strong>
                    {journey.reward
                      ? journey.reward.granted
                        ? en ? `granted (${journey.reward.reward_product || "—"})` : `مُمنوحة (${journey.reward.reward_product || "—"})`
                        : en ? `not granted (${journey.reward.reward_status || "—"})` : `غير ممنوحة (${journey.reward.reward_status || "—"})`
                      : en ? "none" : "لا شيء"}
                  </strong>
                </div>
                {journey.gaps.length > 0 && (
                  <div style={{ marginTop: 8 }}>
                    <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginBottom: 4 }}>
                      {en ? "GAPS" : "الفجوات"}
                    </div>
                    {journey.gaps.map((gap) => (
                      <div key={gap} style={{ fontSize: "0.74rem", color: "#f59e0b", padding: "2px 0" }}>
                        • {GAP_LABELS[gap] ? (en ? GAP_LABELS[gap].en : GAP_LABELS[gap].ar) : gap}
                      </div>
                    ))}
                  </div>
                )}
                {journey.events.length > 0 && (
                  <div style={{ marginTop: 8 }}>
                    <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginBottom: 4 }}>
                      {en ? "EVENTS" : "الأحداث"}
                    </div>
                    {journey.events.map((ev) => (
                      <div key={ev.event_id} style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", padding: "3px 0", borderTop: "1px solid var(--border)" }}>
                        {ev.external_registration_id} · {ev.event_status} · {ev.reward_status || "—"}
                        {ev.orphaned ? ` · ${en ? "orphaned" : "يتيم"} (${ev.orphan_kinds.join(", ")})` : ""}
                        {" · "}
                        {ev.created_at}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </Card>
          )}

          <Card style={{ marginBottom: "1.25rem" }}>
            <SectionLabel lang={lang}>{en ? "DAILY SERIES" : "السلسلة اليومية"}</SectionLabel>
            <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginBottom: 8 }}>
              {en
                ? "Creation-day cohort: a row created on that day is counted by its current status. The store keeps no attribution timestamp, so this is not a transition-day series."
                : "مجموعة يوم الإنشاء: الصف الذي أُنشئ في ذلك اليوم يُحسب بحالته الحالية. لا يحفظ المخزن وقت الإحالة، فهذه ليست سلسلة أيام انتقال."}
            </div>
            {funnel.series.length === 0 ? (
              <EmptyState lang={lang} title={en ? "No activity yet" : "لا نشاط بعد"} hint={en ? "The series appears once a code or event is created." : "تظهر السلسلة بمجرد إنشاء كود أو حدث."} />
            ) : (
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.78rem", fontFamily: ff(lang) }}>
                <thead>
                  <tr style={{ textAlign: "left", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", fontSize: "0.66rem" }}>
                    <th style={{ padding: "4px 6px" }}>{en ? "day" : "اليوم"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "issued" : "صادر"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "attributed" : "مُحال"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "verified" : "موثّق"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "rewarded" : "مكافأ"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "events" : "أحداث"}</th>
                    <th style={{ padding: "4px 6px" }}>{en ? "orphaned" : "يتيم"}</th>
                  </tr>
                </thead>
                <tbody>
                  {funnel.series.map((row) => (
                    <tr key={row.day} style={{ borderTop: "1px solid var(--border)" }}>
                      <td style={{ padding: "6px", fontFamily: "var(--font-mono)" }}>{row.day}</td>
                      <td style={{ padding: "6px" }}>{row.issued}</td>
                      <td style={{ padding: "6px" }}>{row.attributed}</td>
                      <td style={{ padding: "6px" }}>{row.verified}</td>
                      <td style={{ padding: "6px" }}>{row.rewarded}</td>
                      <td style={{ padding: "6px" }}>{row.events_received}</td>
                      <td style={{ padding: "6px" }}>{row.orphaned}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>

          <Card style={{ marginBottom: "1.25rem" }}>
            <SectionLabel lang={lang}>{en ? "ORPHANED EVENTS" : "الأحداث اليتيمة"}</SectionLabel>
            {funnel.orphans.length === 0 ? (
              <EmptyState lang={lang} title={en ? "No orphaned events" : "لا أحداث يتيمة"} hint={en ? "An event whose provider, referral, or account is no longer known appears here, never silently dropped." : "الحدث الذي لم يعد مزوّده أو إحالته أو حسابه معروفاً يظهر هنا، ولا يُحذف بصمت أبداً."} />
            ) : (
              funnel.orphans.map((orphan) => (
                <div key={orphan.event_id} style={{ borderTop: "1px solid var(--border)", padding: "8px 0", display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", alignItems: "center" }}>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.7rem" }}>
                      {orphan.external_registration_id} · {orphan.referral_code} · {orphan.provider_id}
                    </div>
                    <div style={{ fontFamily: "var(--font-mono)", fontSize: "0.64rem", color: "#f59e0b", marginTop: 2 }}>
                      {orphan.kinds.join(", ")} · {orphan.created_at}
                    </div>
                  </div>
                  <Btn onClick={() => loadJourney(orphan.provider_id, orphan.referral_code)} disabled={journeyBusy === orphan.referral_code}>
                    {en ? "Journey" : "المسار"}
                  </Btn>
                </div>
              ))
            )}
          </Card>
        </>
      )}
    </div>
  );
}
