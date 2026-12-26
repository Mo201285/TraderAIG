import { useCallback, useEffect, useState } from "react";
import type { Language } from "../../types";
import { Btn, Card, PageHeader, SectionLabel, StateChip, ff, isRtl } from "../ui/shared";
import { api } from "../../lib/api";

/**
 * سجل التوصيات — the recommendations register, read from the public
 * snapshot the cloud publisher refreshes every five minutes
 * (/register-snapshot.json, same origin). Accounts arrive under Arabic
 * aliases only; grouping stays per account and totals are never combined.
 * A stale or unreachable snapshot is shown as such — never as live data.
 */

interface Outcome {
  status?: string;
  r?: number;
  realised_r?: number;
  decided_at?: string;
}

interface RegisterCard {
  card_id?: string;
  account_alias?: string;
  clearance_decision?: string;
  readiness?: {
    overall?: string;
    conditions?: Record<string, string>;
    reasons?: Record<string, string>;
  };
  strategy_id?: string;
  symbol?: string;
  direction?: string;
  timeframe?: string;
  venue?: string;
  entry?: number;
  stop_loss?: number;
  take_profit_1?: number;
  take_profit_2?: number;
  issued_at?: string;
  expires_at?: string;
  status?: string;
  outcome?: Outcome;
}

interface AccountRegister {
  new?: RegisterCard[];
  finished?: RegisterCard[];
  counts?: { new?: number; finished?: number };
  // Schema 3 public snapshot: counts/status only, no card detail.
  status_counts?: {
    new?: Record<string, number>;
    finished?: Record<string, number>;
  };
}

interface Snapshot {
  snapshot_schema?: number;
  generated_at?: string;
  stale_after_seconds?: number;
  accounts?: Record<string, AccountRegister>;
  under_review_count?: number;
  problems_count?: number;
  problems_reasons?: string[];
}

const UI: Record<string, Record<string, string>> = {
  en: {
    page: "Recommendations Register",
    subtitle:
      "Recommendation counts and statuses per account — refreshed from the published snapshot every five minutes. Card detail stays in the authenticated register; accounts are shown under aliases and never combined.",
    newTab: "New",
    finishedTab: "Finished",
    refresh: "Refresh",
    loading: "Loading register…",
    unavailable: "Register snapshot unavailable — no data is shown rather than stale data presented as live.",
    stale: "Snapshot is stale — last generated",
    updated: "Last updated (Cairo)",
    emptyNew: "No new recommendations for this account.",
    emptyFinished: "No finished recommendations for this account.",
    entry: "Entry",
    stop: "Stop",
    target1: "Target 1",
    target2: "Target 2",
    issued: "Issued",
    expires: "Expires",
    result: "Result",
    long: "Long",
    short: "Short",
    account: "Account",
    lots: "Lots",
    risk: "Risk",
    clearance: "Clearance",
    deviceOnly: "on device only",
    readiness: "Readiness",
    unknown: "Unknown",
    summaryOnly:
      "Public snapshot: counts and statuses only. Entry, stop, target and outcome detail is in the authenticated register, not published here.",
    underReview: "Under review",
    snapshotProblem: "Snapshot note",
  },
  ar: {
    page: "سجل التوصيات",
    subtitle:
      "عدّ التوصيات وحالاتها لكل حساب على حدة — تُحدَّث من اللقطة المنشورة كل خمس دقائق. تفاصيل البطاقات تبقى في السجل المصادق عليه؛ تظهر الحسابات بأسماء مستعارة ولا تُجمع أبداً.",
    newTab: "جديدة",
    finishedTab: "منتهية",
    refresh: "تحديث",
    loading: "جارٍ تحميل السجل…",
    unavailable: "لقطة السجل غير متاحة — لا تُعرض بيانات بدلاً من تقديم بيانات قديمة على أنها حية.",
    stale: "اللقطة قديمة — آخر توليد",
    updated: "آخر تحديث (القاهرة)",
    emptyNew: "لا توصيات جديدة لهذا الحساب.",
    emptyFinished: "لا توصيات منتهية لهذا الحساب.",
    entry: "الدخول",
    stop: "الوقف",
    target1: "الهدف 1",
    target2: "الهدف 2",
    issued: "صدرت",
    expires: "تنتهي",
    result: "النتيجة",
    long: "شراء",
    short: "بيع",
    account: "الحساب",
    lots: "الحجم",
    risk: "المخاطرة",
    clearance: "التصريح",
    deviceOnly: "على الجهاز فقط",
    readiness: "الجاهزية",
    unknown: "غير معروف",
    summaryOnly:
      "اللقطة العامة: عدّ وحالات فقط. تفاصيل الدخول والوقف والهدف والنتيجة في السجل المصادق عليه، ولا تُنشر هنا.",
    underReview: "قيد المراجعة",
    snapshotProblem: "ملاحظة اللقطة",
  },
};

const REASON_LABEL: Record<string, [string, string]> = {
  entry_range_missing: ["entry range missing", "نطاق الدخول غير موجود"],
  no_bars_after_issue: ["no bars after issue yet", "لا شموع بعد الإصدار بعد"],
  expiry_missing: ["expiry missing", "وقت الانتهاء غير موجود"],
  stop_or_direction_missing: ["stop or direction missing", "الوقف أو الاتجاه غير موجود"],
  account_not_covered_by_live_read: [
    "account not covered by the live device read",
    "الحساب غير مشمول بالقراءة الحية من الجهاز",
  ],
  risk_read_unavailable: ["risk read unavailable", "قراءة المخاطر غير متاحة"],
  position_read_unavailable: ["position read unavailable", "قراءة المراكز غير متاحة"],
};

const STATUS_COLOR: Record<string, string> = {
  won: "#22c55e",
  lost: "#ef4444",
  expired_open: "#f59e0b",
  expired: "#f59e0b",
  open: "#3b82f6",
  new: "#c9a227",
  pending: "#c9a227",
};

function fmtNum(v?: number): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-US", { maximumFractionDigits: 5 });
}

function fmtCairo(iso?: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("ar-EG", {
    timeZone: "Africa/Cairo",
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(d);
}

function RecommendationCard({ card, alias, lang }: { card: RegisterCard; alias?: string; lang: Language }) {
  const t = UI[lang];
  const rtl = isRtl(lang);
  const status = card.outcome?.status ?? card.status ?? "";
  const color = STATUS_COLOR[status] ?? "var(--muted-foreground)";
  const r = card.outcome?.realised_r ?? card.outcome?.r;
  const accountAlias = card.account_alias ?? alias;
  const rows: Array<[string, string]> = [
    [t.account, accountAlias ?? t.unknown],
    [t.entry, fmtNum(card.entry)],
    [t.stop, fmtNum(card.stop_loss)],
    [t.target1, fmtNum(card.take_profit_1)],
    [t.target2, fmtNum(card.take_profit_2)],
    [t.issued, fmtCairo(card.issued_at)],
    [t.expires, fmtCairo(card.expires_at)],
    // Lots/risk live in the device record and never enter the
    // public snapshot; name that instead of a silent blank.
    [t.lots, t.deviceOnly],
    [t.risk, t.deviceOnly],
    [t.clearance, card.clearance_decision ?? t.unknown],
  ];
  const unknownReasons = Object.entries(card.readiness?.conditions ?? {})
    .filter(([, state]) => state === "unknown")
    .map(([code]) => {
      const reason = card.readiness?.reasons?.[code];
      return reason ? REASON_LABEL[reason]?.[rtl ? 1 : 0] ?? reason : code;
    });
  return (
    <Card style={{ borderTop: "2px solid #c9a227", padding: "0.9rem 1rem" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 8 }}>
        <div style={{ fontFamily: ff(lang), fontWeight: 700, color: "#0c2d4d" }}>
          {card.symbol ?? "—"}
          <span style={{ marginInlineStart: 8, fontSize: "0.75rem", color: "var(--muted-foreground)", fontWeight: 500 }}>
            {card.direction === "short" ? t.short : t.long}
            {card.timeframe ? ` · ${card.timeframe}` : ""}
            {card.venue ? ` · ${card.venue}` : ""}
          </span>
        </div>
        <span style={{ display: "flex", gap: 6 }}>
          {accountAlias && <StateChip label={accountAlias} color="#c9a227" />}
          {status && <StateChip label={status} color={color} />}
        </span>
      </div>
      {card.strategy_id && (
        <div style={{ fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginBottom: 8, direction: "ltr", textAlign: rtl ? "right" : "left" }}>
          {card.strategy_id}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "4px 14px", fontSize: "0.78rem" }}>
        {rows.map(([label, value]) => (
          <div key={label} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
            <span style={{ color: "var(--muted-foreground)" }}>{label}</span>
            <span style={{ fontFamily: "var(--font-mono)" }}>{value}</span>
          </div>
        ))}
      </div>
      {card.readiness?.overall && (
        <div style={{ marginTop: 8, fontSize: "0.75rem", color: "var(--muted-foreground)" }}>
          {t.readiness}: {card.readiness.overall === "unknown" ? t.unknown : card.readiness.overall}
          {unknownReasons.length > 0 && ` — ${[...new Set(unknownReasons)].join("؛ ")}`}
        </div>
      )}
      {typeof r === "number" && (
        <div style={{ marginTop: 8, fontSize: "0.8rem", fontWeight: 700, color: r >= 0 ? "#22c55e" : "#ef4444" }}>
          {t.result}: {r >= 0 ? "+" : ""}{r.toFixed(2)}R
        </div>
      )}
    </Card>
  );
}

export default function RegisterPage({ lang }: { lang: Language }) {
  const t = UI[lang];
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<"new" | "finished">("new");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.getRegisterSnapshot<Snapshot>();
      if (!data || typeof data !== "object" || !data.accounts) throw new Error("shape");
      setSnapshot(data);
      setFailed(false);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), 60_000);
    return () => window.clearInterval(id);
  }, [load]);

  const generatedMs = snapshot?.generated_at ? new Date(snapshot.generated_at).getTime() : NaN;
  const staleAfterMs = (snapshot?.stale_after_seconds ?? 900) * 1000;
  const isStale = Number.isFinite(generatedMs) && Date.now() - generatedMs > staleAfterMs;
  const accounts = snapshot?.accounts ? Object.entries(snapshot.accounts) : [];

  return (
    <div style={{ padding: "1.5rem", fontFamily: ff(lang) }} dir={isRtl(lang) ? "rtl" : "ltr"}>
      <PageHeader
        title={t.page}
        subtitle={t.subtitle}
        lang={lang}
        actions={<Btn onClick={() => void load()}>{t.refresh}</Btn>}
      />

      {snapshot?.generated_at && (
        <div style={{ fontSize: "0.75rem", color: isStale ? "#f59e0b" : "var(--muted-foreground)", marginBottom: "1rem" }}>
          {isStale ? `${t.stale} ` : `${t.updated}: `}
          {fmtCairo(snapshot.generated_at)}
        </div>
      )}

      {snapshot && (snapshot.under_review_count !== undefined || (snapshot.problems_count ?? 0) > 0) && (
        <div style={{ fontSize: "0.75rem", color: "var(--muted-foreground)", marginBottom: "1rem" }}>
          {snapshot.under_review_count !== undefined && (
            <span>{t.underReview}: {snapshot.under_review_count}</span>
          )}
          {(snapshot.problems_count ?? 0) > 0 && (
            <span>
              {" · "}{t.snapshotProblem}: {(snapshot.problems_reasons ?? []).join(", ") || snapshot.problems_count}
            </span>
          )}
        </div>
      )}

      {loading && !snapshot && <div style={{ color: "var(--muted-foreground)" }}>{t.loading}</div>}
      {failed && !snapshot && (
        <Card style={{ padding: "1rem", color: "#f59e0b" }}>{t.unavailable}</Card>
      )}

      {snapshot && (
        <>
          <div style={{ display: "flex", gap: 8, marginBottom: "1.25rem" }}>
            {(["new", "finished"] as const).map((key) => (
              <Btn
                key={key}
                variant={tab === key ? "primary" : "ghost"}
                onClick={() => setTab(key)}
              >
                {key === "new" ? t.newTab : t.finishedTab}
              </Btn>
            ))}
          </div>

          {accounts.map(([alias, account]) => {
            const cards = account[tab] ?? [];
            const count = account.counts?.[tab] ?? cards.length;
            return (
              <section key={alias} style={{ marginBottom: "2rem" }}>
                <SectionLabel lang={lang}>
                  {alias} — {tab === "new" ? t.newTab : t.finishedTab}: {count}
                </SectionLabel>
                {cards.length === 0 && account.status_counts ? (
                  <Card style={{ padding: "0.9rem 1rem" }}>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 8 }}>
                      {Object.entries(account.status_counts[tab] ?? {}).map(([status, n]) => (
                        <StateChip
                          key={status}
                          label={`${status}: ${n}`}
                          color={STATUS_COLOR[status] ?? "var(--muted-foreground)"}
                        />
                      ))}
                      {Object.keys(account.status_counts[tab] ?? {}).length === 0 && (
                        <span style={{ color: "var(--muted-foreground)", fontSize: "0.85rem" }}>
                          {tab === "new" ? t.emptyNew : t.emptyFinished}
                        </span>
                      )}
                    </div>
                    <div style={{ color: "var(--muted-foreground)", fontSize: "0.8rem" }}>
                      {t.summaryOnly}
                    </div>
                  </Card>
                ) : cards.length === 0 ? (
                  <div style={{ color: "var(--muted-foreground)", fontSize: "0.85rem" }}>
                    {tab === "new" ? t.emptyNew : t.emptyFinished}
                  </div>
                ) : (
                  <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: 12 }}>
                    {cards.map((card, i) => (
                      <RecommendationCard key={card.card_id ?? `${alias}-${tab}-${i}`} card={card} alias={alias} lang={lang} />
                    ))}
                  </div>
                )}
              </section>
            );
          })}
        </>
      )}
    </div>
  );
}
