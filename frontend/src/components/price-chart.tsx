"use client";

import { useEffect, useRef } from "react";

export type ChartCandle = {
  t: number; // UTC seconds
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
  ema20: number | null;
  ema50: number | null;
  ema200: number | null;
};

export type ChartLevels = { support: number | null; resistance: number | null; invalidation: number | null };

const COLORS = {
  up: "#3fb27f",
  down: "#e5534b",
  grid: "#161a23",
  text: "#7b8499",
  border: "#222836",
  ema20: "#e9c25a",
  ema50: "#5b9cf0",
  ema200: "#b07cf0",
  support: "#3fb27f",
  resistance: "#e3a33b",
  invalidation: "#e5534b",
};

export const EMA_LEGEND = [
  { key: "ema20", label: "EMA 20", color: COLORS.ema20 },
  { key: "ema50", label: "EMA 50", color: COLORS.ema50 },
  { key: "ema200", label: "EMA 200", color: COLORS.ema200 },
] as const;

const athensParts = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Europe/Athens",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** The chart library draws UTC; shift each time so the axis reads Europe/Athens time. */
function toAthens(utcSeconds: number): number {
  const p = Object.fromEntries(athensParts.formatToParts(new Date(utcSeconds * 1000)).map((x) => [x.type, x.value]));
  return Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute) / 1000;
}

const priceFmt = (v: number) =>
  new Intl.NumberFormat("el-GR", Math.abs(v) >= 1 ? { maximumFractionDigits: 2, minimumFractionDigits: 2 } : { maximumSignificantDigits: 4 }).format(v) + " €";

export function PriceChart({ candles, levels, height = 420 }: { candles: ChartCandle[]; levels?: ChartLevels; height?: number }) {
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = box.current;
    if (!el || candles.length === 0) return;
    let disposed = false;
    let cleanup = () => {};

    void import("lightweight-charts").then((lc) => {
      if (disposed) return;
      const chart = lc.createChart(el, {
        height,
        autoSize: true,
        layout: { background: { color: "transparent" }, textColor: COLORS.text, fontSize: 11, attributionLogo: false },
        grid: { vertLines: { color: COLORS.grid }, horzLines: { color: COLORS.grid } },
        rightPriceScale: { borderColor: COLORS.border },
        timeScale: { borderColor: COLORS.border, timeVisible: true, secondsVisible: false },
        crosshair: { mode: lc.CrosshairMode.Normal },
        localization: { locale: "el-GR", priceFormatter: priceFmt },
      });

      const time = (t: number) => toAthens(t) as import("lightweight-charts").UTCTimestamp;

      const volume = chart.addSeries(lc.HistogramSeries, {
        priceFormat: { type: "volume" },
        priceScaleId: "vol",
        lastValueVisible: false,
        priceLineVisible: false,
      });
      chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      volume.setData(
        candles.map((c) => ({ time: time(c.t), value: c.v, color: c.c >= c.o ? "rgba(63,178,127,0.35)" : "rgba(229,83,75,0.35)" })),
      );

      const series = chart.addSeries(lc.CandlestickSeries, {
        upColor: COLORS.up,
        downColor: COLORS.down,
        borderUpColor: COLORS.up,
        borderDownColor: COLORS.down,
        wickUpColor: COLORS.up,
        wickDownColor: COLORS.down,
      });
      chart.priceScale("right").applyOptions({ scaleMargins: { top: 0.08, bottom: 0.22 } });
      series.setData(candles.map((c) => ({ time: time(c.t), open: c.o, high: c.h, low: c.l, close: c.c })));

      for (const e of EMA_LEGEND) {
        const line = chart.addSeries(lc.LineSeries, {
          color: e.color,
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
          crosshairMarkerVisible: false,
        });
        line.setData(
          candles.filter((c) => c[e.key] !== null).map((c) => ({ time: time(c.t), value: c[e.key] as number })),
        );
      }

      const lines: [keyof ChartLevels, string][] = [
        ["resistance", "Αντίσταση"],
        ["support", "Στήριξη"],
        ["invalidation", "Ακύρωση"],
      ];
      for (const [key, title] of lines) {
        const value = levels?.[key];
        if (value == null) continue;
        series.createPriceLine({
          price: value,
          color: COLORS[key],
          lineWidth: 1,
          lineStyle: key === "invalidation" ? lc.LineStyle.Dashed : lc.LineStyle.Dotted,
          axisLabelVisible: true,
          title,
        });
      }

      chart.timeScale().fitContent();
      cleanup = () => chart.remove();
    });

    return () => {
      disposed = true;
      cleanup();
    };
  }, [candles, levels, height]);

  return <div ref={box} style={{ height }} className="w-full" />;
}

/** Tiny 7-day line for tables: shape only, no axis. */
export function Sparkline({ points, width = 96, height = 28 }: { points: number[] | null | undefined; width?: number; height?: number }) {
  if (!points || points.length < 2) return <span className="text-xs text-ink-400">—</span>;
  const min = Math.min(...points);
  const max = Math.max(...points);
  const span = max - min || 1;
  const d = points
    .map((p, i) => `${((i / (points.length - 1)) * width).toFixed(1)},${(height - 2 - ((p - min) / span) * (height - 4)).toFixed(1)}`)
    .join(" ");
  const up = points[points.length - 1] >= points[0];
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} className="inline-block" aria-hidden>
      <polyline points={d} fill="none" stroke={up ? COLORS.up : COLORS.down} strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  );
}
