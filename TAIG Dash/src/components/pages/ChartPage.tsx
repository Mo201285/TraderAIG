import { useEffect, useRef, useState } from "react";
import type {
  ChartCandle,
  ChartContextResponse,
  MirrorResponse,
  VenueCandlesPayload,
  ChartExternalEvidenceResponse,
  ChartLivePrice,
  ChartLiquidityLandmark,
  ChartPatternOverlay,
  ChartPatterns,
  ChartPoiLandmark,
  ChartProvenance,
  ChartStrategy,
  ChartTimeframes,
  ChartTimelineEvent,
  EvidenceRow,
  Language,
  MarketContext,
} from "../../types";
import { toneColors } from "../../design/tokens";
import { api } from "../../lib/useData";
import ProvenanceChip from "../ProvenanceChip";
import {
  Card,
  EmptyState,
  ErrorState,
  LoadingState,
  PageHeader,
  ProgressRing,
  SectionLabel,
  StateChip,
  ff,
  isRtl,
} from "../ui/shared";
import {
  CandlestickSeries,
  ColorType,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type UTCTimestamp,
} from "lightweight-charts";

// ---------------------------------------------------------------- text

const T = {
  en: {
    title: "Chart / Market Read",
    sub: "How the system reads the chart — price, levels inferred from candles, and the story behind the bias.",
    symbol: "Symbol",
    timeframe: "Timeframe",
    refresh: "Refresh",
    source: "Source",
    live: "live",
    mock: "mock",
    fresh: "fresh",
    stale: "stale",
    nodata: "no data",
    barsUnit: "bars",
    loading: "Loading candles…",
    noCandlesTitle: "No candles from terminal",
    noCandlesHint: "The MT5 terminal is not connected yet. Start it and press refresh.",
    score: "Context score",
    regime: "Regime",
    trends: "Trend stack",
    macro: "Macro",
    intermediate: "Intermediate",
    micro: "Micro",
    indicators: "Technical indicators",
    indicatorsSub: "Calculated from these candles; descriptive context, not a trade signal.",
    externalEvidence: "External market evidence",
    externalEvidenceSub: "Source-reported macro and sentiment data from the Evidence Plane; no composite or impact is inferred.",
    readOnlyEvidence: "Read-only · source-reported",
    macroEvidence: "Economic events",
    sentimentEvidence: "Market sentiment",
    noExternalEvidence: "No macro or sentiment evidence is recorded for this market.",
    noExternalEvidenceHint: "Check that an authorized source has delivered records to the Evidence Plane.",
    noSourceEvidence: "No evidence recorded.",
    loadingEvidence: "Loading external evidence…",
    evidenceError: "External evidence is unavailable",
    evidenceErrorHint: "Check the signed-in principal and Evidence Plane availability.",
    evidenceRouteUnavailable: "Chart evidence is not available in the active API version.",
    evidenceRouteUnavailableHint: "The dashboard is newer than the API. Schedule a controlled API update; do not restart the active service without a maintenance window. Use Refresh after the update to retry.",
    evidenceReceived: "Ingested",
    evidenceMarket: "Markets",
    evidenceRecord: "Evidence record",
    indicatorUnavailable: "Indicator data is unavailable from this source.",
    insufficientHistory: "Insufficient candle history",
    rsi: "RSI (14)",
    macd: "MACD (12, 26, 9)",
    bollinger: "Bollinger (20, 2)",
    stochastic: "Stochastic (14, 3)",
    line: "Line",
    signal: "Signal",
    histogram: "Histogram",
    upper: "Upper",
    middle: "Middle",
    lower: "Lower",
    percentB: "%B",
    bandwidth: "Width",
    percentK: "%K",
    percentD: "%D",
    structure: "Internal structure",
    structureExt: "External structure",
    premium: "Range position (premium/discount)",
    compression: "Compression",
    liq: "Liquidity + SMC/ICT hierarchy",
    inferredNote: "Inferred from these candles — not observed orders, order-book depth, or stop data.",
    poi: "SMC/ICT point of interest (inferred)",
    poiSource: "Levels inferred from candles — each landmark labelled by its source timeframe; the parent timeframe sets context, this timeframe is the focus.",
    aligned: "aligned with parent trend",
    counter: "counter to parent trend",
    neutralAlign: "parent trend neutral",
    nestedPoi: "local POI nested in parent POI",
    overlappingPoi: "POIs overlapping",
    separatePoi: "POIs separate",
    confluent: "liquidity confluent across timeframes",
    separateLiq: "liquidity separate per timeframe",
    hiddenLandmarks: "landmarks hidden by the hierarchy budget",
    s: "Support (inferred)",
    r: "Resistance (inferred)",
    bb: "Above price (inferred)",
    sb: "Below price (inferred)",
    story: "What the system thinks",
    strategy: "Strategy selection",
    strategySub: "Which lab strategies fit the current regime",
    fit: "regime fit",
    trades: "trades",
    noStrategy: "No strategies registered for this symbol yet.",
    ranges: "range",
    off: "offline",
    on: "connected",
    flow: "Market flow",
    flowSub: "How price moved, in order — sweep → displacement → gap → retrace.",
    noEvents: "No structural events in this window.",
    eventsUnit: "events",
    moreEvents: "older hidden",
    evSweep: "level sweep (inferred)",
    evDisplacement: "displacement",
    evFvg: "imbalance",
    evRetrace: "retrace",
    patterns: "Patterns inferred from candles",
    patternsNote: "Drawn from these candles — geometric, harmonic and head-and-shoulders structures are hypotheses, not confirmed orders. Gold zones are higher-timeframe patterns projected onto this smaller timeframe.",
    noPatterns: "No pattern structure in this window.",
    higherPatterns: "Higher-timeframe pattern zones",
    insideZone: "price inside zone",
    aboveZone: "price above zone",
    belowZone: "price below zone",
    candlePattern: "Last candle pattern (inferred)",
    noCandlePattern: "No named pattern on the last candle.",
    lastPrice: "Last price",
    mt5Venue: "MT5 venue",
    twelveFallback: "TwelveData fallback",
    forming: "forming",
    completed: "completed",
    broken: "broken",
    layers: "Chart layers",
    layerLevels: "Liquidity hierarchy",
    layerCurrent: "Current patterns",
    layerHigher: "Higher-timeframe zones",
    layerHarmonic: "Harmonic",
    layerLabels: "Point labels",
    layerPoi: "SMC/ICT POI",
    layerBroken: "Broken patterns",
    cleanDefault: "Hierarchy: one context zone (parent pattern or SMC/ICT POI) + one current-timeframe focus + nearest inferred liquidity above/below, last 120 candles; harmonic, broken and point labels stay hidden until enabled.",
    hiddenPatterns: "hidden by the clean default",
  },
  ar: {
    title: "الشارت / قراءة السوق",
    sub: "كيف يقرأ النظام الشارت — السعر والمستويات المستنتجة من الشموع والقصة الكامنة خلف التوجه.",
    symbol: "الرمز",
    timeframe: "الفريم",
    refresh: "تحديث",
    source: "المصدر",
    live: "مباشر",
    mock: "تجريبي",
    fresh: "حديث",
    stale: "متأخر",
    nodata: "لا بيانات",
    barsUnit: "شمعة",
    loading: "جارٍ تحميل الشموع…",
    noCandlesTitle: "لا توجد شموع من الطرفية",
    noCandlesHint: "طرفية MT5 غير متصلة بعد. شغّلها ثم اضغط تحديث.",
    score: "درجة السياق",
    regime: "النظام",
    trends: "حزمة الاتجاهات",
    macro: "الطويل",
    intermediate: "المتوسط",
    micro: "القصير",
    indicators: "المؤشرات الفنية",
    indicatorsSub: "محسوبة من هذه الشموع؛ سياق وصفي وليست إشارة تداول.",
    externalEvidence: "أدلة السوق الخارجية",
    externalEvidenceSub: "بيانات الاقتصاد والمشاعر كما وردت في مساحة الأدلة؛ لا يُشتق منها مؤشر مركب أو أثر.",
    readOnlyEvidence: "قراءة فقط · من المصدر",
    macroEvidence: "الأحداث الاقتصادية",
    sentimentEvidence: "مشاعر السوق",
    noExternalEvidence: "لا توجد أدلة مسجلة عن الاقتصاد أو المشاعر لهذا السوق.",
    noExternalEvidenceHint: "تحقق من وصول بيانات من مصدر مخوّل إلى مساحة الأدلة.",
    noSourceEvidence: "لا توجد أدلة مسجلة.",
    loadingEvidence: "جارٍ تحميل الأدلة الخارجية…",
    evidenceError: "الأدلة الخارجية غير متاحة",
    evidenceErrorHint: "تحقق من هوية الجلسة وإتاحة مساحة الأدلة.",
    evidenceRouteUnavailable: "مسار أدلة الشارت غير متاح في نسخة الـAPI النشطة.",
    evidenceRouteUnavailableHint: "اللوحة أحدث من الـAPI. حدّث الخدمة ضمن نافذة صيانة مضبوطة؛ لا تُعد تشغيلها دون نافذة صيانة. استخدم «تحديث» بعد ذلك لإعادة المحاولة.",
    evidenceReceived: "وقت الإدخال",
    evidenceMarket: "الأسواق",
    evidenceRecord: "سجل الدليل",
    indicatorUnavailable: "بيانات المؤشرات غير متاحة من هذا المصدر.",
    insufficientHistory: "سجل الشموع غير كافٍ",
    rsi: "RSI (14)",
    macd: "MACD (12، 26، 9)",
    bollinger: "بولينجر (20، 2)",
    stochastic: "ستوكاستك (14، 3)",
    line: "الخط",
    signal: "الإشارة",
    histogram: "المدرج",
    upper: "علوي",
    middle: "وسط",
    lower: "سفلي",
    percentB: "%B",
    bandwidth: "العرض",
    percentK: "%K",
    percentD: "%D",
    structure: "البنية الداخلية",
    structureExt: "البنية الخارجية",
    premium: "موقع النطاق (بريميوم/خصم)",
    compression: "الانضغاط",
    liq: "تسلسل السيولة ومعالم SMC/ICT",
    inferredNote: "مستنتجة من هذه الشموع — ليست أوامر مرصودة ولا عمق دفتر أوامر ولا بيانات وقف.",
    poi: "نقطة اهتمام SMC/ICT مستنتجة",
    poiSource: "مستويات مستنتجة من الشموع — كل معلم موسوم بفريمه المصدر؛ الفريم الأعلى يضع السياق وهذا الفريم هو التركيز.",
    aligned: "متوافق مع اتجاه الفريم الأعلى",
    counter: "معاكس لاتجاه الفريم الأعلى",
    neutralAlign: "اتجاه الفريم الأعلى محايد",
    nestedPoi: "نقطة الاهتمام المحلية داخل منطقة الفريم الأعلى",
    overlappingPoi: "منطقتا الاهتمام متداخلتان",
    separatePoi: "منطقتا الاهتمام منفصلتان",
    confluent: "السيولة ملتقيّة عبر الفريمات",
    separateLiq: "السيولة منفصلة لكل فريم",
    hiddenLandmarks: "معالم مخفية بميزانية التسلسل",
    s: "دعم (مستنتج)",
    r: "مقاومة (مستنتجة)",
    bb: "فوق السعر (مستنتج)",
    sb: "تحت السعر (مستنتج)",
    story: "ما يراه النظام",
    strategy: "اختيار الاستراتيجية",
    strategySub: "ما الاستراتيجيات الأنسب للنظام الحالي",
    fit: "توافق مع النظام",
    trades: "صفقة",
    noStrategy: "لا توجد استراتيجيات مسجّلة لهذا الرمز بعد.",
    ranges: "نطاق",
    off: "غير متصل",
    on: "متصل",
    flow: "تدفق السوق",
    flowSub: "كيف تحرّك السعر بالترتيب — كشط ← دفع ← فجوة ← ارتداد.",
    noEvents: "لا أحداث بنيوية في هذه النافذة.",
    eventsUnit: "حدث",
    moreEvents: "أقدم مخفي",
    evSweep: "كشط مستوى مستنتج",
    evDisplacement: "دفع سعري",
    evFvg: "فجوة قيمة",
    evRetrace: "ارتداد",
    patterns: "تشكيلات مستنتجة من الشموع",
    patternsNote: "مرسومة من هذه الشموع — التشكيلات الهندسية والهارمونيك والرأس والكتفين فرضيات، لا أوامر مؤكدة. المناطق الذهبية نماذج الفريم الأعلى مسقطة على هذا الفريم الأصغر.",
    noPatterns: "لا تشكيل في هذه النافذة.",
    higherPatterns: "مناطق نماذج الفريم الأعلى",
    insideZone: "السعر داخل المنطقة",
    aboveZone: "السعر فوق المنطقة",
    belowZone: "السعر تحت المنطقة",
    candlePattern: "نمط الشمعة الأخيرة (مستنتج)",
    noCandlePattern: "لا نمط مسمّى على الشمعة الأخيرة.",
    lastPrice: "آخر سعر",
    mt5Venue: "منصة MT5",
    twelveFallback: "احتياطي TwelveData",
    forming: "قيد التشكل",
    completed: "مكتمل",
    broken: "مكسور",
    layers: "طبقات الشارت",
    layerLevels: "تسلسل السيولة",
    layerCurrent: "نماذج الفريم الحالي",
    layerHigher: "مناطق الفريم الأعلى",
    layerHarmonic: "الهارمونيك",
    layerLabels: "تسميات النقاط",
    layerPoi: "منطقة SMC/ICT",
    layerBroken: "النماذج المكسورة",
    cleanDefault: "التسلسل: منطقة سياق واحدة (نموذج الفريم الأعلى أو منطقة SMC/ICT) + تركيز واحد من الفريم الحالي + أقرب سيولة مستنتجة فوق/تحت، وآخر 120 شمعة؛ الهارمونيك والمكسور وتسميات النقاط مخفية حتى تفعيلها.",
    hiddenPatterns: "مخفي بالوضع النظيف الافتراضي",
  },
} as const;

const TREND_LABEL: Record<string, [string, string]> = {
  bullish: ["Bullish", "صاعد"],
  bearish: ["Bearish", "هابط"],
  sideways: ["Sideways", "عرضي"],
};

const PATTERN_LABEL: Record<string, [string, string]> = {
  bull_flag: ["Bull flag", "علم صاعد"],
  bear_flag: ["Bear flag", "علم هابط"],
  ascending_triangle: ["Ascending triangle", "مثلث صاعد"],
  descending_triangle: ["Descending triangle", "مثلث هابط"],
  double_top: ["Double top", "قمة مزدوجة"],
  double_bottom: ["Double bottom", "قاع مزدوج"],
  rising_wedge: ["Rising wedge", "وتد صاعد"],
  falling_wedge: ["Falling wedge", "وتد هابط"],
  rectangle_range: ["Rectangle range", "مستطيل"],
  bat: ["Bat (harmonic)", "خفاش (هارمونيك)"],
  gartley: ["Gartley (harmonic)", "غارتلي (هارمونيك)"],
  butterfly: ["Butterfly (harmonic)", "فراشة (هارمونيك)"],
  crab: ["Crab (harmonic)", "سلطعون (هارمونيك)"],
  shark: ["Shark (harmonic)", "قرش (هارمونيك)"],
  cypher: ["Cypher (harmonic)", "سايفر (هارمونيك)"],
  abcd: ["ABCD (harmonic)", "ABCD (هارمونيك)"],
  head_shoulders: ["Head and shoulders", "رأس وكتفين"],
  inverse_head_shoulders: ["Inverse head and shoulders", "رأس وكتفين مقلوب"],
  pin_bar: ["Pin bar", "بن بار"],
  bullish_engulfing: ["Bullish engulfing", "ابتلاع صاعد"],
  bearish_engulfing: ["Bearish engulfing", "ابتلاع هابط"],
  inside_bar: ["Inside bar", "شمعة داخلية"],
  doji: ["Doji", "دوجي"],
  compression_to_expansion: ["Compression → expansion", "انضغاط ← انطلاق"],
};

const PATTERN_COLOR: Record<string, string> = {
  geometric: toneColors.info,
  harmonic: toneColors.warn,
  head_shoulders: toneColors.danger,
};

const TREND_COLOR: Record<string, string> = {
  bullish: toneColors.ok,
  bearish: toneColors.danger,
  sideways: toneColors.muted,
};

const SUPPORT = toneColors.ok;
const RESISTANCE = toneColors.danger;
const BUY_LIQ = toneColors.info;
const SELL_LIQ = toneColors.muted;
const POI = toneColors.warn;

// Structural events use the shared semantic tones so their labels remain
// meaningful without depending on a unique chart-only color palette.
const EVENT_COLOR: Record<ChartTimelineEvent["type"], string> = {
  sweep: toneColors.warn,
  displacement: toneColors.info,
  fvg: toneColors.muted,
  retrace: toneColors.ok,
};

// Live refresh cadence. The backend serves a bounded plane read, so a light
// poll keeps candles and the honest freshness chip current without a second
// decision path or a WebSocket to maintain. Polling only runs while the tab is
// visible; a backgrounded tab does not hammer the terminal.
const CHART_POLL_MS = 5000;
const EVIDENCE_POLL_MS = 60_000;

// ---------------------------------------------------------------- chart

function chartTime(c: ChartCandle, timeframe: string): UTCTimestamp | string {
  if (timeframe.startsWith("D")) {
    return new Date(c.time * 1000).toISOString().slice(0, 10);
  }
  return c.time as UTCTimestamp;
}

// Clean chart default (2026-12-20): the chart was drawing every layer at
// once -- up to 22 patterns across both timeframes plus duplicated
// support/liquidity lines and every point label. Drawing is now capped
// and layered; the full inferred set stays available behind toggles and
// in the pattern cards' hidden count. Inference itself is unchanged.
const CHART_VISIBLE_CANDLES = 120;
const MAX_DRAWN_PATTERNS = 2;

type ChartLayers = {
  levels: boolean;
  current: boolean;
  higher: boolean;
  harmonic: boolean;
  labels: boolean;
  poi: boolean;
  broken: boolean;
};

const DEFAULT_CHART_LAYERS: ChartLayers = {
  levels: true,
  current: true,
  higher: true,
  harmonic: false,
  labels: false,
  poi: true,
  broken: false,
};

function patternEndTime(pattern: ChartPatternOverlay): number {
  return pattern.points.reduce((latest, point) => Math.max(latest, point.time), 0);
}

function selectDrawnPatterns(
  patterns: ChartPatternOverlay[],
  layers: ChartLayers,
  visibleStartTime: number,
): ChartPatternOverlay[] {
  const eligible = patterns.filter((pattern) =>
    (layers.broken || pattern.state !== "broken")
    && patternEndTime(pattern) >= visibleStartTime);
  // Dedupe repeated family/direction structures (current and projected
  // separately), keeping only the most recent of each.
  const byFamilyDirection = new Map<string, ChartPatternOverlay>();
  for (const pattern of eligible) {
    const key = `${pattern.projection ? "higher" : "current"}|${pattern.family}|${pattern.direction}`;
    const kept = byFamilyDirection.get(key);
    if (!kept || patternEndTime(pattern) > patternEndTime(kept)) {
      byFamilyDirection.set(key, pattern);
    }
  }
  const deduped = [...byFamilyDirection.values()].sort(
    (a, b) => patternEndTime(b) - patternEndTime(a));
  const formingFirst = (list: ChartPatternOverlay[]) =>
    [...list].sort((a, b) =>
      Number(b.state === "forming") - Number(a.state === "forming")
      || patternEndTime(b) - patternEndTime(a));
  const higher = layers.higher
    ? formingFirst(deduped.filter((pattern) => pattern.projection)).slice(0, 1)
    : [];
  const current = layers.current
    ? formingFirst(deduped.filter(
        (pattern) => !pattern.projection && pattern.family !== "harmonic")).slice(0, 1)
    : [];
  const harmonic = layers.harmonic
    ? formingFirst(deduped.filter(
        (pattern) => !pattern.projection && pattern.family === "harmonic"
          && pattern.state === "forming")).slice(0, 1)
    : [];
  // One focus only on the smaller timeframe: the current pattern, or the
  // harmonic when current patterns are off -- never both competing.
  const focus = current.length ? current : harmonic;
  return [...higher, ...focus].slice(0, MAX_DRAWN_PATTERNS);
}

function ChartCanvas({
  candles,
  liquidity,
  poi,
  patterns,
  showLabels,
  timeframe,
  rtl,
  resetKey,
}: {
  candles: ChartCandle[];
  liquidity: ChartLiquidityLandmark[];
  poi: ChartPoiLandmark | null;
  patterns: ChartPatternOverlay[];
  showLabels: boolean;
  timeframe: string;
  rtl: boolean;
  resetKey: string;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const linesRef = useRef<IPriceLine[]>([]);
  const patternSeriesRef = useRef<ISeriesApi<"Line">[]>([]);
  const fittedRef = useRef<string>("");
  const latest = candles[candles.length - 1];
  const accessibleLabel = rtl
    ? `مخطط شموع؛ ${candles.length} شمعة على إطار ${timeframe}. آخر شمعة: الافتتاح ${latest.open}، الأعلى ${latest.high}، الأدنى ${latest.low}، الإغلاق ${latest.close}.`
    : `Candlestick chart; ${candles.length} candles on ${timeframe}. Latest candle: open ${latest.open}, high ${latest.high}, low ${latest.low}, close ${latest.close}.`;

  // The chart itself is built once per (timeframe, rtl). A live refresh must not
  // tear it down: recreating the chart on every poll would reset the operator's
  // zoom and scroll every few seconds, which is unusable on a live surface.
  useEffect(() => {
    if (!hostRef.current) return;

    const chart = createChart(hostRef.current, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: "transparent" },
        textColor: "var(--muted-foreground)",
        fontFamily: rtl ? "var(--font-arabic)" : "var(--font-body)",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: "rgba(148,163,184,0.07)" },
        horzLines: { color: "rgba(148,163,184,0.07)" },
      },
      rightPriceScale: { borderColor: "var(--border)" },
      timeScale: { borderColor: "var(--border)", timeVisible: !timeframe.startsWith("D") },
      crosshair: {
        mode: 0,
        vertLine: { color: "rgba(245,158,11,0.35)", labelBackgroundColor: "#d97706" },
        horzLine: { color: "rgba(245,158,11,0.35)", labelBackgroundColor: "#d97706" },
      },
    });

    const series = chart.addSeries(CandlestickSeries, {
      upColor: toneColors.ok,
      downColor: toneColors.danger,
      wickUpColor: toneColors.ok,
      wickDownColor: toneColors.danger,
      borderVisible: false,
    });

    chartRef.current = chart;
    seriesRef.current = series;
    linesRef.current = [];
    patternSeriesRef.current = [];
    fittedRef.current = "";

    return () => {
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      linesRef.current = [];
      patternSeriesRef.current = [];
      fittedRef.current = "";
    };
  }, [timeframe, rtl]);

  // Bars refresh in place. Only a genuinely new symbol/timeframe refits the view,
  // so a live poll keeps whatever the operator was looking at.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series || !candles.length) return;
    series.setData(
      candles.map((c) => ({
        time: chartTime(c, timeframe),
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );
    if (fittedRef.current !== resetKey) {
      chartRef.current?.timeScale().fitContent();
      fittedRef.current = resetKey;
    }
  }, [candles, timeframe, resetKey]);

  // Liquidity hierarchy + SMC/ICT POI as price lines: at most one
  // inferred liquidity line above and one below (the nearer pool
  // across timeframes, the parent winning a confluence and naming
  // both), plus one POI zone.  Support/resistance are the same
  // clustered swings these pools derive from, so they are not drawn
  // again as duplicate lines.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    for (const line of linesRef.current) series.removePriceLine(line);
    linesRef.current = [];

    const add = (price: number, color: string, style: LineStyle, title: string) => {
      linesRef.current.push(series.createPriceLine({
        price, color, lineWidth: 1, lineStyle: style, title, axisLabelVisible: true,
      }));
    };

    for (const pool of liquidity) {
      const sources = (pool.source_timeframes ?? [pool.timeframe]).join("+");
      add(pool.price,
        pool.side === "above" ? RESISTANCE : SUPPORT,
        LineStyle.Dotted,
        `${sources} ${pool.side === "above" ? "▲" : "▼"} ${pool.touches}×`);
    }
    if (poi) {
      const label = `${poi.timeframe} ${poi.type === "fvg" ? "FVG" : "OB"}`;
      add(poi.top, POI, LineStyle.Dashed, label);
      add(poi.bottom, POI, LineStyle.Dashed, label);
    }
  }, [liquidity, poi, rtl, timeframe]);

  // Pattern overlays: anchor-to-anchor line series + pivot markers.
  // Coordinates come from the server inference over these candles;
  // broken structures render muted/dotted so state reads at a glance.
  useEffect(() => {
    const chart = chartRef.current;
    const series = seriesRef.current;
    if (!chart || !series) return;
    for (const s of patternSeriesRef.current) chart.removeSeries(s);
    patternSeriesRef.current = [];
    const markers: {
      time: UTCTimestamp | string;
      position: "aboveBar" | "belowBar";
      color: string;
      shape: "circle";
      text: string;
    }[] = [];
    const hasProjectedZone = patterns.some((pattern) => pattern.projection);
    for (const pattern of patterns) {
      const projected = Boolean(pattern.projection);
      const color = pattern.state === "broken"
        ? toneColors.muted
        : projected
          ? "#c9a227"
          : PATTERN_COLOR[pattern.family] ?? toneColors.info;
      // A higher-timeframe pattern is drawn as its zone only on this
      // smaller timeframe; its own lines/points stay on its timeframe.
      for (const line of projected ? [] : pattern.lines) {
        const rawPoints = line.points
          .map((p) => ({
            time: chartTime(
              { time: projected ? Math.max(p.time, candles[0].time) : p.time } as ChartCandle, timeframe),
            value: p.price,
          }))
          .sort((a, b) => String(a.time).localeCompare(String(b.time)));
        const points = rawPoints.filter(
          (point, index) => index === 0 || String(point.time) !== String(rawPoints[index - 1].time));
        if (points.length < 2) continue;
        const lineSeries = chart.addSeries(LineSeries, {
          color,
          lineWidth: 2,
          lineStyle: pattern.state === "forming"
            ? LineStyle.Dashed
            : pattern.state === "broken"
              ? LineStyle.Dotted
              : LineStyle.Solid,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        lineSeries.setData(points);
        patternSeriesRef.current.push(lineSeries);
      }
      // With a higher-timeframe context zone drawn, the focus pattern's
      // own zone boundaries stay hidden -- four horizontal lines across
      // two timeframes read as clutter, not hierarchy.
      const zone = pattern.projection
        ? poi
          ? null
          : { top: pattern.projection.zone_top, bottom: pattern.projection.zone_bottom }
        : hasProjectedZone
          ? null
          : pattern.zone;
      if (zone) {
        for (const price of [zone.top, zone.bottom]) {
          const zoneSeries = chart.addSeries(LineSeries, {
            color,
            lineWidth: 1,
            lineStyle: projected ? LineStyle.Dashed : LineStyle.Dotted,
            priceLineVisible: false,
            lastValueVisible: false,
            crosshairMarkerVisible: false,
          });
          const first = pattern.points[0];
          const lastPoint = pattern.points[pattern.points.length - 1];
          if (first && lastPoint) {
            zoneSeries.setData([
              { time: chartTime({ time: pattern.projection?.visible_start_time ?? first.time } as ChartCandle, timeframe), value: price },
              { time: chartTime({ time: candles[candles.length - 1]?.time ?? lastPoint.time } as ChartCandle, timeframe), value: price },
            ]);
            patternSeriesRef.current.push(zoneSeries);
          } else {
            chart.removeSeries(zoneSeries);
          }
        }
      }
      for (const point of showLabels && !projected ? pattern.points : []) {
        if (!point.label) continue;
        if (point.time < candles[0].time || point.time > candles[candles.length - 1].time) continue;
        markers.push({
          time: chartTime({ time: point.time } as ChartCandle, timeframe),
          position: pattern.direction === "short" ? "aboveBar" : "belowBar",
          color,
          shape: "circle",
          text: projected ? `${pattern.source_timeframe} ${point.label}` : point.label,
        });
      }
    }
    markers.sort((a, b) => String(a.time).localeCompare(String(b.time)));
    createSeriesMarkers(series, markers);
  }, [patterns, candles, timeframe, showLabels, poi]);

  return (
    <div
      ref={hostRef}
      className="market-chart-canvas"
      role="img"
      aria-label={accessibleLabel}
    />
  );
}

// ---------------------------------------------------------------- page

export default function ChartPage({ lang }: { lang: Language }) {
  const rtl = isRtl(lang);
  const t = T[lang];

  const [config, setConfig] = useState<ChartTimeframes | null>(null);
  const [symbol, setSymbol] = useState("XAUUSD");
  const [timeframe, setTimeframe] = useState("M5");
  const [ctx, setCtx] = useState<MarketContext | null>(null);
  const [patterns, setPatterns] = useState<ChartPatterns | null>(null);
  const [layers, setLayers] = useState<ChartLayers>(DEFAULT_CHART_LAYERS);
  const [livePrice, setLivePrice] = useState<ChartLivePrice | null>(null);
  const [candles, setCandles] = useState<ChartCandle[]>([]);
  const [mt5Connected, setMt5Connected] = useState<boolean | null>(null);
  const [cexStatus, setCexStatus] = useState<{
    venue: string;
    mode: string;
    engine_running: boolean;
    engine_cycles: number;
    engine_venue_locked: boolean;
    engine_last_errors: string[];
  } | null>(null);
  const [strategies, setStrategies] = useState<ChartStrategy[]>([]);
  const [events, setEvents] = useState<ChartTimelineEvent[]>([]);
  const [externalEvidence, setExternalEvidence] =
    useState<ChartExternalEvidenceResponse | null>(null);
  const [externalEvidenceSource, setExternalEvidenceSource] =
    useState<"live" | "mock" | "loading">("loading");
  const [externalEvidenceError, setExternalEvidenceError] = useState("");
  const [source, setSource] = useState<"live" | "mock" | "loading">("loading");
  const [prov, setProv] = useState<ChartProvenance | null>(null);
  const [venue, setVenue] = useState<MirrorResponse<VenueCandlesPayload> | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [executionPositions, setExecutionPositions] = useState<
    Array<{
      position_id: string;
      symbol: string;
      direction: string;
      volume: number;
      entry_price: number;
      current_price: number;
      unrealized_pnl: number;
      strategy_id?: string;
    }>
  >([]);

  const applyCex = (cex: ChartContextResponse["cex_status"]) => {
    if (!cex) return;
    setCexStatus({
      venue: cex.venue,
      mode: cex.mode,
      engine_running: Boolean(cex.engine_running ?? false),
      engine_cycles: Number(cex.engine_cycles ?? 0),
      engine_venue_locked: Boolean(cex.engine_venue_locked ?? false),
      engine_last_errors: Array.isArray(cex.engine_last_errors) ? cex.engine_last_errors : [],
    });
  };

  useEffect(() => {
    let cancelled = false;
    api.getChartTimeframes().then((r) => {
      if (cancelled) return;
      setConfig(r.data);
      if (r.data.symbols.length && !r.data.symbols.includes(symbol)) setSymbol(r.data.symbols[0]);
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Strategies change with the symbol, not with the tick, so they are fetched
  // once per symbol rather than on every poll.
  useEffect(() => {
    let cancelled = false;
    api.getChartStrategies(symbol).then((sr) => {
      if (!cancelled) setStrategies(sr.data ?? []);
    });
    return () => {
      cancelled = true;
    };
  }, [symbol]);

  // Live positions are venue truth, not chart inference. They annotate the
  // selected symbol only, with entry/current/P&L; no entry or exit marker is
  // created unless a canonical position exists.
  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    const loadPositions = async () => {
      const er = await api.getExecutionTruth();
      if (cancelled || !er.ok || er.source !== "live") return;
      setExecutionPositions(
        (er.data.positions ?? []).filter((p) => p.symbol === symbol),
      );
    };
    void loadPositions();
    timer = window.setInterval(() => {
      if (!document.hidden) void loadPositions();
    }, CHART_POLL_MS);
    return () => {
      cancelled = true;
      if (timer) window.clearInterval(timer);
    };
  }, [symbol]);

  // Candles + context live on a light poll so the page is a live read rather
  // than a snapshot the operator has to refresh by hand. The first load (or a
  // symbol/timeframe/refresh change) shows the loading state; a poll refreshes
  // silently and never clears good candles over a transient error.
  useEffect(() => {
    let cancelled = false;
    let loading = false;
    let timer: number | undefined;

    const loadContext = async (initial: boolean) => {
      if (cancelled || loading) return;
      loading = true;
      try {
        if (initial) {
          setSource("loading");
          setProv(null);
          setError("");
        }
        const cr = await api.getChartContext(symbol, timeframe, 300);
        if (cancelled) return;
        // Connection/running flags are authority, not decoration. The API's
        // offline fallback carries `connected:false` / `engine_running:false`
        // placeholders; rendering those as "MT5 · off" / "CEX · off" would turn
        // an unknown into a definitive negative nobody observed. Only a live
        // response may set them. An offline first load reads unknown (null),
        // and a failed silent refresh keeps the last live reading while
        // `error`/`provenance` mark the feed stale.
        const statusLive = cr.ok && cr.source === "live";
        if (statusLive) {
          setMt5Connected(cr.data.mt5_status.connected);
          applyCex(cr.data.cex_status);
        } else if (initial) {
          setMt5Connected(null);
          setCexStatus(null);
        }
        const fresh = cr.ok && cr.data.ok;
        if (fresh) {
          setCandles(cr.data.candles);
          setCtx(cr.data.context);
          setPatterns(cr.data.patterns ?? null);
          setLivePrice(cr.data.live_price ?? null);
          setProv(cr.data.provenance ?? null);
          setError("");
          setSource("live");
        } else if (initial) {
          setCandles([]);
          setCtx(null);
          setPatterns(null);
          setLivePrice(null);
          setProv(cr.data.provenance ?? null);
          setError(cr.error || cr.data.error || "no_candles");
          setSource(cr.ok ? "live" : "mock");
        } else {
          // Silent refresh: keep the last good candles, but keep the provenance
          // and error truthful so a stopped feed reads as stale, not live.
          setProv(cr.data.provenance ?? null);
          setError(cr.error || cr.data.error || "no_candles");
        }
        // The timeline is read from the same window as the candles, so it is
        // refreshed on the same cadence and never outlives the bars it describes.
        const er = await api.getChartEvents(symbol, timeframe, 300);
        if (cancelled) return;
        if (er.ok && er.data.ok) {
          setEvents(er.data.events ?? []);
        } else if (initial) {
          setEvents([]);
        }
        // Venue bars (cloud mirror §3.2b): the MT5 bars the device
        // pushed for the selected timeframe. These are the chart's
        // primary source when fresh; the strip states their window.
        const vr = await api.getVenueCandles(symbol, timeframe);
        if (!cancelled && vr.ok && vr.source === "live") {
          setVenue(vr.data);
        }
      } finally {
        loading = false;
      }
    };

    loadContext(true).then(() => {
      if (cancelled) return;
      timer = window.setInterval(() => {
        if (!document.hidden) void loadContext(false);
      }, CHART_POLL_MS);
    });

    const onVisible = () => {
      if (!document.hidden) void loadContext(false);
    };
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, timeframe, attempt]);

  useEffect(() => {
    let cancelled = false;
    let loading = false;
    let routeUnavailable = false;
    const loadEvidence = async (initial: boolean) => {
      if (cancelled || loading) return;
      loading = true;
      if (initial) {
        setExternalEvidenceSource("loading");
        setExternalEvidenceError("");
      }
      try {
        const result = await api.getChartExternalEvidence(symbol, 5);
        if (cancelled) return;
        if (result.ok && result.data.ok) {
          setExternalEvidence(result.data);
          setExternalEvidenceSource(result.source);
          setExternalEvidenceError("");
        } else {
          setExternalEvidence(null);
          setExternalEvidenceSource(result.source);
          const error =
            result.error || result.data.detail || result.data.reason || "unavailable";
          routeUnavailable = error.includes("HTTP 404");
          setExternalEvidenceError(error);
        }
      } finally {
        loading = false;
      }
    };

    void loadEvidence(true);
    const timer = window.setInterval(() => {
      if (!routeUnavailable && !document.hidden) void loadEvidence(false);
    }, EVIDENCE_POLL_MS);
    const onVisible = () => {
      if (!routeUnavailable && !document.hidden) void loadEvidence(false);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [symbol, attempt]);

  const regime = ctx?.regime ?? "";
  const evidenceRouteMissing = externalEvidenceError.includes("HTTP 404");
  const fit = (s: ChartStrategy) => (regime ? (s.by_regime[regime] ?? 0) : 0);
  const indicators = ctx?.technical_indicators;
  const indicatorRows = indicators
    ? [
        {
          label: t.rsi,
          value: indicators.rsi_14 == null
            ? t.insufficientHistory
            : indicators.rsi_14.toFixed(2),
        },
        {
          label: t.macd,
          value: indicators.macd_12_26_9
            ? `${indicators.macd_12_26_9.line.toFixed(5)} / ${indicators.macd_12_26_9.signal.toFixed(5)} / ${indicators.macd_12_26_9.histogram.toFixed(5)}`
            : t.insufficientHistory,
          detail: indicators.macd_12_26_9
            ? `${t.line} / ${t.signal} / ${t.histogram}`
            : undefined,
        },
        {
          label: t.bollinger,
          value: indicators.bollinger_20_2
            ? `${indicators.bollinger_20_2.upper.toFixed(5)} / ${indicators.bollinger_20_2.middle.toFixed(5)} / ${indicators.bollinger_20_2.lower.toFixed(5)}`
            : t.insufficientHistory,
          detail: indicators.bollinger_20_2
            ? `${t.upper} / ${t.middle} / ${t.lower} · ${t.percentB} ${indicators.bollinger_20_2.percent_b?.toFixed(2) ?? "—"} · ${t.bandwidth} ${indicators.bollinger_20_2.bandwidth?.toFixed(4) ?? "—"}`
            : undefined,
        },
        {
          label: t.stochastic,
          value: indicators.stochastic_14_3
            ? `${indicators.stochastic_14_3.percent_k.toFixed(2)} / ${indicators.stochastic_14_3.percent_d.toFixed(2)}`
            : t.insufficientHistory,
          detail: indicators.stochastic_14_3
            ? `${t.percentK} / ${t.percentD}`
            : undefined,
        },
      ]
    : [];

  const STAGE_ORDER: Record<string, number> = {
    validated: 0, candidate: 1, research: 2, paper: 3, production: 4, quarantined: 5,
  };
  const ranked = [...strategies].sort((a, b) => {
    const fa = fit(a), fb = fit(b);
    if ((fa > 0) !== (fb > 0)) return fa > 0 ? -1 : 1;
    if (fa > 0 && fb > 0) return fb - fa;
    return (STAGE_ORDER[a.stage] ?? 9) - (STAGE_ORDER[b.stage] ?? 9);
  });
  const recommended = ranked.find((s) => fit(s) > 0) ?? null;

  // Honest status: the backend already reports where the bars came from and how
  // fresh they are (MarketPlane provenance). "live" must follow that truth, not
  // a 200 response -- a live read of a frozen feed is stale, not live.
  const freshness = prov?.freshness ?? (candles.length ? "fresh" : "missing");
  const provSource = prov?.source ?? null;
  const lastBarTime = candles.length ? candles[candles.length - 1].time : 0;
  const barAgeSec = lastBarTime ? Math.max(0, Math.floor(Date.now() / 1000 - lastBarTime)) : null;
  const freshnessLabel =
    freshness === "fresh" ? t.fresh : freshness === "stale" ? t.stale : t.nodata;
  const freshnessColor =
    freshness === "fresh" ? "#22c55e" : freshness === "stale" ? "#f59e0b" : "#64748b";
  const sourceLabel =
    prov?.primary_source === "mt5_venue" ? t.mt5Venue
    : prov?.fallback_reason ? t.twelveFallback
    : provSource ?? "plane";
  const statusLabel =
    source === "loading" ? t.loading
    : source === "mock" ? t.mock
    : `${sourceLabel} · ${freshnessLabel}${barAgeSec != null ? ` · ${fmtAgo(barAgeSec)}` : ""}`;
  const statusColor =
    source === "loading" ? "#64748b" : source === "mock" ? "#f59e0b" : freshnessColor;

  const scoreColor =
    (ctx?.context_score ?? 0) >= 70 ? "#22c55e"
    : (ctx?.context_score ?? 0) >= 45 ? "#f59e0b"
    : "#f87171";

  const pd = ctx?.premium_discount ?? 0;
  const pdPct = Math.round(pd * 100);
  const pdTone = pd >= 0.3 ? "#f87171" : pd <= -0.3 ? "#22c55e" : "#64748b";

  const visibleCandles = candles.slice(-CHART_VISIBLE_CANDLES);
  const drawnPatterns = selectDrawnPatterns(
    patterns?.patterns ?? [], layers, visibleCandles[0]?.time ?? 0);
  const hiddenPatternCount = Math.max(
    0, (patterns?.patterns.length ?? 0) - drawnPatterns.length);
  const layerToggles: { key: keyof ChartLayers; label: string }[] = [
    { key: "levels", label: t.layerLevels },
    { key: "current", label: t.layerCurrent },
    { key: "higher", label: t.layerHigher },
    { key: "harmonic", label: t.layerHarmonic },
    { key: "labels", label: t.layerLabels },
    { key: "poi", label: t.layerPoi },
    { key: "broken", label: t.layerBroken },
  ];

  const trendRow = (label: string, v: string) => (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
      <span style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{label}</span>
      <StateChip label={TREND_LABEL[v]?.[rtl ? 1 : 0] ?? v} color={TREND_COLOR[v] ?? "#64748b"} />
    </div>
  );

  return (
    <div>
      <PageHeader
        title={t.title}
        subtitle={t.sub}
        lang={lang}
        actions={
          <>
            <StateChip label={statusLabel} color={statusColor} />
            <StateChip
              label={mt5Connected === null ? "MT5 …" : mt5Connected ? `MT5 · ${t.on}` : `MT5 · ${t.off}`}
              color={mt5Connected === null ? "#64748b" : mt5Connected ? "#22c55e" : "#f87171"}
            />
            {cexStatus ? (
              <StateChip
                label={`CEX · ${cexStatus.venue} · ${cexStatus.mode}${cexStatus.engine_running ? ` · RUN ${cexStatus.engine_cycles}cyc` : " · off"}`}
                color={cexStatus.mode === "live" ? "#22c55e" : cexStatus.mode === "testnet" ? "#f59e0b" : "#3b82f6"}
              />
            ) : null}
          </>
        }
      />

      {/* controls */}
      <Card style={{ marginBottom: "1rem", padding: "0.7rem 1rem" }}>
        <div style={{ display: "flex", gap: "1rem", alignItems: "center", flexWrap: "wrap" }}>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <span style={{ fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{t.symbol}</span>
            <select
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              style={selectStyle(rtl, ff(lang))}
            >
              {config?.symbols.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </div>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <span style={{ fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>{t.timeframe}</span>
            <select
              value={timeframe}
              onChange={(e) => setTimeframe(e.target.value)}
              style={selectStyle(rtl, ff(lang))}
            >
              {config?.timeframes.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </div>
          <button onClick={() => setAttempt((a) => a + 1)} style={refreshStyle}>
            ↻ {t.refresh}
          </button>
        </div>
        <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap", marginTop: 8 }}>
          <span style={{ fontSize: "0.7rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.layers}</span>
          {layerToggles.map(({ key, label }) => (
            <button
              key={key}
              aria-pressed={layers[key]}
              onClick={() => setLayers((prev) => ({ ...prev, [key]: !prev[key] }))}
              style={{
                ...refreshStyle,
                opacity: layers[key] ? 1 : 0.45,
                borderColor: layers[key] ? "#c9a227" : "var(--border)",
              }}
            >
              {label}
            </button>
          ))}
          <span style={{ fontSize: "0.68rem", fontFamily: ff(lang), color: "var(--muted-foreground)" }}>{t.cleanDefault}</span>
        </div>
      </Card>

      {!candles.length ? (
        <Card>
          <EmptyState title={t.noCandlesTitle} hint={error || t.noCandlesHint} />
        </Card>
      ) : (
        <>
        <div className="market-chart-layout">
          {/* chart */}
          <Card style={{ padding: "0.5rem 0.5rem 0.25rem" }}>
            {ctx && (
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", padding: "0.35rem 0.6rem", borderBottom: "1px solid var(--border)", marginBottom: 6 }}>
                <StateChip label={`${t.regime}: ${ctx.regime}`} color="#f59e0b" />
                <StateChip label={`ATR ${ctx.atr.toFixed(4)}`} color="#3b82f6" />
                <StateChip label={`${t.premium} ${pdPct >= 0 ? "+" : ""}${pdPct}%`} color={pdTone} />
                <StateChip label={`${t.compression} ${Math.round(ctx.compression * 100)}%`} color={ctx.compression >= 0.6 ? "#a78bfa" : "#64748b"} />
                {prov && (
                  <StateChip
                    label={`${sourceLabel} · ${prov.bars ?? candles.length} ${t.barsUnit}${prov.fallback_reason ? ` · ${prov.fallback_reason}` : ""}`}
                    color={freshnessColor}
                  />
                )}
                {livePrice && (
                  <StateChip
                    label={`${t.lastPrice} ${livePrice.price} · ${fmtAgo(Math.floor(livePrice.age_seconds))}`}
                    color={freshnessColor}
                  />
                )}
                {patterns && (
                  <StateChip
                    label={patterns.candlestick.patterns.length
                      ? `${t.candlePattern}: ${patterns.candlestick.patterns.map((p) => PATTERN_LABEL[p.kind]?.[rtl ? 1 : 0] ?? p.kind).join(" · ")}`
                      : t.noCandlePattern}
                    color={toneColors.info}
                  />
                )}
              </div>
            )}
            {/* venue bars — the device's MT5 window, never mixed with the plane */}
            {venue && (
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", padding: "0.35rem 0.6rem", borderBottom: "1px solid var(--border)", marginBottom: 6 }}>
                <span style={{ fontSize: "0.7rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
                  mt5-venue · {venue.payload ? `${venue.payload.bars.length} bars · last ${venue.payload.last_close ?? "—"}` : "—"}
                </span>
                <ProvenanceChip state={venue.state} provenance={venue.provenance} lang={lang} />
              </div>
            )}
            <ChartCanvas
              candles={visibleCandles}
              liquidity={layers.levels ? ctx?.smc_hierarchy?.drawn_liquidity ?? [] : []}
              poi={layers.poi ? ctx?.smc_hierarchy?.drawn_poi ?? null : null}
              patterns={drawnPatterns}
              showLabels={layers.labels}
              timeframe={timeframe}
              rtl={rtl}
              resetKey={`${symbol}|${timeframe}`}
            />
            {ctx && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 6, padding: "0.35rem 0.6rem", borderTop: "1px solid var(--border)", textAlign: "center", justifyContent: rtl ? "right" : "left" }}>
                <ZoneLegend color={RESISTANCE} label={t.bb} />
                <ZoneLegend color={SUPPORT} label={t.sb} />
                {layers.poi && ctx.smc_hierarchy?.drawn_poi && <ZoneLegend color={POI} label={`${ctx.smc_hierarchy.drawn_poi.timeframe} ${t.poi}`} />}
                <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{t.inferredNote}</span>
              </div>
            )}
            <div style={{ padding: "0.35rem 0.6rem", borderTop: "1px solid var(--border)" }}>
              <div style={{ fontSize: "0.72rem", fontWeight: 600, fontFamily: ff(lang) }}>{t.patterns}</div>
              <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang), margin: "2px 0 6px" }}>{t.patternsNote}</div>
              {drawnPatterns.length ? (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  {drawnPatterns.map((pattern, i) => (
                    <StateChip
                      key={`${pattern.kind}-${i}`}
                      label={`${pattern.source_timeframe ?? timeframe} ${PATTERN_LABEL[pattern.kind]?.[rtl ? 1 : 0] ?? pattern.kind} · ${t[pattern.state]}${pattern.projection ? ` · ${pattern.projection.zone_bottom}–${pattern.projection.zone_top} · ${pattern.projection.price_relation === "inside_zone" ? t.insideZone : pattern.projection.price_relation === "above_zone" ? t.aboveZone : t.belowZone}` : ""}`}
                      color={pattern.state === "broken" ? toneColors.muted : pattern.projection ? "#c9a227" : PATTERN_COLOR[pattern.family] ?? toneColors.info}
                    />
                  ))}
                </div>
              ) : (
                <div style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>{t.noPatterns}</div>
              )}
              {hiddenPatternCount > 0 && (
                <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginTop: 4 }}>
                  {hiddenPatternCount} {t.hiddenPatterns}
                </div>
              )}
            </div>
          </Card>

          {/* right rail */}
          <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            {executionPositions.length > 0 && (
              <Card>
                <SectionLabel lang={lang}>
                  {rtl ? "المراكز الحية" : "Live positions"}
                </SectionLabel>
                <div style={{ display: "grid", gap: 8, marginTop: 8 }}>
                  {executionPositions.map((position) => (
                    <div
                      key={position.position_id}
                      style={{
                        display: "grid",
                        gridTemplateColumns: "repeat(2, minmax(0, 1fr))",
                        gap: 6,
                        fontSize: "0.72rem",
                        fontFamily: "var(--font-mono)",
                        color: "var(--muted-foreground)",
                      }}
                    >
                      <span>{rtl ? "اتجاه" : "Direction"}: {position.direction}</span>
                      <span>{rtl ? "حجم" : "Volume"}: {position.volume}</span>
                      <span>{rtl ? "دخول" : "Entry"}: {position.entry_price.toFixed(5)}</span>
                      <span>{rtl ? "السعر الحالي" : "Current"}: {position.current_price.toFixed(5)}</span>
                      <span>{rtl ? "P&L غير المحقق" : "Unrealized P&L"}: {position.unrealized_pnl.toFixed(2)}</span>
                      <span>{rtl ? "الاستراتيجية" : "Strategy"}: {position.strategy_id ?? "—"}</span>
                    </div>
                  ))}
                </div>
              </Card>
            )}
            {ctx && (
              <>
                <Card style={{ display: "flex", gap: 14, alignItems: "center" }}>
                  <ProgressRing value={ctx.context_score} size={72} color={scoreColor} />
                  <div style={{ flex: 1 }}>
                    <SectionLabel lang={lang}>{t.score}</SectionLabel>
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "3px 10px", fontSize: "0.68rem" }}>
                      {Object.entries(ctx.score_breakdown)
                        .filter(([k]) => k !== "total")
                        .map(([k, v]) => (
                          <div key={k} style={{ display: "flex", justifyContent: "space-between", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                            <span>{k}</span>
                            <span style={{ color: v >= 8 ? "#22c55e" : "#f87171" }}>{v}</span>
                          </div>
                        ))}
                    </div>
                  </div>
                </Card>

                <Card>
                  <SectionLabel lang={lang}>{t.trends} · {ctx.regime}</SectionLabel>
                  <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                    {trendRow(t.macro, ctx.macro_trend)}
                    {trendRow(t.intermediate, ctx.intermediate_trend)}
                    {trendRow(t.micro, ctx.micro_trend)}
                  </div>
                  <DividerLine />
                  <div style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang), lineHeight: 1.6 }}>
                    <div><b style={{ color: "var(--foreground)" }}>{t.structure}: </b>{ctx.internal_structure}</div>
                    <div style={{ marginTop: 4 }}><b style={{ color: "var(--foreground)" }}>{t.structureExt}: </b>{ctx.external_structure}</div>
                  </div>
                </Card>

                <Card>
                  <SectionLabel lang={lang}>{t.indicators}</SectionLabel>
                  <div
                    style={{
                      fontSize: "0.7rem",
                      color: "var(--muted-foreground)",
                      fontFamily: ff(lang),
                      marginBottom: 8,
                    }}
                  >
                    {t.indicatorsSub}
                  </div>
                  {!indicators ? (
                    <EmptyState title={t.indicatorUnavailable} />
                  ) : (
                    <dl style={{ display: "grid", gap: 8, margin: 0 }}>
                      {indicatorRows.map((row) => (
                        <div
                          key={row.label}
                          style={{
                            display: "grid",
                            gridTemplateColumns: "minmax(92px, 0.55fr) minmax(0, 1.45fr)",
                            gap: 8,
                            alignItems: "start",
                          }}
                        >
                          <dt style={{ fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                            {row.label}
                          </dt>
                          <dd style={{ margin: 0, minWidth: 0, overflowWrap: "anywhere", textAlign: rtl ? "left" : "right" }}>
                            <bdi
                              dir={rtl && row.value === t.insufficientHistory ? "rtl" : "ltr"}
                              style={{
                                fontSize: "0.7rem",
                                color: "var(--foreground)",
                                fontFamily: "var(--font-mono)",
                              }}
                            >
                              {row.value}
                            </bdi>
                            {row.detail && (
                              <div
                                dir={rtl ? "rtl" : "ltr"}
                                style={{
                                  marginTop: 3,
                                  fontSize: "0.64rem",
                                  color: "var(--muted-foreground)",
                                  fontFamily: ff(lang),
                                }}
                              >
                                {row.detail}
                              </div>
                            )}
                          </dd>
                        </div>
                      ))}
                    </dl>
                  )}
                  {indicators?.as_of != null && (
                    <div
                      dir="ltr"
                      style={{
                        marginTop: 8,
                        fontSize: "0.62rem",
                        color: "var(--muted-foreground)",
                        fontFamily: "var(--font-mono)",
                        textAlign: rtl ? "left" : "right",
                      }}
                    >
                      {new Date(indicators.as_of * 1000).toISOString()}
                    </div>
                  )}
                </Card>

                <Card>
                  <SectionLabel lang={lang}>{t.liq}</SectionLabel>
                  <div style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginBottom: 6 }}>{t.poiSource} {t.inferredNote}</div>
                  {ctx.smc_hierarchy ? (
                    <div style={{ display: "flex", flexDirection: "column", gap: 6, fontSize: "0.72rem" }}>
                      {[ctx.smc_hierarchy.higher, ctx.smc_hierarchy.current]
                        .filter(Boolean)
                        .map((landmarks) => (
                          <div key={landmarks!.timeframe} style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                            <span style={{ fontFamily: "var(--font-mono)", color: "#c9a227" }}>{landmarks!.timeframe}</span>
                            {landmarks!.liquidity_above && (
                              <div style={{ display: "flex", justifyContent: "space-between" }}>
                                <span style={{ color: BUY_LIQ }}>▲ {t.bb}</span>
                                <span style={{ fontFamily: "var(--font-mono)" }}>{landmarks!.liquidity_above.price.toFixed(3)} · {landmarks!.liquidity_above.touches}×</span>
                              </div>
                            )}
                            {landmarks!.liquidity_below && (
                              <div style={{ display: "flex", justifyContent: "space-between" }}>
                                <span style={{ color: SELL_LIQ }}>▼ {t.sb}</span>
                                <span style={{ fontFamily: "var(--font-mono)" }}>{landmarks!.liquidity_below.price.toFixed(3)} · {landmarks!.liquidity_below.touches}×</span>
                              </div>
                            )}
                            {landmarks!.poi && (
                              <div style={{ display: "flex", justifyContent: "space-between" }}>
                                <span style={{ color: POI }}>{landmarks!.poi.type === "fvg" ? "FVG" : "OB"} · {landmarks!.poi.side}</span>
                                <span style={{ fontFamily: "var(--font-mono)" }}>{landmarks!.poi.bottom.toFixed(3)}–{landmarks!.poi.top.toFixed(3)}</span>
                              </div>
                            )}
                          </div>
                        ))}
                      {ctx.smc_hierarchy.interaction && (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 2 }}>
                          <StateChip
                            label={ctx.smc_hierarchy.interaction.trend_alignment === "aligned" ? t.aligned : ctx.smc_hierarchy.interaction.trend_alignment === "counter" ? t.counter : t.neutralAlign}
                            color={ctx.smc_hierarchy.interaction.trend_alignment === "aligned" ? "#22c55e" : ctx.smc_hierarchy.interaction.trend_alignment === "counter" ? "#f87171" : "#64748b"}
                          />
                          {ctx.smc_hierarchy.interaction.poi_relation === "nested" && <StateChip label={t.nestedPoi} color="#c9a227" />}
                          {ctx.smc_hierarchy.interaction.poi_relation === "overlapping" && <StateChip label={t.overlappingPoi} color="#f59e0b" />}
                          {ctx.smc_hierarchy.interaction.poi_relation === "separate" && <StateChip label={t.separatePoi} color="#64748b" />}
                          {Object.values(ctx.smc_hierarchy.interaction.liquidity_confluence).includes("confluent")
                            ? <StateChip label={t.confluent} color="#c9a227" />
                            : <StateChip label={t.separateLiq} color="#64748b" />}
                        </div>
                      )}
                      {(ctx.smc_hierarchy.hidden_liquidity_count + ctx.smc_hierarchy.hidden_poi_count) > 0 && (
                        <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                          {ctx.smc_hierarchy.hidden_liquidity_count + ctx.smc_hierarchy.hidden_poi_count} {t.hiddenLandmarks}
                        </span>
                      )}
                    </div>
                  ) : (
                    <span style={{ fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>—</span>
                  )}
                </Card>

                <Card>
                  <SectionLabel lang={lang}>{t.story}</SectionLabel>
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    {ctx.market_story.filter((s) => !["support", "resistance", "liquidity_buy", "liquidity_sell", "poi"].includes(s.id)).map((s) => (
                      <div
                        key={s.id}
                        style={{
                          fontSize: "0.74rem",
                          lineHeight: 1.55,
                          color: "var(--foreground)",
                          fontFamily: ff(lang),
                          padding: "7px 9px",
                          background: "var(--muted)",
                          borderRadius: 6,
                        }}
                      >
                        {rtl ? s.ar : s.en}
                      </div>
                    ))}
                  </div>
                </Card>
              </>
            )}
          </div>
        </div>
        <MarketFlow events={events} lang={lang} timeframe={timeframe} />
        </>
      )}

      <Card style={{ marginTop: "1rem", padding: "0.85rem 1rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, flexWrap: "wrap", marginBottom: 10 }}>
          <div>
            <SectionLabel lang={lang}>{t.externalEvidence}</SectionLabel>
            <div style={{ fontSize: "0.72rem", lineHeight: 1.5, color: "var(--muted-foreground)", fontFamily: ff(lang), maxWidth: 720 }}>
              {t.externalEvidenceSub}
            </div>
          </div>
          <StateChip label={t.readOnlyEvidence} color={toneColors.info} />
        </div>
        {externalEvidenceSource === "loading" ? (
          <LoadingState label={t.loadingEvidence} lang={lang} />
        ) : externalEvidenceError ? (
          <ErrorState
            title={evidenceRouteMissing ? t.evidenceRouteUnavailable : t.evidenceError}
            hint={evidenceRouteMissing
              ? t.evidenceRouteUnavailableHint
              : `${t.evidenceErrorHint} (${externalEvidenceError})`}
            lang={lang}
          />
        ) : !externalEvidence?.macro_events.length &&
          !externalEvidence?.sentiment_snapshots.length ? (
          <EmptyState
            title={t.noExternalEvidence}
            hint={t.noExternalEvidenceHint}
            lang={lang}
          />
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 280px), 1fr))", gap: "1rem" }}>
            <EvidenceGroup
              rows={externalEvidence.macro_events}
              title={t.macroEvidence}
              empty={t.noSourceEvidence}
              received={t.evidenceReceived}
              marketLabel={t.evidenceMarket}
              recordLabel={t.evidenceRecord}
              lang={lang}
            />
            <EvidenceGroup
              rows={externalEvidence.sentiment_snapshots}
              title={t.sentimentEvidence}
              empty={t.noSourceEvidence}
              received={t.evidenceReceived}
              marketLabel={t.evidenceMarket}
              recordLabel={t.evidenceRecord}
              lang={lang}
            />
          </div>
        )}
      </Card>

      {/* strategy selection */}
      <div style={{ marginTop: "1.5rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: 6, marginBottom: "0.75rem" }}>
          <div>
            <SectionLabel lang={lang}>{t.strategy}</SectionLabel>
            <div style={{ fontSize: "0.78rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
              {t.strategySub} <StateChip label={regime || "—"} color="#f59e0b" />
            </div>
          </div>
        </div>
        {!ranked.length ? (
          <Card><EmptyState title={t.noStrategy} /></Card>
        ) : (
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(240px, 1fr))", gap: "0.75rem" }}>
            {ranked.map((s) => {
              const f = fit(s);
              const isFit = f > 0;
              const isRec = recommended?.strategy_id === s.strategy_id;
              return (
                <Card
                  key={s.strategy_id}
                  style={{
                    padding: "0.8rem 1rem",
                    borderColor: isFit ? "rgba(34,197,94,0.45)" : "var(--border)",
                    background: isFit ? "rgba(34,197,94,0.04)" : "var(--card)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8, marginBottom: 6 }}>
                    <span style={{ fontSize: "0.82rem", fontWeight: 600, fontFamily: ff(lang) }}>
                      {s.family.replace(/_/g, " ")}
                    </span>
                    <div style={{ display: "flex", gap: 5, flexWrap: "wrap", justifyContent: "flex-end" }}>
                      {isRec && (
                        <StateChip label={rtl ? "★ توصية" : "★ pick"}
                                   color="#a78bfa" />
                      )}
                      <StateChip label={s.stage} color={s.passed ? "#22c55e" : "#f59e0b"} />
                    </div>
                  </div>
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.7rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                    <span>{s.strategy_id}</span>
                    <span>EV {s.ev >= 0 ? "+" : ""}{s.ev}R · {s.trades} {t.trades}</span>
                  </div>
                  <DividerLine />
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "0.7rem" }}>
                    <span style={{ color: isFit ? "#22c55e" : "var(--muted-foreground)", fontFamily: ff(lang) }}>
                      {t.fit}
                    </span>
                    <StateChip
                      label={isFit ? `${f.toFixed(2)}R` : binnedRegime(s)}
                      color={isFit ? "#22c55e" : "#64748b"}
                    />
                  </div>
                </Card>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function binnedRegime(s: ChartStrategy): string {
  const keys = Object.keys(s.by_regime);
  return keys[keys.length - 1] ?? "—";
}

function EvidenceGroup({
  rows,
  title,
  empty,
  received,
  marketLabel,
  recordLabel,
  lang,
}: {
  rows: EvidenceRow[];
  title: string;
  empty: string;
  received: string;
  marketLabel: string;
  recordLabel: string;
  lang: Language;
}) {
  const rtl = isRtl(lang);
  return (
    <section style={{ minWidth: 0 }}>
      <h3 style={{ margin: 0, paddingBlockEnd: 6, fontSize: "0.78rem", fontWeight: 600, fontFamily: ff(lang), color: "var(--foreground)" }}>
        {title}
      </h3>
      {!rows.length ? (
        <div style={{ paddingBlock: 8, fontSize: "0.72rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
          {empty}
        </div>
      ) : (
        <div>
          {rows.map((row, index) => {
            const heading = row.headline?.trim() || row.topic?.trim() || row.evidence_id;
            return (
              <article
                key={row.evidence_id}
                style={{
                  minWidth: 0,
                  paddingBlock: "0.65rem",
                  borderBlockStart: index ? "1px solid var(--border)" : undefined,
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 8 }}>
                  <div style={{ minWidth: 0, overflowWrap: "anywhere", fontSize: "0.74rem", lineHeight: 1.5, fontFamily: ff(lang), color: "var(--foreground)" }}>
                    {heading}
                  </div>
                  <StateChip label={row.source_kind} color={toneColors.muted} />
                </div>
                {row.note?.trim() && (
                  <p dir={rtl ? "rtl" : "ltr"} style={{ marginBlock: 6, fontSize: "0.7rem", lineHeight: 1.55, overflowWrap: "anywhere", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
                    {row.note}
                  </p>
                )}
                {row.source_uri?.trim() && (
                  <div dir="ltr" style={{ marginBlock: 4, fontSize: "0.64rem", overflowWrap: "anywhere", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                    {row.source_uri}
                  </div>
                )}
                <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "4px 12px", marginBlockStart: 6, fontSize: "0.62rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
                  {row.markets?.length ? (
                    <span>
                      {marketLabel}:{" "}
                      {row.markets.map((market) => (
                        <bdi key={market} dir="ltr" style={{ marginInlineEnd: 5 }}>{market}</bdi>
                      ))}
                    </span>
                  ) : null}
                  <span>{received}: <bdi dir="ltr">{row.created_at}</bdi></span>
                  <span>{recordLabel}: <bdi dir="ltr">{row.evidence_id}</bdi></span>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

// Read-only chronological narration of the candle window. The events are
// computed server-side from the same plane window the chart drew; this view
// only renders them — it is not a second place where decisions are made.
function MarketFlow({
  events,
  lang,
  timeframe,
}: {
  events: ChartTimelineEvent[];
  lang: Language;
  timeframe: string;
}) {
  const rtl = isRtl(lang);
  const t = T[lang];
  const EV_LABEL: Record<ChartTimelineEvent["type"], string> = {
    sweep: t.evSweep,
    displacement: t.evDisplacement,
    fvg: t.evFvg,
    retrace: t.evRetrace,
  };
  const VISIBLE = 14;
  const shown = [...events].reverse().slice(0, VISIBLE); // newest first
  const hidden = events.length - shown.length;

  return (
    <Card style={{ marginTop: "1rem", padding: "0.7rem 1rem" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", flexWrap: "wrap", gap: 6 }}>
        <SectionLabel lang={lang}>{t.flow}</SectionLabel>
        <span style={{ fontSize: "0.68rem", color: "var(--muted-foreground)", fontFamily: "var(--font-mono)" }}>
          {events.length} {t.eventsUnit}
        </span>
      </div>
      <div style={{ fontSize: "0.74rem", color: "var(--muted-foreground)", fontFamily: ff(lang), marginBottom: 8 }}>
        {t.flowSub}
      </div>
      {!shown.length ? (
        <div style={{ fontSize: "0.76rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
          {t.noEvents}
        </div>
      ) : (
        <div style={{ display: "flex", flexDirection: "column", gap: 5 }}>
          {shown.map((e) => {
            const color = EVENT_COLOR[e.type];
            const arrow = e.side === "buy" ? "▲" : e.side === "sell" ? "▼" : "•";
            const sideColor = e.side === "buy" ? "#22c55e" : e.side === "sell" ? "#f87171" : "#64748b";
            return (
              <div
                key={e.id}
                style={{
                  display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap",
                  padding: "5px 8px", background: "var(--muted)", borderRadius: 6,
                }}
              >
                <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.68rem", color: "var(--muted-foreground)", minWidth: 54 }}>
                  {fmtEventTime(e.time, timeframe)}
                </span>
                <span style={{ fontSize: "0.66rem", fontFamily: ff(lang), color, border: `1px solid ${color}55`, background: `${color}18`, borderRadius: 4, padding: "1px 6px", whiteSpace: "nowrap" }}>
                  {EV_LABEL[e.type]}
                </span>
                <span style={{ color: sideColor, fontFamily: "var(--font-mono)", fontSize: "0.72rem" }}>{arrow}</span>
                <span style={{ fontFamily: "var(--font-mono)", fontSize: "0.72rem", color: "var(--foreground)", minWidth: 66 }}>
                  {e.price.toFixed(3)}
                </span>
                <span style={{ flex: 1, minWidth: 160, fontSize: "0.72rem", fontFamily: ff(lang), color: "var(--foreground)" }}>
                  {rtl ? e.text_ar : e.text_en}
                </span>
              </div>
            );
          })}
          {hidden > 0 && (
            <span style={{ fontSize: "0.66rem", color: "var(--muted-foreground)", fontFamily: ff(lang) }}>
              +{hidden} {t.moreEvents}
            </span>
          )}
        </div>
      )}
    </Card>
  );
}

function fmtEventTime(ts: number, timeframe: string): string {
  const d = new Date(ts * 1000);
  if (timeframe.startsWith("D")) return d.toISOString().slice(0, 10);
  const hh = String(d.getHours()).padStart(2, "0");
  const mm = String(d.getMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

function fmtAgo(sec: number): string {
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.floor(sec / 60)}m`;
  if (sec < 86400) return `${Math.floor(sec / 3600)}h`;
  return `${Math.floor(sec / 86400)}d`;
}

function ZoneLegend({ color, label }: { color: string; label: string }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 5, fontSize: "0.68rem", fontFamily: "var(--font-mono)", color: "var(--muted-foreground)" }}>
      <span style={{ width: 10, height: 0, borderTop: `2px solid ${color}` }} />
      {label}
    </span>
  );
}

function DividerLine() {
  return <div style={{ height: 1, background: "var(--border)", margin: "0.6rem 0" }} />;
}

const selectStyle = (rtl: boolean, font: string): React.CSSProperties => ({
  padding: "5px 10px",
  background: "var(--muted)",
  border: "1px solid var(--border)",
  borderRadius: 5,
  color: "var(--foreground)",
  fontSize: "0.8rem",
  fontFamily: font,
  direction: rtl ? "rtl" : "ltr",
  outline: "none",
  cursor: "pointer",
});

const refreshStyle: React.CSSProperties = {
  padding: "5px 12px",
  background: "rgba(245,158,11,0.1)",
  border: "1px solid rgba(245,158,11,0.25)",
  borderRadius: 5,
  color: "#f59e0b",
  fontSize: "0.75rem",
  fontFamily: "var(--font-mono)",
  cursor: "pointer",
};
