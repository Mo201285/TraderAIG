// The alert's own window chart (chart-alerts design §1/§2, step (d)).
//
// Candlesticks from the alert's STORED evaluation window (venue bars, the
// alert's symbol and timeframe) — never from the Twelve Data plane chart.
// The alert lives and is measured on its window chart only; drawing its
// lines on the plane chart would measure it on candles its recommendation
// was never built on. Price lines come from `alertChartLines` (entry
// range as two dashed neutral lines, SL solid red, TP1 dashed green, TP2
// solid green); markers mark the signal bar and, when the outcome says
// so, the entry and exit bars — no entry/exit marker unless entry
// actually happened on the candles.
//
// Read-only display: this component never orders, never settles, never
// recomputes. It follows the ChartPage ChartCanvas pattern — the chart is
// built once per (timeframe, rtl) and bars refresh in place, so a live
// poll never resets the operator's zoom and scroll.

import { useEffect, useRef } from "react";
import {
  CandlestickSeries,
  ColorType,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import type { AlertWindowBar } from "../types";
import type { ChartLine } from "../lib/alertDisplay";

const ENTRY_LINE_COLOR = "#64748b";
const STOP_LINE_COLOR = "#ef4444";
const TARGET_LINE_COLOR = "#22c55e";
const SIGNAL_MARKER_COLOR = "#c9a227";

const LINE_COLOR: Record<ChartLine["kind"], string> = {
  entry_low: ENTRY_LINE_COLOR,
  entry_high: ENTRY_LINE_COLOR,
  stop_loss: STOP_LINE_COLOR,
  take_profit_1: TARGET_LINE_COLOR,
  take_profit_2: TARGET_LINE_COLOR,
};

const LINE_STYLE: Record<ChartLine["style"], LineStyle> = {
  dashed: LineStyle.Dashed,
  solid: LineStyle.Solid,
};

export default function AlertWindowChart({
  bars,
  lines,
  markers,
  timeframe,
  rtl,
  resetKey,
}: {
  bars: AlertWindowBar[];
  lines: ChartLine[];
  markers: SeriesMarker<UTCTimestamp>[];
  timeframe: string;
  rtl: boolean;
  resetKey: string;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const linesRef = useRef<IPriceLine[]>([]);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const fittedRef = useRef<string>("");

  const accessibleLabel = rtl
    ? `مخطط شموع نافذة التنبيه؛ ${bars.length} شمعة على إطار ${timeframe}.`
    : `Alert window candlestick chart; ${bars.length} bars on ${timeframe}.`;

  // The chart itself is built once per (timeframe, rtl). A live refresh
  // must not tear it down: recreating the chart on every poll would reset
  // the operator's zoom and scroll every few seconds.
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
      upColor: "#22c55e",
      downColor: "#ef4444",
      wickUpColor: "#22c55e",
      wickDownColor: "#ef4444",
      borderVisible: false,
    });

    chartRef.current = chart;
    seriesRef.current = series;
    linesRef.current = [];
    fittedRef.current = "";

    return () => {
      markersRef.current?.detach();
      markersRef.current = null;
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      linesRef.current = [];
      fittedRef.current = "";
    };
  }, [timeframe, rtl]);

  // Bars refresh in place. Only a genuinely new alert refits the view.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series || !bars.length) return;
    series.setData(
      bars.map((b) => ({
        time: (timeframe.startsWith("D")
          ? new Date(b.time * 1000).toISOString().slice(0, 10)
          : b.time) as UTCTimestamp,
        open: b.open,
        high: b.high,
        low: b.low,
        close: b.close,
      })),
    );
    if (fittedRef.current !== resetKey) {
      chartRef.current?.timeScale().fitContent();
      fittedRef.current = resetKey;
    }
  }, [bars, timeframe, resetKey]);

  // Alert price lines on the same series: removed then re-added so a
  // refresh can move a level without leaving the old one behind.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    for (const line of linesRef.current) series.removePriceLine(line);
    linesRef.current = [];
    for (const line of lines) {
      linesRef.current.push(
        series.createPriceLine({
          price: line.price,
          color: LINE_COLOR[line.kind],
          lineWidth: 1,
          lineStyle: LINE_STYLE[line.style],
          title: line.title,
          axisLabelVisible: true,
        }),
      );
    }
  }, [lines, rtl, timeframe]);

  // Signal/entry/exit markers. A marker is shown only for a bar the
  // record actually names — no entry or exit marker unless entry
  // happened on the candles. In lightweight-charts v5 markers are a
  // plugin, not a series method: createSeriesMarkers attaches it once,
  // setMarkers refreshes it, detach removes it with the chart.
  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    if (!markersRef.current) {
      markersRef.current = createSeriesMarkers(series, markers);
    } else {
      markersRef.current.setMarkers(markers);
    }
  }, [markers]);

  if (!bars.length) {
    return (
      <div
        className="market-chart-canvas"
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          color: "var(--muted-foreground)",
          fontSize: "0.75rem",
          fontFamily: rtl ? "var(--font-arabic)" : "var(--font-body)",
        }}
        role="img"
        aria-label={accessibleLabel}
      >
        {rtl ? "لا توجد شموع في النافذة" : "No bars in the window"}
      </div>
    );
  }

  return (
    <div
      ref={hostRef}
      className="market-chart-canvas"
      role="img"
      aria-label={accessibleLabel}
    />
  );
}

export { SIGNAL_MARKER_COLOR };
