import { useState } from "react";
import type { Language } from "../../types";
import {
  Card,
  PageHeader,
  SectionLabel,
  StateChip,
  StatusBadge,
  ff,
  isRtl,
} from "../ui/shared";
import { EmptyState, LoadingState } from "../../design";
import { api, useData } from "../../lib/useData";
import type {
  GovernanceBoardSurface,
  GovernanceProposalView,
} from "../../lib/api";

// Governance approval board (approved prototype, built real
// 2026-12-18): every proposal awaiting governance in one queue --
// source, recorded evidence, mandatory live-stream simulation
// gate state, standing risk frame -- and approve / reject / defer
// recorded with a written reason into the audit register
// (/ops/governance/board + /ops/governance/decisions). A recorded
// approval promotes nothing, opens no clearance, grants no live
// consent and executes nothing; approval is disabled until the
// simulation gate evidence has passed. Learning proposes,
// governance alone decides.

const UI = {
  ar: {
    title: "لوحة موافقة الحوكمة",
    subtitle:
      "كل مقترح بانتظار الحوكمة في قائمة واحدة: مصدره ودليله وبوابة المحاكاة وإطار الخطر، وقرارك بسبب مكتوب في سجل التدقيق.",
    proposeOnly: "قرار مسجل فقط",
    boundary:
      "الاعتماد المسجل لا يرقّي ولا يفتح تصريحاً ولا يمنح موافقة حية ولا ينفذ شيئاً — كلٌّ خطوة حوكمة منفصلة. التعلّم يقترح والحوكمة وحدها تقرّر.",
    loading: "جارٍ قراءة قائمة الحوكمة…",
    unavailableTitle: "لوحة الحوكمة غير متاحة",
    unavailableHint:
      "سجلات المقترحات والقرارات لم تُقرأ من هذا السطح (/ops/governance/board)؛ السحابة لا تحكم ولا تُخترع قائمة.",
    emptyTitle: "لا مقترحات بانتظار الحوكمة",
    emptyHint:
      "القائمة فارغة من سجلاتها الحقيقية: مقترحات محاكاة اتساع الحافة واقتراحات التوليد بالدليل. الفراغ مسمى، لا صفر صامت.",
    queue: "قائمة الموافقة",
    audit: "سجل التدقيق",
    auditEmpty: "لا قرارات مسجلة بعد.",
    all: "الكل",
    awaiting: "بانتظار قرار",
    gateBlocked: "بوابة ناقصة",
    decided: "مقرر",
    evidence: "الدليل المسجل",
    trades: "صفقة",
    oos: "خارج العينة",
    drawdown: "أقصى سحب",
    multipleTesting: "تصحيح تعدد الاختبارات",
    unavailable: "غير متاح",
    gate: "بوابة محاكاة البث الحي",
    gatePassed: "اجتازت البوابة",
    gateFailed: "فشلت البوابة",
    gatePending: "البوابة لم تُجتز بعد",
    risk: "إطار الخطر القائم",
    riskLine: "1% للصفقة · 3% يومي · 10% سحب متعقب",
    decision: "قرار الحوكمة",
    approve: "اعتماد",
    reject: "رفض",
    defer: "تأجيل",
    reasonPlaceholder: "سبب مكتوب إلزامي للقرار…",
    reasonRequired: "السبب المكتوب إلزامي قبل تسجيل أي قرار.",
    approveDisabled:
      "الاعتماد معطّل حتى تجتاز بوابة المحاكاة بدليل مسجل.",
    record: "سجّل القرار",
    recording: "جارٍ التسجيل…",
    recorded: "سُجّل القرار في سجل التدقيق — بلا أثر حي.",
    failed: "رفض التسجيل بالاسم: ",
    latestDecision: "آخر قرار",
    sourceEdge: "اتساع الحافة",
    sourceGeneration: "توليد بالدليل",
  },
  en: {
    title: "Governance Approval Board",
    subtitle:
      "Every proposal awaiting governance in one queue: source, evidence, simulation gate and risk frame, with your decision and written reason in the audit register.",
    proposeOnly: "DECISION REGISTER ONLY",
    boundary:
      "A recorded approval promotes nothing, opens no clearance, grants no live consent and executes nothing -- each remains its own governed step. Learning proposes, governance alone decides.",
    loading: "Reading the governance queue…",
    unavailableTitle: "Governance board unavailable",
    unavailableHint:
      "Proposal and decision registers could not be read on this surface (/ops/governance/board); the cloud never governs and no queue is invented.",
    emptyTitle: "No proposals awaiting governance",
    emptyHint:
      "The queue is empty from its real registers: edge-breadth simulation proposals and evidence-triggered generation proposals. Empty is named, never a silent zero.",
    queue: "Approval queue",
    audit: "Audit register",
    auditEmpty: "No decisions recorded yet.",
    all: "All",
    awaiting: "Awaiting decision",
    gateBlocked: "Gate incomplete",
    decided: "Decided",
    evidence: "Recorded evidence",
    trades: "trades",
    oos: "Out of sample",
    drawdown: "Max drawdown",
    multipleTesting: "Multiple-testing correction",
    unavailable: "unavailable",
    gate: "Live-stream simulation gate",
    gatePassed: "Gate passed",
    gateFailed: "Gate failed",
    gatePending: "Gate not yet passed",
    risk: "Standing risk frame",
    riskLine: "1% per trade · 3% daily · 10% trailing drawdown",
    decision: "Governance decision",
    approve: "Approve",
    reject: "Reject",
    defer: "Defer",
    reasonPlaceholder: "A written reason is required…",
    reasonRequired: "A written reason is required before recording any decision.",
    approveDisabled:
      "Approval is disabled until the simulation gate passes with recorded evidence.",
    record: "Record decision",
    recording: "Recording…",
    recorded: "Decision recorded in the audit register -- no live effect.",
    failed: "Recording refused by name: ",
    latestDecision: "Latest decision",
    sourceEdge: "Edge breadth",
    sourceGeneration: "Evidence generation",
  },
} as const;

type Filter = "all" | "awaiting" | "gate" | "decided";

function fmt(value: number | null, digits = 3): string {
  return value == null ? "—" : value.toFixed(digits);
}

export default function GovernanceApprovalPage({
  lang,
}: {
  lang: Language;
}) {
  const rtl = isRtl(lang);
  const t = UI[rtl ? "ar" : "en"];
  const [filter, setFilter] = useState<Filter>("all");
  const [selectedId, setSelectedId] = useState<string>("");
  const [choice, setChoice] = useState<string>("defer");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [version, setVersion] = useState(0);

  const board = useData(() => api.getGovernanceBoard(), version);
  const data: GovernanceBoardSurface | null =
    board.source === "live" ? board.data : null;
  const queue = data?.queue ?? [];
  const visible = queue.filter((p) => {
    if (filter === "awaiting") return p.decision == null;
    if (filter === "gate") return !p.gate.approve_enabled;
    if (filter === "decided") return p.decision != null;
    return true;
  });
  const selected: GovernanceProposalView | null =
    visible.find(
      (p) => `${p.source}:${p.proposal_id}` === selectedId,
    ) ?? visible[0] ?? null;

  const gateLabel = (p: GovernanceProposalView) =>
    p.gate.state === "gate_passed"
      ? t.gatePassed
      : p.gate.state === "gate_failed"
        ? t.gateFailed
        : t.gatePending;

  async function record() {
    if (!selected || busy) return;
    if (!reason.trim()) {
      setMessage(t.reasonRequired);
      return;
    }
    setBusy(true);
    setMessage("");
    const res = await api.recordGovernanceDecision({
      source: selected.source,
      proposal_id: selected.proposal_id,
      decision: choice,
      reason: reason.trim(),
    });
    setBusy(false);
    if (res.ok) {
      setReason("");
      setMessage(t.recorded);
      setVersion((v) => v + 1);
    } else {
      setMessage(t.failed + (res.error ?? "unknown"));
    }
  }

  return (
    <div dir={rtl ? "rtl" : "ltr"} style={{ fontFamily: ff(lang) }}>
      <PageHeader title={t.title} subtitle={t.subtitle} lang={lang} />
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <StatusBadge status="propose_only" lang={lang} />
        <StateChip label={t.proposeOnly} color="#c9a227" />
      </div>
      <Card>
        <p style={{ margin: 0, color: "#0c2d4d" }}>{t.boundary}</p>
      </Card>

      {board.source === "loading" ? (
        <LoadingState label={t.loading} lang={lang} />
      ) : !data || data.state === "unmeasurable_named" ? (
        <EmptyState title={t.unavailableTitle} hint={t.unavailableHint} lang={lang} />
      ) : queue.length === 0 ? (
        <EmptyState title={t.emptyTitle} hint={t.emptyHint} lang={lang} />
      ) : (
        <>
          <SectionLabel lang={lang}>{t.queue}</SectionLabel>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {(
              [
                ["all", t.all],
                ["awaiting", t.awaiting],
                ["gate", t.gateBlocked],
                ["decided", t.decided],
              ] as Array<[Filter, string]>
            ).map(([id, label]) => (
              <button
                key={id}
                onClick={() => setFilter(id)}
                style={{
                  border: "1px solid #c9a227",
                  background: filter === id ? "#0c2d4d" : "transparent",
                  color: filter === id ? "#fff" : "#0c2d4d",
                  borderRadius: 999,
                  padding: "4px 14px",
                  cursor: "pointer",
                }}
              >
                {label}
              </button>
            ))}
          </div>

          <div style={{ display: "grid", gap: 8, marginTop: 12 }}>
            {visible.map((p) => (
              <button
                key={`${p.source}:${p.proposal_id}`}
                onClick={() =>
                  setSelectedId(`${p.source}:${p.proposal_id}`)
                }
                style={{
                  textAlign: rtl ? "right" : "left",
                  border: "1px solid #d8dee8",
                  borderRadius: 12,
                  padding: 12,
                  background:
                    selected?.proposal_id === p.proposal_id
                      ? "#f4f6fa"
                      : "#fff",
                  cursor: "pointer",
                }}
              >
                <strong>
                  {p.family} · {p.symbol} {p.timeframe}
                </strong>{" "}
                <span>
                  {p.source === "edge_breadth"
                    ? t.sourceEdge
                    : t.sourceGeneration}
                </span>{" "}
                <StateChip
                  label={gateLabel(p)}
                  color={
                    p.gate.approve_enabled ? "#1d7a4f" : "#b3541e"
                  }
                />
                {p.decision ? (
                  <span>
                    {" "}
                    · {t.latestDecision}: {p.decision.decision}
                  </span>
                ) : null}
              </button>
            ))}
          </div>

          {selected ? (
            <Card>
              <SectionLabel lang={lang}>{t.evidence}</SectionLabel>
              <p>
                EV {fmt(selected.evidence.ev_r)}R · PF{" "}
                {fmt(selected.evidence.pf, 2)} ·{" "}
                {selected.evidence.trades ?? "—"} {t.trades} ·{" "}
                {t.oos} EV {fmt(selected.evidence.oos_ev_r)}R ·{" "}
                {t.drawdown}{" "}
                {selected.evidence.max_drawdown_pct == null
                  ? t.unavailable
                  : `${fmt(selected.evidence.max_drawdown_pct, 2)}%`}{" "}
                · {t.multipleTesting}:{" "}
                {selected.evidence.multiple_testing == null
                  ? t.unavailable
                  : JSON.stringify(
                      selected.evidence.multiple_testing,
                    )}
              </p>
              <SectionLabel lang={lang}>{t.gate}</SectionLabel>
              <p>
                {gateLabel(selected)}
                {selected.gate.reason
                  ? ` — ${selected.gate.reason}`
                  : ""}
              </p>
              <SectionLabel lang={lang}>{t.risk}</SectionLabel>
              <p>
                {t.riskLine} — {selected.risk.note}
              </p>

              <SectionLabel lang={lang}>{t.decision}</SectionLabel>
              <div style={{ display: "flex", gap: 8 }}>
                {(
                  [
                    ["approve", t.approve],
                    ["defer", t.defer],
                    ["reject", t.reject],
                  ] as Array<[string, string]>
                ).map(([id, label]) => (
                  <button
                    key={id}
                    disabled={
                      id === "approve" &&
                      !selected.gate.approve_enabled
                    }
                    onClick={() => setChoice(id)}
                    style={{
                      border: "1px solid #c9a227",
                      background:
                        choice === id ? "#0c2d4d" : "transparent",
                      color: choice === id ? "#fff" : "#0c2d4d",
                      borderRadius: 999,
                      padding: "4px 16px",
                      cursor:
                        id === "approve" &&
                        !selected.gate.approve_enabled
                          ? "not-allowed"
                          : "pointer",
                      opacity:
                        id === "approve" &&
                        !selected.gate.approve_enabled
                          ? 0.45
                          : 1,
                    }}
                  >
                    {label}
                  </button>
                ))}
              </div>
              {!selected.gate.approve_enabled ? (
                <p style={{ color: "#b3541e" }}>{t.approveDisabled}</p>
              ) : null}
              <textarea
                value={reason}
                onChange={(e) => setReason(e.target.value)}
                placeholder={t.reasonPlaceholder}
                rows={3}
                style={{ width: "100%", marginTop: 8 }}
              />
              <button
                onClick={record}
                disabled={busy}
                style={{
                  marginTop: 8,
                  background: "#0c2d4d",
                  color: "#fff",
                  border: "1px solid #c9a227",
                  borderRadius: 999,
                  padding: "6px 20px",
                  cursor: "pointer",
                }}
              >
                {busy ? t.recording : t.record}
              </button>
              {message ? <p>{message}</p> : null}
            </Card>
          ) : null}
        </>
      )}

      <SectionLabel lang={lang}>{t.audit}</SectionLabel>
      {!data || data.audit.length === 0 ? (
        <p>{t.auditEmpty}</p>
      ) : (
        <div style={{ display: "grid", gap: 6 }}>
          {data.audit.map((d) => (
            <Card key={d.decision_id}>
              <strong>{d.decision}</strong> · {d.proposal_source}/
              {d.proposal_id} · {d.gate_state} · {d.decided_by}
              <div>{d.reason}</div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
