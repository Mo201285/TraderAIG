import { useEffect, useState } from "react";
import {
  fetchOperatorPanel,
  OPERATOR_PANEL_IDS,
  type OperatorPanelId,
  type OperatorPanelPayload,
} from "../../lib/api";
import type { Language } from "../../types";

/**
 * Phase-1 operator panels (design 2026-12-26): seven counts/status panels
 * behind a server-verified Cognito `operator` claim.
 *
 * This page is not an authorization surface. It sends the signed-in user's
 * Cognito ID token to `GET /operator/panels/<panel>`; the server verifies
 * the claim on every request and answers 404 to everyone else -- public,
 * registered, account owner, admin without the claim, and anyone flipping
 * the client-side `taig-operator-mode` localStorage toggle, which opens
 * nothing here. A 404 renders as a plain not-found, exactly what a
 * non-operator should see.
 *
 * Read-only structurally: no button on this page writes anything. Old data
 * never looks live: every panel shows its source `as_of` and the
 * server-computed freshness badge; unavailable is named, never zeroed.
 */

const TITLES: Record<OperatorPanelId, { ar: string; en: string }> = {
  "flow-split": {
    ar: "دراسة انقسام تدفق v1/v3 — عدّ وسلامة فقط",
    en: "v1/v3 flow-split study — counts and integrity only",
  },
  simulation: {
    ar: "حكم محاكاة نزيف v3 — وثيقة منجزة",
    en: "v3 bleed simulation verdict — finished document",
  },
  "dec28-readouts": {
    ar: "قراءتا 28 ديسمبر — ختم ثم حكم",
    en: "28 December readouts — sealed criteria, then verdict",
  },
  "generation-loops": {
    ar: "حلقات توليد — ملاحظات مؤرخة",
    en: "Generation loops — dated observations",
  },
  "bf1-shadow": { ar: "BF1 الظلي", en: "BF1 shadow" },
  "scalping-collector": {
    ar: "مجمّع سكالبينج لحظي أمامي — عدّ وسلامة فقط",
    en: "Scalping forward tick collector — counts and integrity only",
  },
  "register-snapshot": {
    ar: "لقطة تسجيل — عدّ وحالة مخطط 3",
    en: "Register snapshot — schema-3 counts and status",
  },
};

const FRESHNESS_LABEL: Record<string, { ar: string; en: string }> = {
  fresh: { ar: "طازج", en: "fresh" },
  stale: { ar: "قديم — آخر قراءة", en: "stale — last reading" },
  unavailable: { ar: "غير متاح", en: "unavailable" },
  fixed: { ar: "منجز — وثيقة ثابتة", en: "fixed — finished document" },
};

function PanelCard({
  panel,
  payload,
  lang,
}: {
  panel: OperatorPanelId;
  payload: OperatorPanelPayload | null;
  lang: Language;
}) {
  const isRtl = lang === "ar";
  const title = isRtl ? TITLES[panel].ar : TITLES[panel].en;
  if (!payload) {
    return (
      <section style={cardStyle}>
        <h2 style={titleStyle}>{title}</h2>
        <p style={mutedStyle}>{isRtl ? "جارٍ التحميل…" : "Loading…"}</p>
      </section>
    );
  }
  const freshness = FRESHNESS_LABEL[payload.freshness] ?? {
    ar: payload.freshness,
    en: payload.freshness,
  };
  const dimmed = payload.freshness === "stale" || payload.freshness === "unavailable";
  return (
    <section style={{ ...cardStyle, opacity: dimmed ? 0.65 : 1 }}>
      <h2 style={titleStyle}>{title}</h2>
      <p style={mutedStyle}>
        {(isRtl ? freshness.ar : freshness.en)}
        {payload.as_of != null &&
          ` — ${isRtl ? "حتى" : "as of"} ${String(payload.as_of)}`}
        {` · ${payload.source}`}
      </p>
      {panel === "flow-split" && (
        <p style={bannerStyle}>
          {isRtl
            ? "لا نتائج قبل بلوغ الحدود الدنيا وحكم محمد — عدّ وسلامة فقط"
            : "No outcomes before the minimums and Mohamed's judgement — counts and integrity only"}
        </p>
      )}
      {payload.freshness === "unavailable" ? (
        <p style={mutedStyle}>
          {isRtl ? "غير متاح — " : "Unavailable — "}
          {payload.unavailable_reason ?? "unknown"}
        </p>
      ) : (
        <pre style={preStyle} dir="ltr">
          {JSON.stringify(payload.data, null, 2)}
        </pre>
      )}
    </section>
  );
}

const cardStyle: React.CSSProperties = {
  border: "1px solid var(--border)",
  borderRadius: 12,
  padding: "1rem",
  marginBottom: "1rem",
  background: "var(--card, transparent)",
};
const titleStyle: React.CSSProperties = { fontSize: "1rem", margin: "0 0 0.5rem" };
const mutedStyle: React.CSSProperties = {
  color: "var(--muted-foreground)",
  fontSize: "0.8rem",
  margin: "0 0 0.5rem",
};
const bannerStyle: React.CSSProperties = {
  fontSize: "0.8rem",
  border: "1px solid var(--border)",
  borderRadius: 8,
  padding: "0.5rem",
};
const preStyle: React.CSSProperties = {
  fontSize: "0.75rem",
  overflowX: "auto",
  margin: 0,
};

export default function OperatorPanelsPage({ lang }: { lang: Language }) {
  const isRtl = lang === "ar";
  const [state, setState] = useState<
    | { kind: "loading" }
    | { kind: "not-found" }
    | { kind: "ready"; panels: Partial<Record<OperatorPanelId, OperatorPanelPayload>> }
  >({ kind: "loading" });

  useEffect(() => {
    let mounted = true;
    (async () => {
      const results = await Promise.all(
        OPERATOR_PANEL_IDS.map(async (panel) => {
          try {
            return [panel, await fetchOperatorPanel(panel)] as const;
          } catch {
            return [panel, null] as const;
          }
        }),
      );
      if (!mounted) return;
      const panels: Partial<Record<OperatorPanelId, OperatorPanelPayload>> = {};
      for (const [panel, payload] of results) {
        if (payload) panels[panel] = payload;
      }
      // Every panel 404s for a non-operator: render plain not-found and
      // announce nothing about the surface.
      if (Object.keys(panels).length === 0) {
        setState({ kind: "not-found" });
      } else {
        setState({ kind: "ready", panels });
      }
    })();
    return () => {
      mounted = false;
    };
  }, []);

  if (state.kind === "not-found") {
    return (
      <main dir={isRtl ? "rtl" : "ltr"} style={pageStyle}>
        <h1 style={{ fontSize: "1.25rem" }}>404</h1>
        <p style={mutedStyle}>
          {isRtl ? "الصفحة غير موجودة." : "Page not found."}
        </p>
      </main>
    );
  }

  return (
    <main dir={isRtl ? "rtl" : "ltr"} style={pageStyle}>
      <h1 style={{ fontSize: "1.25rem" }}>
        {isRtl ? "لوحات مشغّل — قراءة فقط" : "Operator panels — read only"}
      </h1>
      <p style={mutedStyle}>
        {isRtl
          ? "عدّ وحالة فقط، كل رقم بمصدره وتوقيته وحداثته. القديم لا يبدو حياً وغير المتاح يسمى ولا يصفّر."
          : "Counts and status only; every figure carries its source, timestamp and freshness. Old data never looks live; unavailable is named, never zeroed."}
      </p>
      {OPERATOR_PANEL_IDS.map((panel) => (
        <PanelCard
          key={panel}
          panel={panel}
          lang={lang}
          payload={
            state.kind === "ready" ? state.panels[panel] ?? null : null
          }
        />
      ))}
    </main>
  );
}

const pageStyle: React.CSSProperties = {
  maxWidth: 860,
  margin: "0 auto",
  padding: "1rem",
};
