import type { Language, MirrorState } from "../types";
import { StateChip, isRtl } from "./ui/shared";

// Provenance chip for cloud-mirror snapshots (design §5).
//
// Every mirror surface carries its provenance: who published it, when, and
// how fresh it is. A missing snapshot reads as "no snapshot yet" — never as
// a silent zero, and never as live data.
const STATE_META: Record<MirrorState, { en: string; ar: string; color: string }> = {
  fresh: { en: "fresh", ar: "حديث", color: "#22c55e" },
  stale: { en: "stale", ar: "قديم", color: "#f59e0b" },
  missing: { en: "no snapshot yet", ar: "لا لقطة بعد", color: "#64748b" },
};

export default function ProvenanceChip({
  state,
  provenance,
  lang = "en",
}: {
  state: MirrorState;
  provenance?: string | null;
  lang?: Language;
}) {
  const rtl = isRtl(lang);
  const meta = STATE_META[state];
  return (
    <span style={{ display: "inline-flex", flexDirection: "column", gap: 4, alignItems: "flex-start" }}>
      <StateChip label={rtl ? meta.ar : meta.en} color={meta.color} />
      {provenance ? (
        <span style={{ fontSize: "0.66rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", lineHeight: 1.5 }}>
          {provenance}
        </span>
      ) : null}
    </span>
  );
}
