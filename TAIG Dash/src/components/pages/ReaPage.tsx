import { useState } from "react";
import type {
  Language,
  ReaJob,
  ReaJobEvidenceView,
  ReaObservation,
  ReaObservationDisposition,
  ReaQueueAdmissionResult,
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

// Reverse Engineering Agent. REA runs an external engine over a shipped artifact
// and records the run as a job. The page also records operator review
// dispositions; it never claims trade authority, and every payload
// the backend returns says `is_authorisation: false`, which the page carries
// forward rather than inventing a "ready" signal.
//
// The ledger is read as a bounded PAGE (the backend caps `limit`, reports a true
// `total`), so a finding on page 1 is never mistaken for the whole history.

const PAGE_SIZE = 25;

const STATUS_COLOR: Record<string, string> = {
  requested: "#f59e0b",
  running: "#3b82f6",
  completed: "#22c55e",
  failed: "#ef4444",
};

const OUTCOME_COLOR: Record<string, string> = {
  completed: "#22c55e",
  timeout: "#f59e0b",
  engine_failed: "#ef4444",
  invalid_output: "#f59e0b",
  unavailable: "var(--muted-foreground)",
  invalid_request: "#f59e0b",
};

export default function ReaPage({ lang }: { lang: Language }) {
  const en = lang === "en";

  // `version` bumps after a successful investigation so every read re-fetches a
  // fresh server state rather than keeping a stale page.
  const [version, setVersion] = useState(0);
  const [page, setPage] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");

  const health = useData(async () => api.getReaHealth(), version);
  const autoStatus = useData(async () => api.getReaAutoStatus(), version);
  const capabilities = useData(async () => api.getReaCapabilities(), version);
  const summary = useData(async () => api.getReaSummary(), version);
  const jobs = useData(
    async () =>
      api.getReaJobs({
        status: statusFilter,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      }),
    // any of these changing must re-read
    version + page * 1000 + (statusFilter ? 7 : 0),
  );

  // Investigate form.
  const [command, setCommand] = useState("analyze-javascript-application");
  const [target, setTarget] = useState("");
  const [note, setNote] = useState("");
  const [feedEvidence, setFeedEvidence] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Linked-evidence read: one row at a time. `null` = nothing opened yet.
  const [evidenceJob, setEvidenceJob] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<ReaJobEvidenceView | null>(null);
  const [evidenceBusy, setEvidenceBusy] = useState(false);
  const [evidenceError, setEvidenceError] = useState<string | null>(null);

  const [notesJob, setNotesJob] = useState<ReaJob | null>(null);
  const [notesBusy, setNotesBusy] = useState(false);
  const [notesError, setNotesError] = useState<string | null>(null);

  const openNotes = async (jobId: string) => {
    if (notesJob?.job_id === jobId) {
      setNotesJob(null);
      setNotesError(null);
      return;
    }
    setNotesJob(null);
    setNotesError(null);
    setNotesBusy(true);
    const res = await api.getReaJob(jobId);
    setNotesBusy(false);
    if (!res.ok || !res.data) {
      setNotesError(res.error ?? (en ? "Could not read the REA notes" : "تعذّرت قراءة ملاحظات REA"));
      return;
    }
    setNotesJob(res.data.job);
  };

  const openEvidence = async (jobId: string) => {
    if (evidenceJob === jobId) {
      setEvidenceJob(null);
      setEvidence(null);
      setEvidenceError(null);
      return;
    }
    setEvidenceJob(jobId);
    setEvidence(null);
    setEvidenceError(null);
    setEvidenceBusy(true);
    const res = await api.getReaJobEvidence(jobId);
    setEvidenceBusy(false);
    if (!res.ok) {
      setEvidenceError(res.error ?? (en ? "Could not read the linked evidence" : "تعذّرت قراءة الأدلة المرتبطة"));
      return;
    }
    setEvidence(res.data);
  };

  const runAutoCycle = async () => {
    setError(null);
    setNotice(null);
    setBusy(true);
    const res = await api.runReaAutoCycle();
    setBusy(false);
    if (!res.ok) {
      setError(res.error ?? (en ? "Automatic cycle refused" : "رُفضت الدورة التلقائية"));
      return;
    }
    setNotice(en ? "Automatic REA cycle completed" : "اكتملت دورة REA التلقائية");
    setPage(0);
    setVersion((v) => v + 1);
  };

  const submit = async () => {
    setError(null);
    setNotice(null);
    if (!target.trim()) {
      setError(en ? "A target path is required" : "مسار الهدف مطلوب");
      return;
    }
    setBusy(true);
    const res = await api.investigateRea({
      command: command.trim(),
      target: target.trim(),
      note: note.trim(),
      feed_evidence: feedEvidence,
    });
    setBusy(false);
    if (!res.ok) {
      // A refused request (unknown command, empty target) or an engine that
      // could not answer is an honest refusal, never a success.
      setError(res.error ?? (en ? "Investigation refused" : "رُفض التحقيق"));
      return;
    }
    const job = res.data?.job;
    const outcome = job?.outcome ?? "unknown";
    setNotice(
      outcome === "completed"
        ? en ? "Investigation completed" : "اكتمل التحقيق"
        : en ? `Investigation recorded — ${outcome}` : `سُجّل التحقيق — ${outcome}`,
    );
    setTarget("");
    setNote("");
    setFeedEvidence(false);
    setPage(0);
    setVersion((v) => v + 1);
  };

  const h = health.data;
  const caps = capabilities.data;
  const smry = summary.data;
  const jobsView = jobs.data;
  const rows: ReaJob[] = jobsView?.jobs ?? [];
  const total = jobsView?.total ?? 0;
  const lastPage = Math.max(0, Math.ceil(total / PAGE_SIZE) - 1);

  return (
    <div>
      <PageHeader
        title={en ? "Reverse Engineering" : "الهندسة العكسية"}
        subtitle={
          en
            ? "Run the pinned REA engine over a shipped artifact and record what it observed. An investigation proposes findings — it never trades and never grants authority; the Risk Governor stays the only trade authority."
            : "شغّل محرك REA المثبّت على أصل مُشحون وسجّل ما لاحظه. يقترح التحقيق نتائج — لا يتداول ولا يمنح سلطة أبداً؛ يبقى حاكم المخاطر السلطة الوحيدة."
        }
        lang={lang}
        actions={
          <StateChip
            label={
              health.source === "loading"
                ? en ? "● LOADING" : "● تحميل"
                : h?.available
                  ? "● ENGINE READY"
                  : en ? "● ENGINE ABSENT" : "● المحرك غير موجود"
            }
            color={h?.available ? "#22c55e" : "#f59e0b"}
          />
        }
      />

      {error && (
        <Card style={{ marginBottom: "1rem", borderColor: "rgba(239,68,68,0.4)" }}>
          <div style={{ fontSize: "0.75rem", color: "#f87171", fontFamily: ff(lang) }}>{error}</div>
        </Card>
      )}
      {notice && (
        <Card style={{ marginBottom: "1rem", borderColor: "rgba(34,197,94,0.4)" }}>
          <div style={{ fontSize: "0.75rem", color: "#22c55e", fontFamily: ff(lang) }}>{notice}</div>
        </Card>
      )}

      {/* ---- Engine readiness ---- */}
      <Card style={{ marginBottom: "1.25rem" }}>
        <SectionLabel lang={lang}>{en ? "ENGINE" : "المحرك"}</SectionLabel>
        {health.source === "loading" && (
          <LoadingState lang={lang} label={en ? "Reading engine readiness…" : "جارٍ قراءة جاهزية المحرك…"} />
        )}
        {health.source !== "loading" && h && (
          <div style={{ fontSize: "0.74rem", fontFamily: ff(lang) }}>
            <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
              <Meta label={en ? "available" : "متاح"} value={h.available ? (en ? "yes" : "نعم") : en ? "no" : "لا"} />
              <Meta label={en ? "timeout (s)" : "المهلة (ث)"} value={String(h.timeout_seconds)} />
              <Meta label={en ? "node" : "node"} value={h.node_bin || "—"} mono />
              <Meta label="package" value={h.package_dir || "—"} mono />
            </div>
            {!h.available && (
              <div style={{ marginTop: 8, color: "var(--muted-foreground)" }}>
                {en
                  ? "The pinned rea-agents package is not installed on this deployment, so no investigation can run. Nothing is faked in its place."
                  : "حزمة rea-agents المثبّتة غير مثبّتة على هذا النشر، لذا لا يمكن تشغيل أي تحقيق. لا يُختلق شيء مكانها."}
              </div>
            )}
          </div>
        )}
        {health.source !== "loading" && !h && (
          <UnreachableState
            lang={lang}
            hint={
              en
                ? "Engine readiness is read live. The API could not be reached, so nothing is shown."
                : "تُقرأ جاهزية المحرك مباشرةً. تعذّر الوصول إلى الواجهة، لذا لا يُعرض شيء."
            }
          />
        )}
      </Card>

      {/* ---- Automatic scanner ---- */}
      <Card style={{ marginBottom: "1.25rem" }}>
        <SectionLabel lang={lang}>{en ? "AUTOMATIC SCANNER" : "الفحص التلقائي"}</SectionLabel>
        {autoStatus.source === "loading" && (
          <LoadingState lang={lang} label={en ? "Reading scanner status…" : "جارٍ قراءة حالة الفحص التلقائي…"} />
        )}
        {autoStatus.source !== "loading" && autoStatus.data && (
          <div style={{ fontSize: "0.74rem", fontFamily: ff(lang) }}>
            <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
              <Meta label={en ? "enabled" : "مفعّل"} value={autoStatus.data.enabled ? (en ? "yes" : "نعم") : en ? "no" : "لا"} />
              <Meta label={en ? "running" : "يعمل"} value={autoStatus.data.running ? (en ? "yes" : "نعم") : en ? "no" : "لا"} />
              <Meta label={en ? "interval (s)" : "الفترة (ث)"} value={String(autoStatus.data.interval_seconds)} />
              <Meta label={en ? "cycles" : "الدورات"} value={String(autoStatus.data.cycles)} />
              <Meta label={en ? "feed evidence" : "تغذية الأدلة"} value={autoStatus.data.feed_evidence ? (en ? "yes" : "نعم") : en ? "no" : "لا"} />
              <Btn onClick={runAutoCycle} disabled={busy}>
                {busy ? (en ? "Running…" : "جارٍ التشغيل…") : en ? "Run cycle" : "شغّل دورة"}
              </Btn>
            </div>
            {autoStatus.data.targets.length > 0 ? (
              <div style={{ marginTop: 8, color: "var(--muted-foreground)" }}>
                {autoStatus.data.targets.map((target) => `${target.command} · ${target.target}`).join("  |  ")}
              </div>
            ) : (
              <EmptyState lang={lang} title={en ? "No automatic targets" : "لا أهداف آلية"} hint={en ? "Set TRADERAIG_REA_AUTO_TARGETS or enable the default targets." : "اضبط TRADERAIG_REA_AUTO_TARGETS أو فعّل الأهداف الافتراضية."} />
            )}
            {autoStatus.data.results.length > 0 && (
              <div style={{ marginTop: 10, display: "grid", gap: 6 }}>
                {autoStatus.data.results.map((result) => (
                  <div key={`${result.command}:${result.target}`} style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <StateChip label={result.ok ? "VALIDATED" : "FAILED"} color={result.ok ? "var(--muted-foreground)" : "var(--muted-foreground)"} />
                    <span style={{ color: "var(--muted-foreground)" }}>{result.command}</span>
                    <span>{result.outcome}</span>
                    {result.job_id && <span style={{ color: "var(--muted-foreground)", fontFamily: "JetBrains Mono" }}>{result.job_id}</span>}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {autoStatus.source !== "loading" && !autoStatus.data && (
          <UnreachableState lang={lang} hint={en ? "Automatic scanner status is read live." : "تُقرأ حالة الفحص التلقائي مباشرةً."} />
        )}
      </Card>

      {/* ---- Open an investigation ---- */}
      <Card style={{ marginBottom: "1.25rem" }}>
        <SectionLabel lang={lang}>{en ? "OPEN AN INVESTIGATION" : "افتح تحقيقاً"}</SectionLabel>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
          <SelectField
            lang={lang}
            label={en ? "command" : "الأمر"}
            value={command}
            onChange={setCommand}
            options={(caps?.capabilities ?? []).map((c) => c.command).length > 0
              ? (caps?.capabilities ?? []).map((c) => c.command)
              : [command]}
          />
          <Field lang={lang} label={en ? "target path" : "مسار الهدف"} value={target} onChange={setTarget} wide />
          <Field lang={lang} label={en ? "note (optional)" : "ملاحظة (اختياري)"} value={note} onChange={setNote} />
          <label style={{ display: "flex", alignItems: "center", gap: 6, paddingBottom: 6 }}>
            <input type="checkbox" checked={feedEvidence} onChange={(e) => setFeedEvidence(e.target.checked)} />
            <span style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              feed_evidence
            </span>
          </label>
          <Btn variant="primary" onClick={submit} disabled={busy}>
            {busy ? (en ? "Running…" : "جارٍ التشغيل…") : en ? "Investigate" : "حقّق"}
          </Btn>
        </div>
        <div style={{ marginTop: 6, fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
          {en
            ? "feed_evidence ingests a completed run into the Evidence Plane at trust 0 (our own analysis); a failed run is never fed."
            : "يُدخل feed_evidence تشغيلاً مكتملاً إلى مستوى الأدلة عند درجة ثقة 0 (تحليلنا الخاص)؛ لا يُغذّى تشغيل فاشل أبداً."}
        </div>
      </Card>

      {/* ---- Declared capabilities ---- */}
      <Card style={{ marginBottom: "1.25rem" }}>
        <SectionLabel lang={lang}>{en ? "DECLARED CAPABILITIES" : "القدرات المُعلَنة"}</SectionLabel>
        {capabilities.source === "loading" && (
          <LoadingState lang={lang} label={en ? "Loading the roster…" : "جارٍ تحميل القائمة…"} />
        )}
        {capabilities.source !== "loading" && caps && caps.capabilities.length === 0 && (
          <EmptyState
            lang={lang}
            title={en ? "No capabilities declared" : "لا قدرات مُعلَنة"}
            hint={en ? "This deployment does not route any REA command." : "هذا النشر لا يوجّه أي أمر REA."}
          />
        )}
        {capabilities.source !== "loading" && caps && caps.capabilities.length > 0 && (
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.74rem", fontFamily: ff(lang) }}>
            <thead>
              <tr style={{ color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", fontSize: "0.62rem", textAlign: "start" }}>
                <th style={thStyle}>{en ? "COMMAND" : "الأمر"}</th>
                <th style={thStyle}>{en ? "TARGET KIND" : "نوع الهدف"}</th>
                <th style={thStyle}>{en ? "MISSION" : "المهمة"}</th>
              </tr>
            </thead>
            <tbody>
              {caps.capabilities.map((c) => (
                <tr key={c.command} style={{ borderTop: "1px solid var(--border)" }}>
                  <td style={{ ...tdStyle, fontFamily: "var(--font-mono)", fontSize: "0.66rem" }}>{c.command}</td>
                  <td style={tdStyle}>{c.target_kind}</td>
                  <td style={{ ...tdStyle, color: "var(--muted-foreground)" }}>{c.mission}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {capabilities.source !== "loading" && !caps && (
          <UnreachableState
            lang={lang}
            hint={en ? "The roster is read live; the API could not be reached." : "تُقرأ القائمة مباشرةً؛ تعذّر الوصول إلى الواجهة."}
          />
        )}
      </Card>

      {/* ---- Job ledger ---- */}
      <Card>
        <SectionLabel lang={lang}>
          {en ? "JOB LEDGER" : "سجل المهام"}
          {smry ? ` — ${smry.total} · ${smry.open} ${en ? "open" : "مفتوحة"}` : ""}
        </SectionLabel>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
          <SelectField
            lang={lang}
            label={en ? "status filter" : "تصفية الحالة"}
            value={statusFilter}
            onChange={(v) => {
              setStatusFilter(v);
              setPage(0);
            }}
            options={["", "requested", "running", "completed", "failed"]}
            allowEmpty
          />
        </div>

        {jobs.source === "loading" && (
          <LoadingState lang={lang} label={en ? "Loading investigations…" : "جارٍ تحميل التحقيقات…"} />
        )}
        {jobs.source !== "loading" && jobs.source !== "live" && (
          <UnreachableState
            lang={lang}
            hint={
              en
                ? "The ledger is read live. The API could not be reached, so no investigation is shown — nothing is fabricated."
                : "يُقرأ السجل مباشرةً. تعذّر الوصول إلى الواجهة، لذا لا يُعرض أي تحقيق — لا يُختلق شيء."
            }
          />
        )}
        {jobs.source === "live" && rows.length === 0 && (
          <EmptyState
            lang={lang}
            title={en ? "No investigations recorded" : "لا تحقيقات مسجّلة"}
            hint={en ? "Open one above; it appears here with its honest outcome." : "افتح واحداً أعلاه؛ سيظهر هنا بنتيجته الصادقة."}
          />
        )}
        {jobs.source === "live" && rows.length > 0 && (
          <>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.74rem", fontFamily: ff(lang) }}>
              <thead>
                <tr style={{ color: "var(--muted-foreground)", fontFamily: "var(--font-mono)", fontSize: "0.62rem", textAlign: "start" }}>
                  <th style={thStyle}>{en ? "COMMAND" : "الأمر"}</th>
                  <th style={thStyle}>{en ? "TARGET" : "الهدف"}</th>
                  <th style={thStyle}>{en ? "STATUS" : "الحالة"}</th>
                  <th style={thStyle}>{en ? "OUTCOME" : "النتيجة"}</th>
                  <th style={thStyle}>{en ? "NOTES" : "الملاحظات"}</th>
                  <th style={thStyle}>{en ? "EVIDENCE" : "الأدلة"}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((j) => (
                  <tr key={j.job_id} style={{ borderTop: "1px solid var(--border)" }}>
                    <td style={{ ...tdStyle, fontFamily: "var(--font-mono)", fontSize: "0.66rem" }}>{j.command}</td>
                    <td style={{ ...tdStyle, fontFamily: "var(--font-mono)", fontSize: "0.66rem", color: "var(--muted-foreground)" }}>{j.target}</td>
                    <td style={tdStyle}>
                      <StateChip label={j.status.toUpperCase()} color={STATUS_COLOR[j.status] ?? "var(--muted-foreground)"} />
                    </td>
                    <td style={tdStyle}>
                      <StateChip label={(j.outcome || "—").toUpperCase()} color={OUTCOME_COLOR[j.outcome] ?? "var(--muted-foreground)"} />
                      {j.detail && (
                        <span style={{ marginInlineStart: 6, fontSize: "0.66rem", color: "var(--muted-foreground)" }}>{j.detail}</span>
                      )}
                    </td>
                    <td style={tdStyle}>
                      {j.summary?.observations?.length ||
                      j.summary?.inferences?.length ||
                      j.summary?.unknowns?.length ? (
                        <button
                          type="button"
                          aria-expanded={notesJob?.job_id === j.job_id}
                          onClick={() => openNotes(j.job_id)}
                          style={{
                            background: "none",
                            border: "none",
                            padding: 0,
                            cursor: "pointer",
                            color: "var(--primary)",
                            fontFamily: "var(--font-body)",
                            fontSize: "0.72rem",
                            textDecoration: "underline",
                            minHeight: 44,
                            paddingInline: 8,
                          }}
                        >
                          {notesJob?.job_id === j.job_id
                            ? (en ? "hide notes" : "إخفاء الملاحظات")
                            : (en ? "review notes" : "راجع الملاحظات")}
                        </button>
                      ) : "—"}
                    </td>
                    <td style={{ ...tdStyle, fontFamily: "var(--font-mono)", fontSize: "0.62rem" }}>
                      {j.evidence_id ? (
                        <button
                          onClick={() => openEvidence(j.job_id)}
                          style={{
                            background: "none",
                            border: "none",
                            padding: 0,
                            cursor: "pointer",
                            color: "var(--primary)",
                            fontFamily: "var(--font-mono)",
                            fontSize: "0.62rem",
                            textDecoration: "underline",
                          }}
                        >
                          {evidenceJob === j.job_id ? (en ? "hide" : "إخفاء") : (en ? "view" : "عرض")} · {j.evidence_id}
                        </button>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 10 }}>
              <span style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                {en
                  ? `page ${page + 1} of ${lastPage + 1} · ${total} total`
                  : `صفحة ${page + 1} من ${lastPage + 1} · ${total} إجمالاً`}
              </span>
              <div style={{ display: "flex", gap: 6 }}>
                <Btn variant="ghost" onClick={() => setPage((p) => Math.max(0, p - 1))} disabled={page === 0}>
                  {en ? "← Prev" : "→ السابق"}
                </Btn>
                <Btn variant="ghost" onClick={() => setPage((p) => Math.min(lastPage, p + 1))} disabled={page >= lastPage}>
                  {en ? "Next →" : "التالي ←"}
                </Btn>
              </div>
            </div>

            {notesBusy && (
              <div style={{ marginTop: 12 }}>
                <LoadingState lang={lang} label={en ? "Loading REA notes…" : "جارٍ تحميل ملاحظات REA…"} />
              </div>
            )}
            {!notesBusy && notesError && (
              <div style={{ marginTop: 12 }}>
                <UnreachableState lang={lang} hint={notesError} />
              </div>
            )}
            {!notesBusy && !notesError && notesJob && (
              <div
                style={{
                  marginTop: 12,
                  padding: 12,
                  border: "1px solid var(--border)",
                  borderRadius: 6,
                  background: "var(--muted)",
                }}
              >
                <SectionLabel lang={lang}>{en ? "OBSERVATION REVIEW" : "مراجعة الملاحظات"}</SectionLabel>
                <div style={{ marginBottom: 10, fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                  {en
                    ? "REA notes are not verified facts. Record a disposition and rationale; this does not send content externally or authorize a trade."
                    : "ملاحظات REA ليست حقائق متحققة. سجّل القرار ومبرره؛ لا يؤدي ذلك إلى إرسال المحتوى خارجيًا أو السماح بتداول."}
                </div>
                {(notesJob.summary?.observations?.length ?? 0) === 0 &&
                (notesJob.summary?.inferences?.length ?? 0) === 0 &&
                (notesJob.summary?.unknowns?.length ?? 0) === 0 ? (
                  <EmptyState
                    lang={lang}
                    title={en ? "No structured notes" : "لا توجد ملاحظات منظّمة"}
                    hint={en ? "This completed run returned no observations, inferences, or unknowns." : "لم يُرجع هذا التشغيل المكتمل ملاحظات أو استنتاجات أو مجهولات."}
                  />
                ) : (
                  <>
                    {(notesJob.summary?.observations ?? []).map((observation) => (
                      <ObservationReview
                        key={observation.observation_id}
                        lang={lang}
                        jobId={notesJob.job_id}
                        canQueue={
                          notesJob.status === "completed" &&
                          notesJob.outcome === "completed" &&
                          Boolean(notesJob.evidence_id)
                        }
                        observation={observation}
                        onReviewed={setNotesJob}
                      />
                    ))}
                    <NoteList lang={lang} title={en ? "INFERENCES — NOT FACTS" : "استنتاجات — ليست حقائق"} rows={notesJob.summary?.inferences ?? []} />
                    <NoteList lang={lang} title={en ? "UNKNOWNS" : "مجهولات"} rows={notesJob.summary?.unknowns ?? []} />
                  </>
                )}
              </div>
            )}
            {evidenceJob && (
              <div
                style={{
                  marginTop: 12,
                  padding: 12,
                  border: "1px solid var(--border)",
                  borderRadius: 6,
                  background: "var(--muted)",
                }}
              >
                <SectionLabel lang={lang}>{en ? "LINKED EVIDENCE" : "الأدلة المرتبطة"}</SectionLabel>
                {evidenceBusy && (
                  <LoadingState lang={lang} label={en ? "Reading linked evidence…" : "جارٍ قراءة الأدلة المرتبطة…"} />
                )}
                {!evidenceBusy && evidenceError && (
                  <div style={{ fontSize: "0.72rem", color: "#f87171", fontFamily: ff(lang) }}>{evidenceError}</div>
                )}
                {!evidenceBusy && evidence && evidence.linked === false && (
                  <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                    {evidence.reason === "not_fed"
                      ? en
                        ? "This run was not fed into the Evidence Plane (it completed without feed_evidence), so there is no linked item. Nothing is fabricated in its place."
                        : "لم يُدخل هذا التشغيل إلى مستوى الأدلة (اكتمل دون feed_evidence)، لذا لا يوجد عنصر مرتبط. لا يُختلق شيء مكانه."
                      : en
                        ? "This run was fed, but the linked Evidence-Plane item is no longer present."
                        : "أُدخل هذا التشغيل، لكن عنصر مستوى الأدلة المرتبط لم يعد موجوداً."}
                  </div>
                )}
                {!evidenceBusy && evidence && evidence.linked && evidence.evidence && (
                  <div style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>
                    <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginBottom: 6 }}>
                      <Meta label={en ? "evidence id" : "معرّف الدليل"} value={evidence.evidence.evidence_id} mono />
                      <Meta label={en ? "source kind" : "نوع المصدر"} value={evidence.evidence.source_kind ?? "—"} />
                      <Meta label={en ? "topic" : "الموضوع"} value={evidence.evidence.topic ?? "—"} />
                      <Meta label={en ? "trust ladder" : "درجة الثقة"} value={String(evidence.evidence.trust_ladder ?? "—")} />
                    </div>
                    {evidence.evidence.headline && (
                      <div style={{ color: "var(--muted-foreground)" }}>{evidence.evidence.headline}</div>
                    )}
                    <div style={{ marginTop: 6, fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                      {en
                        ? "Fed as our own analysis at trust 0 (internal). The ladder only ever rises; nothing here grants any authority."
                        : "أُدخل كتحليلنا الخاص عند درجة ثقة 0 (داخلي). لا تنخفض الدرجة أبداً؛ لا شيء هنا يمنح أي سلطة."}
                    </div>
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </Card>
    </div>
  );
}

function ObservationReview({
  lang,
  jobId,
  canQueue,
  observation,
  onReviewed,
}: {
  lang: Language;
  jobId: string;
  canQueue: boolean;
  observation: ReaObservation;
  onReviewed: (job: ReaJob) => void;
}) {
  const en = lang === "en";
  const [disposition, setDisposition] = useState<
    Exclude<ReaObservationDisposition, "unreviewed">
  >(
    observation.disposition === "unreviewed"
      ? "needs_verification"
      : observation.disposition,
  );
  const [rationale, setRationale] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  const [scores, setScores] = useState({
    expected_value: "",
    data_availability: "",
    research_cost: "",
    risk: "",
    novelty: "",
    reproducibility: "",
  });
  const [queueBusy, setQueueBusy] = useState(false);
  const [queueError, setQueueError] = useState<string | null>(null);
  const [queueAdmission, setQueueAdmission] =
    useState<ReaQueueAdmissionResult | null>(null);

  const submit = async () => {
    setError(null);
    if (!rationale.trim()) {
      setError(en ? "A rationale is required" : "مبرر المراجعة مطلوب");
      return;
    }
    setBusy(true);
    const res = await api.reviewReaObservation(jobId, observation.observation_id, {
      disposition,
      rationale: rationale.trim(),
    });
    setBusy(false);
    if (!res.ok || !res.data) {
      setError(res.error ?? (en ? "Could not record this review" : "تعذّر تسجيل هذه المراجعة"));
      return;
    }
    setRationale("");
    onReviewed(res.data.job);
  };

  const submitQueueAdmission = async (
    event: React.FormEvent<HTMLFormElement>,
  ) => {
    event.preventDefault();
    setQueueError(null);
    const problemText = problem.trim();
    if (!problemText) {
      setQueueError(en ? "A research question is required" : "سؤال البحث مطلوب");
      return;
    }
    const parsedScores = Object.fromEntries(
      Object.entries(scores).map(([key, value]) => [key, Number(value)]),
    ) as Record<keyof typeof scores, number>;
    if (
      Object.values(scores).some((value) => value === "") ||
      Object.values(parsedScores).some(
        (value) => !Number.isFinite(value) || value < 0 || value > 1,
      )
    ) {
      setQueueError(
        en
          ? "Enter all six scores as numbers from 0 to 1"
          : "أدخل الدرجات الست كلها كأرقام من 0 إلى 1",
      );
      return;
    }
    setQueueBusy(true);
    const res = await api.enqueueReaObservation(
      jobId,
      observation.observation_id,
      { problem: problemText, ...parsedScores },
    );
    setQueueBusy(false);
    if (!res.ok || !res.data) {
      setQueueError(
        res.error ??
          (en ? "Could not admit this research question" : "تعذّر إدخال سؤال البحث"),
      );
      return;
    }
    setQueueAdmission(res.data);
  };

  const latestReview = observation.review_history?.[
    (observation.review_history?.length ?? 0) - 1
  ];
  const mayQueue =
    observation.disposition === "needs_external_research" &&
    latestReview?.disposition === "needs_external_research";

  return (
    <div style={{ padding: 10, marginBottom: 8, border: "1px solid var(--border)", borderRadius: 6 }}>
      <div style={{ fontSize: "0.74rem", whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{observation.text}</div>
      <div style={{ marginTop: 6, fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
        {en ? "Current disposition" : "القرار الحالي"}: {dispositionLabel(observation.disposition, en)}
      </div>
      {(observation.review_history ?? []).map((review) => (
        <div key={review.review_id} style={{ marginTop: 5, fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
          {review.created_at} · {review.reviewed_by} · {dispositionLabel(review.disposition, en)} · {review.rationale}
        </div>
      ))}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end", marginTop: 8 }}>
        <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
          <span style={labelStyle}>{en ? "REVIEW DISPOSITION" : "قرار المراجعة"}</span>
          <select
            value={disposition}
            onChange={(event) => setDisposition(event.target.value as typeof disposition)}
            style={{ ...selectStyle, minHeight: 44 }}
          >
            <option value="needs_verification">{en ? "Needs verification" : "يحتاج إلى تحقق"}</option>
            <option value="needs_external_research">{en ? "Needs external research" : "يحتاج إلى بحث خارجي"}</option>
            <option value="dismissed">{en ? "Dismissed" : "مستبعد"}</option>
          </select>
        </label>
        <label style={{ display: "flex", flexDirection: "column", gap: 3, flex: "1 1 240px" }}>
          <span style={labelStyle}>{en ? "RATIONALE" : "المبرر"}</span>
          <input
            type="text"
            value={rationale}
            maxLength={2000}
            onChange={(event) => setRationale(event.target.value)}
            style={{ ...selectStyle, minHeight: 44 }}
          />
        </label>
        <Btn onClick={submit} disabled={busy} style={{ minHeight: 44 }}>
          {busy ? (en ? "Recording…" : "جارٍ التسجيل…") : en ? "Record review" : "سجّل المراجعة"}
        </Btn>
      </div>
      {error && <div role="alert" style={{ marginTop: 6, fontSize: "0.68rem", color: "var(--danger)", fontFamily: ff(lang) }}>{error}</div>}
      {mayQueue && (
        <div
          style={{
            marginTop: 12,
            padding: 10,
            border: "1px solid var(--border)",
            borderRadius: 6,
          }}
        >
          <SectionLabel lang={lang}>
            {en ? "ADMIT TO RESEARCH QUEUE" : "إدراج في قائمة البحث"}
          </SectionLabel>
          {!canQueue ? (
            <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
              {en
                ? "This completed run has no linked evidence. A new investigation must explicitly enable feed_evidence before this observation can be admitted."
                : "لا يرتبط بهذا التحقيق المكتمل دليل. يجب تشغيل تحقيق جديد مع تفعيل feed_evidence صراحةً قبل إدراج هذه الملاحظة."}
            </div>
          ) : queueAdmission ? (
            <div role="status" style={{ fontSize: "0.72rem", fontFamily: ff(lang) }}>
              <div>
                {en ? "Queued" : "أُدرج في القائمة"} ·{" "}
                <span style={{ fontFamily: "var(--font-mono)" }}>
                  {queueAdmission.item.item_id}
                </span>
              </div>
              <div style={{ color: "var(--muted-foreground)" }}>
                {en ? "Priority" : "الأولوية"}:{" "}
                {queueAdmission.item.priority_label} ·{" "}
                {queueAdmission.item.priority_score}
              </div>
              <div style={{ marginTop: 4, color: "var(--muted-foreground)" }}>
                {en
                  ? "This creates research work only. It does not create a mission or authorize a trade."
                  : "ينشئ هذا عملاً بحثياً فقط؛ لا ينشئ مهمة ولا يجيز تداولاً."}
              </div>
            </div>
          ) : (
            <>
              <div style={{ marginBottom: 8, fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                {en
                  ? "Write the question and score every dimension yourself. Values are bounded 0–1; none are inferred or prefilled."
                  : "اكتب السؤال وحدد كل بُعد بنفسك. القيم بين 0 و1؛ لا تُستنتج الدرجات ولا تُملأ مسبقاً."}
              </div>
              <form onSubmit={submitQueueAdmission}>
                <label style={{ display: "flex", flexDirection: "column", gap: 3, marginBottom: 8 }}>
                  <span style={labelStyle}>
                    {en ? "RESEARCH QUESTION" : "سؤال البحث"}
                  </span>
                  <textarea
                    value={problem}
                    maxLength={2000}
                    required
                    onChange={(event) => setProblem(event.target.value)}
                    style={{
                      ...selectStyle,
                      minHeight: 72,
                      resize: "vertical",
                    }}
                  />
                </label>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 150px), 1fr))",
                    gap: 8,
                  }}
                >
                  {QUEUE_SCORE_FIELDS.map(({ key, en: english, ar }) => (
                    <label
                      key={key}
                      style={{ display: "flex", flexDirection: "column", gap: 3 }}
                    >
                      <span style={labelStyle}>{en ? english : ar} · 0–1</span>
                      <input
                        type="number"
                        min="0"
                        max="1"
                        step="any"
                        required
                        value={scores[key]}
                        onChange={(event) =>
                          setScores((current) => ({
                            ...current,
                            [key]: event.target.value,
                          }))
                        }
                        style={{ ...selectStyle, minHeight: 44 }}
                      />
                    </label>
                  ))}
                </div>
                <div style={{ marginTop: 8 }}>
                  <Btn variant="primary" disabled={queueBusy} style={{ minHeight: 44 }}>
                    {queueBusy
                      ? en ? "Enqueuing…" : "جارٍ الإدراج…"
                      : en ? "Add to research queue" : "أضف إلى قائمة البحث"}
                  </Btn>
                </div>
              </form>
            </>
          )}
          {queueError && (
            <div role="alert" style={{ marginTop: 6, fontSize: "0.68rem", color: "var(--danger)", fontFamily: ff(lang) }}>
              {queueError}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const QUEUE_SCORE_FIELDS = [
  { key: "expected_value", en: "EXPECTED VALUE", ar: "القيمة المتوقعة" },
  { key: "data_availability", en: "DATA AVAILABILITY", ar: "توفر البيانات" },
  { key: "research_cost", en: "RESEARCH COST", ar: "تكلفة البحث" },
  { key: "risk", en: "RISK", ar: "المخاطر" },
  { key: "novelty", en: "NOVELTY", ar: "الحداثة" },
  { key: "reproducibility", en: "REPRODUCIBILITY", ar: "قابلية التكرار" },
] as const;

function NoteList({ lang, title, rows }: { lang: Language; title: string; rows: string[] }) {
  if (rows.length === 0) return null;
  return (
    <div style={{ marginTop: 10 }}>
      <SectionLabel lang={lang}>{title}</SectionLabel>
      <ul style={{ margin: 0, paddingInlineStart: 20, fontSize: "0.72rem", fontFamily: ff(lang) }}>
        {rows.map((row, index) => <li key={`${index}:${row}`} style={{ marginBlock: 4, whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{row}</li>)}
      </ul>
    </div>
  );
}

function dispositionLabel(disposition: ReaObservationDisposition, en: boolean): string {
  const labels: Record<ReaObservationDisposition, string> = en
    ? {
        unreviewed: "Unreviewed",
        needs_verification: "Needs verification",
        needs_external_research: "Needs external research",
        dismissed: "Dismissed",
      }
    : {
        unreviewed: "غير مُراجع",
        needs_verification: "يحتاج إلى تحقق",
        needs_external_research: "يحتاج إلى بحث خارجي",
        dismissed: "مستبعد",
      };
  return labels[disposition];
}

const labelStyle: React.CSSProperties = {
  fontSize: "0.62rem",
  fontFamily: "var(--font-mono)",
  color: "var(--muted-foreground)",
  letterSpacing: "0.04em",
};

const selectStyle: React.CSSProperties = {
  padding: "6px 9px",
  borderRadius: 5,
  border: "1px solid var(--border)",
  background: "var(--muted)",
  color: "var(--foreground)",
  fontSize: "0.78rem",
  fontFamily: "var(--font-body)",
};

const thStyle: React.CSSProperties = {
  padding: "6px 8px",
  textAlign: "start",
  fontWeight: 500,
  letterSpacing: "0.04em",
};

const tdStyle: React.CSSProperties = {
  padding: "7px 8px",
  textAlign: "start",
  verticalAlign: "middle",
};

function Meta({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 80 }}>
      <span style={labelStyle}>{label}</span>
      <span style={{ fontFamily: mono ? "var(--font-mono)" : "var(--font-body)", fontSize: mono ? "0.66rem" : "0.78rem", wordBreak: "break-all" }}>
        {value}
      </span>
    </div>
  );
}

function Field({
  label,
  value,
  onChange,
  wide,
}: {
  lang: Language;
  label: string;
  value: string;
  onChange: (v: string) => void;
  wide?: boolean;
}) {
  return (
    <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
      <span style={labelStyle}>{label}</span>
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        autoComplete="off"
        style={{
          padding: "6px 9px",
          borderRadius: 5,
          border: "1px solid var(--border)",
          background: "var(--muted)",
          color: "var(--foreground)",
          fontSize: "0.78rem",
          fontFamily: "var(--font-body)",
          minWidth: wide ? 240 : 130,
        }}
      />
    </label>
  );
}

function SelectField({
  label,
  value,
  onChange,
  options,
  allowEmpty,
}: {
  lang: Language;
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: string[];
  allowEmpty?: boolean;
}) {
  const opts = Array.from(new Set(options));
  return (
    <label style={{ display: "flex", flexDirection: "column", gap: 3 }}>
      <span style={labelStyle}>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)} style={selectStyle}>
        {allowEmpty && <option value="">{allowEmpty ? "—" : ""}</option>}
        {opts.filter((o) => o !== "").map((o) => (
          <option key={o} value={o}>{o}</option>
        ))}
      </select>
    </label>
  );
}
