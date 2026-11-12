import { useState } from "react";
import type {
  Language,
  OkxEquityInstrument,
} from "../../types";
import { EmptyState, ErrorState, LoadingState } from "../../design";
import { useData, api } from "../../lib/useData";
import { Btn, Card, SectionLabel, ff } from "../ui/shared";

const UI: Record<Language, Record<string, string>> = {
  en: {
    title: "OKX X-stock market data",
    subtitle:
      "Read-only public spot instruments and confirmed candles for research context.",
    refresh: "Refresh instruments",
    source: "Source",
    live: "Live API data",
    unavailable: "Unavailable",
    select: "Instrument",
    choose: "Choose an instrument",
    loading: "Loading OKX instruments…",
    loadingBars: "Loading confirmed candles…",
    noInstruments: "No live OKX X-stock spot instruments",
    noInstrumentsHint: "The public instrument catalogue returned no matches.",
    chooseHint: "Select an instrument to inspect its latest confirmed daily bars.",
    bars: "Confirmed daily candles",
    noBars: "No confirmed candles available",
    noBarsHint: "OKX did not return a closed daily candle for this instrument.",
    fetched: "Fetched",
    asOf: "Latest closed bar",
    time: "UTC time",
    open: "Open",
    high: "High",
    low: "Low",
    close: "Close",
    volume: "Base volume",
    validation:
      "Research preview only. These instruments are not connected to the Strategy Lab validation runner, the live MarketPlane, or order execution.",
    limits:
      "OKX X-stock spot symbols do not establish legal ownership, regional availability, redemption rights, or trading eligibility. Prices are quoted in the listed stablecoin; corporate-action adjustment is unknown.",
    loadError: "OKX data could not be loaded.",
  },
  ar: {
    title: "بيانات سوق X-stocks من OKX",
    subtitle:
      "أدوات Spot عامة وشموع مؤكدة للبحث فقط، مع قراءة دون صلاحية كتابة.",
    refresh: "تحديث الأدوات",
    source: "المصدر",
    live: "بيانات API مباشرة",
    unavailable: "غير متاح",
    select: "الأداة",
    choose: "اختر أداة",
    loading: "جارٍ تحميل أدوات OKX…",
    loadingBars: "جارٍ تحميل الشموع المؤكدة…",
    noInstruments: "لا توجد أدوات X-stock نشطة في OKX",
    noInstrumentsHint: "لم تُرجع قائمة الأدوات العامة نتائج مطابقة.",
    chooseHint: "اختر أداة لمعاينة أحدث الشموع اليومية المغلقة.",
    bars: "الشموع اليومية المؤكدة",
    noBars: "لا توجد شموع مؤكدة",
    noBarsHint: "لم تُرجع OKX شمعة يومية مغلقة لهذه الأداة.",
    fetched: "وقت الجلب",
    asOf: "أحدث شمعة مغلقة",
    time: "الوقت UTC",
    open: "الافتتاح",
    high: "الأعلى",
    low: "الأدنى",
    close: "الإغلاق",
    volume: "حجم الأصل",
    validation:
      "معاينة بحثية فقط. هذه الأدوات غير موصولة بمحرك التحقق في المختبر أو MarketPlane الحي أو تنفيذ الأوامر.",
    limits:
      "رمز OKX X-stock لا يثبت الملكية القانونية أو التوافر الإقليمي أو حق الاسترداد أو أهلية التداول. الأسعار مقومة بالعملة المستقرة المدرجة، ومعالجة إجراءات الشركات غير معروفة.",
    loadError: "تعذّر تحميل بيانات OKX.",
  },
};

const timestamp = (value: number | null | undefined, lang: Language) =>
  value
    ? new Date(value * 1000).toLocaleString(lang === "ar" ? "ar" : "en", {
        timeZone: "UTC",
        timeZoneName: "short",
      })
    : "—";

export default function OKXEquityResearchPanel({
  lang,
}: {
  lang: Language;
}) {
  const t = UI[lang];
  const [catalogVersion, setCatalogVersion] = useState(0);
  const [windowVersion, setWindowVersion] = useState(0);
  const [marketId, setMarketId] = useState("");
  const catalog = useData(
    () => api.getOkxEquityInstruments(),
    catalogVersion,
  );
  const window = useData(
    () =>
      marketId
        ? api.getOkxEquityCandles(marketId, "D1", 60)
        : Promise.resolve({
            ok: true,
            data: null,
            source: "live" as const,
          }),
    windowVersion,
  );

  const instruments = catalog.data ?? [];
  const selected = instruments.find(
    (instrument: OkxEquityInstrument) => instrument.market_id === marketId,
  );
  const marketWindow = window.data;
  const rows = marketWindow?.bars.slice(-12).reverse() ?? [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 10 }}>
      <Card>
        <div style={{ display: "flex", gap: 10, alignItems: "flex-start", flexWrap: "wrap" }}>
          <div style={{ flex: 1, minWidth: 220 }}>
            <SectionLabel lang={lang}>{t.title}</SectionLabel>
            <div style={{ fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 5 }}>
              {t.subtitle}
            </div>
          </div>
          <Btn
            variant="ghost"
            disabled={catalog.source === "loading"}
            onClick={() => setCatalogVersion((value) => value + 1)}
          >
            {t.refresh}
          </Btn>
        </div>
        <div style={{ fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)", marginTop: 8 }}>
          {t.source}: {catalog.source === "live" && !catalog.error ? t.live : t.unavailable}
        </div>
        {catalog.source === "loading" ? (
          <div style={{ marginTop: 12 }}><LoadingState label={t.loading} lang={lang} /></div>
        ) : catalog.error ? (
          <div style={{ marginTop: 12 }}><ErrorState title={t.loadError} hint={catalog.error} lang={lang} /></div>
        ) : !instruments.length ? (
          <div style={{ marginTop: 12 }}><EmptyState title={t.noInstruments} hint={t.noInstrumentsHint} lang={lang} /></div>
        ) : (
          <div style={{ maxWidth: 520, marginTop: 12 }}>
            <label style={{ display: "block", fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              {t.select}
            </label>
            <select
              value={marketId}
              onChange={(event) => {
                setMarketId(event.target.value);
                setWindowVersion((value) => value + 1);
              }}
              style={{
                width: "100%",
                marginTop: 4,
                padding: "8px 10px",
                border: "1px solid var(--border)",
                borderRadius: 6,
                background: "var(--muted)",
                color: "var(--foreground)",
                fontFamily: "var(--font-mono)",
              }}
            >
              <option value="">{t.choose}</option>
              {instruments.map((instrument: OkxEquityInstrument) => (
                <option key={instrument.market_id} value={instrument.market_id}>
                  {instrument.market_id} · {instrument.quote_currency}
                </option>
              ))}
            </select>
          </div>
        )}
      </Card>

      <Card>
        <SectionLabel lang={lang}>{t.bars}{selected ? ` · ${selected.market_id}` : ""}</SectionLabel>
        {marketId && window.source === "loading" ? (
          <div style={{ marginTop: 12 }}><LoadingState label={t.loadingBars} lang={lang} /></div>
        ) : window.error ? (
          <div style={{ marginTop: 12 }}><ErrorState title={t.loadError} hint={window.error} lang={lang} /></div>
        ) : !marketId ? (
          <div style={{ marginTop: 12 }}><EmptyState title={t.choose} hint={t.chooseHint} lang={lang} /></div>
        ) : !marketWindow || !rows.length ? (
          <div style={{ marginTop: 12 }}><EmptyState title={t.noBars} hint={t.noBarsHint} lang={lang} /></div>
        ) : (
          <>
            <div style={{ display: "flex", gap: 16, flexWrap: "wrap", marginTop: 8, fontSize: "0.65rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
              <span>{t.asOf}: {timestamp(marketWindow.data_as_of, lang)}</span>
              <span>{t.fetched}: {timestamp(marketWindow.fetched_at, lang)}</span>
              <span>{marketWindow.currency} · {marketWindow.price_adjustment}</span>
            </div>
            <div style={{ overflowX: "auto", marginTop: 10 }}>
              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.68rem", fontFamily: "var(--font-mono)" }}>
                <thead>
                  <tr>
                    {[t.time, t.open, t.high, t.low, t.close, t.volume].map((heading) => (
                      <th key={heading} style={{ textAlign: "start", padding: "6px 8px", color: "var(--muted-foreground)", borderBottom: "1px solid var(--border)" }}>{heading}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((bar) => (
                    <tr key={bar.time}>
                      <td style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)" }}>{timestamp(bar.time, lang)}</td>
                      {[bar.open, bar.high, bar.low, bar.close, bar.volume].map((value, index) => (
                        <td key={index} style={{ padding: "6px 8px", borderBottom: "1px solid var(--border)" }}>{value.toLocaleString(lang === "ar" ? "ar" : "en", { maximumFractionDigits: 8 })}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Card>

      <Card>
        <div style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--foreground)" }}>{t.validation}</div>
        <div style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)", marginTop: 6 }}>{t.limits}</div>
      </Card>
    </div>
  );
}
