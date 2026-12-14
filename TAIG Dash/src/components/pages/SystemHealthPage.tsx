import { useState } from "react";
import type { Language, SystemHealthComponent } from "../../types";
import {
  Btn,
  Card,
  PageHeader,
  SectionLabel,
  StateChip,
  StatusDot,
  UnreachableState,
  ff,
  isRtl,
} from "../ui/shared";
import { useData, api } from "../../lib/useData";
import ProvenanceChip from "../ProvenanceChip";

const STATUS_COLORS: Record<string, string> = {
  Healthy: "#22c55e",
  Degraded: "#f59e0b",
  Disconnected: "#ef4444",
  Error: "#ef4444",
};

const STATUS_LABEL: Record<string, [string, string]> = {
  Healthy: ["Healthy", "سليم"],
  Degraded: ["Degraded", "متدهور"],
  Disconnected: ["Disconnected", "معزول"],
  Error: ["Error", "خطأ"],
};

const UI: Record<string, Record<string, string>> = {
  en: {
    page: "System Health",
    subtitle:
      "Aggegated runtime state across every IIOS layer (UPDATE.md §50). Data refreshes each visit.",
    overall: "OVERALL",
    components: "COMPONENTS",
    generated: "GENERATED",
    source: "SOURCE",
    refresh: "Refresh",
    loading: "Loading system health…",
    live: "live",
    mock: "mock",
    plus: "plus",
    componentsOf: "of",
    healthy: "healthy",
    launch: "GO-LIVE GATE",
    launchReady: "Ready for live orders",
    launchBlocked: "Not ready for live orders",
    launchHint:
      "Evidence-only read of the hard preconditions for accepting live orders — it never enables a live gate.",
    launchDown: "Backend not reachable — readiness unknown.",
    launchAllOk: "All hard preconditions are met.",
    launchBlocking: "blocking",
    severityHard: "HARD",
    severityAdvisory: "ADVISORY",
    recon: "EXECUTION RECONCILIATION",
    reconHint:
      "Broker/venue positions reconciled against internal intent. A ledger read — never a verdict.",
    reconDown: "Reconciliation ledger unreachable — nothing is fabricated.",
    attempted: "passes",
    lastAt: "last run",
    mismatches: "mismatches",
    okLabel: "clean",
    failLabel: "drift",
    pendingLabel: "not yet run",
    noRuns:
      "No reconciliation pass has run yet — reads as 'not yet checked', not 'clean'.",
    local: "local",
    remote: "venue",
  },
  ar: {
    page: "صحة النظام",
    subtitle:
      "حالة التشغيل المجمّعة لكل طبقات IIOS (UPDATE.md §50). تُحدَّث البيانات عند كل زيارة.",
    overall: "الإجمالي",
    components: "المكوّنات",
    generated: "الوقت",
    source: "المصدر",
    refresh: "تحديث",
    loading: "جارٍ تحميل صحة النظام…",
    live: "مباشر",
    mock: "محاكاة",
    plus: "من",
    componentsOf: "مكوّناً",
    healthy: "سليمة",
    recon: "مطابقة التنفيذ",
    reconHint: "مطابقة مراكز المنصة مع النية الداخلية. قراءة سجل — وليست حكماً.",
    reconDown: "سجل المطابقة غير متاح — لا يُختلق شيء.",
    attempted: "دورات",
    lastAt: "آخر تشغيل",
    mismatches: "اختلافات",
    okLabel: "سليم",
    failLabel: "انحراف",
    pendingLabel: "لم تُشغَّل بعد",
    noRuns: "لم تُجرَ أي مطابقة بعد — تُقرأ كـ«لم يُفحص بعد»، لا «سليم».",
    local: "محلي",
    remote: "المنصة",
  },
};

const COMPONENT_LABEL: Record<string, [string, string]> = {
  api: ["API (governance core)", "الواجهة (حوكمة)"],
  database: ["Database", "قاعدة البيانات"],
  market_data: ["Market Data", "بيانات السوق"],
  ai: ["AI / DSPy Layer", "طبقة الذكاء/دسباي"],
  dspy: ["DSPy Registry", "سجل برامج دسباي"],
  governance: ["Governance", "الحوكمة"],
  risk: ["Risk Center", "مركز المخاطر"],
  execution: ["Execution / MT5", "التنفيذ / MT5"],
  reconciliation: ["Reconciliation", "المطابقة"],
  learning: ["Learning Engine", "محرك التعلم"],
  storage: ["Storage", "التخزين"],
};

export default function SystemHealthPage({ lang }: { lang: Language }) {
  const rtl = isRtl(lang);
  const t = UI[lang];
  const [version, setVersion] = useState(0);
  const { data, source, error } = useData(() => api.getSystemHealth(), version);

  const components = data?.components as Record<string, SystemHealthComponent> | undefined;
  const entries = components ? Object.entries(components) : [];
  // The rollup counts only active-mode components: a by-design-off
  // component is a fact about the deployment shape, not a failure.
  const activeEntries = entries.filter(([, c]) => (c.mode ?? "active") === "active");
  const healthyCount = activeEntries.filter(([, c]) => c.status === "Healthy").length;
  const byDesignCount = entries.length - activeEntries.length;

  return (
    <div>
      <PageHeader
        title={t.page}
        subtitle={t.subtitle}
        lang={lang}
        actions={
          <Btn variant="ghost" onClick={() => setVersion((v) => v + 1)}>
            ↻ {t.refresh}
          </Btn>
        }
      />

      <Card style={{ marginBottom: "1rem", background: "rgba(59,130,246,0.04)", borderColor: "rgba(59,130,246,0.22)" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
          <SectionLabel lang={lang}>{rtl ? "بوابة التحكم التشغيلية" : "Operational Control Gate"}</SectionLabel>
          <StateChip
            label={rtl ? "وضع حوكمة" : "governance mode"}
            color="#3b82f6"
          />
        </div>
        <p style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", lineHeight: 1.6, margin: "8px 0 0", fontFamily: ff(lang) }}>
          {rtl
            ? "المشروع يبقى في وضع القراءة فقط حتى يصدر تفويض بشري واضح؛ لا توجد صلاحية تنفيذ من الواجهة أو من القنوات التشغيلية."
            : "The project remains read-only until explicit human authorization; no live execution authority is granted from the UI or operational channels."}
        </p>
      </Card>

      <LaunchGate lang={lang} version={version} />

      <ReconciliationPanel lang={lang} version={version} />

      {source === "loading" || !data ? (
        <Card>
          <div style={{ fontSize: "0.85rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
            {t.loading}
          </div>
        </Card>
      ) : source !== "live" ? (
        <Card>
          <UnreachableState lang={lang} />
        </Card>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
          {/* Overall banner */}
          <Card
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 12,
              borderColor: `${STATUS_COLORS[data.overall]}40`,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <StatusDot color={STATUS_COLORS[data.overall]} />
              <div>
                <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>
                  {t.overall}
                </div>
                <div style={{ fontFamily: "var(--font-display)", fontSize: "1.15rem", fontWeight: 600, color: STATUS_COLORS[data.overall] }}>
                  {STATUS_LABEL[data.overall]?.[rtl ? 1 : 0] ?? data.overall}
                </div>
              </div>
            </div>
            <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end", gap: 4, fontSize: "0.72rem", fontFamily: "var(--font-mono)" }}>
              <span style={{ color: "var(--muted-foreground)" }}>
                {healthyCount} {t.componentsOf} {activeEntries.length} {t.healthy}
                {byDesignCount > 0 ? ` · ${byDesignCount} ${rtl ? "بالتصميم" : "by design"}` : ""}
              </span>
              {data.mirror && (
                <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
                  <span style={{ color: "var(--muted-foreground)" }}>
                    {rtl ? "المرآة:" : "mirror:"}
                  </span>
                  <ProvenanceChip
                    state={data.mirror.state}
                    provenance={
                      data.mirror.last_device_snapshot_at
                        ? new Date(data.mirror.last_device_snapshot_at * 1000).toISOString().replace("T", " ").slice(0, 16) + " UTC"
                        : undefined
                    }
                    lang={lang}
                  />
                </span>
              )}
              <span style={{ color: "var(--muted-foreground)" }}>
                {t.source}: {source === "live" ? t.live : t.mock}
              </span>
              <span style={{ color: "var(--muted-foreground)", opacity: 0.6 }}>
                {t.generated}: {data.generated_at.replace("T", " ").replace("Z", "")}
              </span>
            </div>
          </Card>

          {/* Components grid */}
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))",
              gap: "0.75rem",
            }}
          >
            {entries.map(([key, c]) => {
              const color = STATUS_COLORS[c.status] ?? "var(--muted-foreground)";
              return (
                <Card key={key} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
                    <SectionLabel lang={lang}>
                      {COMPONENT_LABEL[key]?.[rtl ? 1 : 0] ?? key}
                    </SectionLabel>
                    <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
                      {c.mode === "by-design-off" && (
                        <StateChip
                          label={rtl ? "بالتصميم" : "by design"}
                          color="#3b82f6"
                        />
                      )}
                      <StateChip
                        label={STATUS_LABEL[c.status]?.[rtl ? 1 : 0] ?? c.status}
                        color={color}
                      />
                    </span>
                  </div>
                  <p style={{ fontSize: "0.74rem", lineHeight: 1.5, color: "var(--muted-foreground)", fontFamily: ff(lang), margin: 0 }}>
                    {c.detail}
                  </p>
                </Card>
              );
            })}
          </div>

          {/* Governance note */}
          <Card style={{ background: "rgba(245,158,11,0.04)" }}>
            <SectionLabel lang={lang}>{rtl ? "الحوكمة" : "GOVERNANCE"}</SectionLabel>
            <p style={{ fontSize: "0.78rem", lineHeight: 1.6, color: "var(--foreground)", fontFamily: ff(lang), margin: 0 }}>
              {data.governance}
            </p>
          </Card>
        </div>
      )}
    </div>
  );
}

function ReconciliationPanel({ lang, version }: { lang: Language; version: number }) {
  const rtl = isRtl(lang);
  const t = UI[lang];
  const { data, source, error } = useData(() => api.getReconciliation(), version);

  const when = (n: number | null | undefined) =>
    n ? new Date(n * 1000).toISOString().replace("T", " ").slice(0, 16) : "—";
  const muted = { color: "var(--muted-foreground)" } as const;
  const TYPE_LABEL: Record<string, [string, string]> = {
    missing_remote: ["missing at venue", "مفقود لدى المنصة"],
    missing_local: ["held at venue, untracked", "لدى المنصة وغير متتبَّع"],
    price_volume_mismatch: ["price / volume drift", "انحراف السعر/الحجم"],
  };
  const stateChip =
    !data || data.attempted === 0
      ? { label: t.pendingLabel, color: "#64748b" }
      : data.last_ok
        ? { label: t.okLabel, color: "#22c55e" }
        : { label: t.failLabel, color: "#ef4444" };

  return (
    <Card style={{ marginBottom: "1rem" }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
        <SectionLabel lang={lang}>{t.recon}</SectionLabel>
        {source === "live" && <StateChip label={stateChip.label} color={stateChip.color} />}
      </div>

      {source === "loading" || !data ? (
        <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", fontFamily: ff(lang), margin: "8px 0 0" }}>
          {t.loading}
        </p>
      ) : source !== "live" ? (
        <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", fontFamily: ff(lang), margin: "8px 0 0" }}>
          {t.reconDown}
          {error ? ": " + error : ""}
        </p>
      ) : (
        <>
          <p style={{ fontSize: "0.76rem", lineHeight: 1.6, color: "var(--muted-foreground)", fontFamily: ff(lang), margin: "8px 0" }}>
            {t.reconHint}
          </p>
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap", fontFamily: "var(--font-mono)", fontSize: "0.72rem" }}>
            <span>
              <span style={muted}>{t.attempted}: </span>
              {data.attempted}
            </span>
            <span>
              <span style={muted}>{t.lastAt}: </span>
              {when(data.last_at)}
            </span>
            <span style={{ color: data.mismatch_count ? "#ef4444" : "var(--muted-foreground)" }}>
              <span style={muted}>{t.mismatches}: </span>
              {data.mismatch_count}
            </span>
          </div>

          {data.attempted === 0 && (
            <p style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang), margin: "8px 0 0" }}>
              {data.note || t.noRuns}
            </p>
          )}

          {data.mismatches.length > 0 && (
            <div style={{ display: "flex", flexDirection: "column", marginTop: 8 }}>
              {data.mismatches.map((m, i) => {
                const label = TYPE_LABEL[m.type]?.[rtl ? 1 : 0] ?? m.type;
                return (
                  <div
                    key={i}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: 8,
                      padding: "6px 0",
                      borderTop: "1px solid var(--border)",
                      fontSize: "0.72rem",
                      fontFamily: "var(--font-mono)",
                    }}
                  >
                    <span style={{ color: "#ef4444", fontWeight: 600 }}>{label}</span>
                    <span style={muted}>{m.symbol ?? m.position_id}</span>
                    {m.local && m.remote && (
                      <span style={{ marginInlineStart: "auto", ...muted }}>
                        {t.local} {m.local.vol}@{m.local.ep} → {t.remote} {m.remote.vol}@{m.remote.ep}
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}
    </Card>
  );
}

function LaunchGate({ lang, version }: { lang: Language; version: number }) {
  const rtl = isRtl(lang);
  const t = UI[lang];
  const { data, source } = useData(() => api.getLaunchReadiness(), version);

  if (source === "loading") {
    return (
      <Card style={{ marginBottom: "1rem" }}>
        <div style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
          {t.loading}
        </div>
      </Card>
    );
  }
  if (source !== "live" || !data || !data.present) {
    return (
      <Card style={{ marginBottom: "1rem", borderColor: "rgba(245,158,11,0.35)" }}>
        <SectionLabel lang={lang}>{t.launch}</SectionLabel>
        <p style={{ fontSize: "0.8rem", color: "var(--muted-foreground)", fontFamily: ff(lang), margin: 0 }}>
          {t.launchDown}
        </p>
      </Card>
    );
  }

  const accent = data.ready ? "#22c55e" : "#ef4444";
  const ordered = [...data.checks].sort((a, b) => {
    if (a.severity !== b.severity) return a.severity === "hard" ? -1 : 1;
    if (a.ok !== b.ok) return a.ok ? 1 : -1;
    return 0;
  });

  return (
    <Card style={{ marginBottom: "1rem", borderColor: `${accent}40` }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <StatusDot color={accent} />
          <div>
            <div style={{ fontSize: "0.62rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", letterSpacing: "0.07em" }}>
              {t.launch}
            </div>
            <div style={{ fontFamily: "var(--font-display)", fontSize: "1.15rem", fontWeight: 600, color: accent }}>
              {data.ready ? t.launchReady : t.launchBlocked}
            </div>
          </div>
        </div>
        {!data.ready && (
          <span style={{ fontSize: "0.72rem", fontFamily: "var(--font-mono)", color: accent }}>
            {data.blocking.length} {t.launchBlocking}
          </span>
        )}
      </div>

      <p style={{ fontSize: "0.76rem", lineHeight: 1.6, color: "var(--muted-foreground)", fontFamily: ff(lang), margin: "10px 0 6px" }}>
        {t.launchHint}
      </p>

      <div style={{ display: "flex", flexDirection: "column" }}>
        {ordered.map((c) => {
          const hard = c.severity === "hard";
          const color = c.ok ? "#22c55e" : hard ? "#ef4444" : "#f59e0b";
          return (
            <div
              key={c.id}
              style={{ display: "flex", alignItems: "flex-start", gap: 8, padding: "7px 0", borderTop: "1px solid var(--border)" }}
            >
              <span style={{ width: 7, height: 7, borderRadius: "50%", background: color, marginTop: 5, flexShrink: 0 }} />
              <div style={{ flex: 1 }}>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span style={{ fontSize: "0.78rem", fontWeight: 500, fontFamily: ff(lang) }}>{c.label}</span>
                  <StateChip label={hard ? t.severityHard : t.severityAdvisory} color={hard ? "#64748b" : "#3b82f6"} />
                  {!c.ok && <StateChip label={rtl ? "غير مستوفى" : "unmet"} color={color} />}
                </div>
                <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 3, lineHeight: 1.5 }}>
                  {c.detail}
                </div>
              </div>
            </div>
          );
        })}
      </div>

      {data.ready && (
        <p style={{ fontSize: "0.74rem", color: "#22c55e", fontFamily: ff(lang), marginTop: 10, marginBottom: 0 }}>
          {t.launchAllOk}
        </p>
      )}
      {data.note && (
        <p style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 10, marginBottom: 0, opacity: 0.75 }}>
          {data.note}
        </p>
      )}
    </Card>
  );
}
