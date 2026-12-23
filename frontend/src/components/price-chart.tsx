"use client";

import { useEffect, useRef } from "react";

const MONTHS = ["Ιαν", "Φεβ", "Μαρ", "Απρ", "Μάι", "Ιούν", "Ιούλ", "Αύγ", "Σεπ", "Οκτ", "Νοε", "Δεκ"];
const pad2 = (n: number) => String(n).padStart(2, "0");
/** Axis labels in Greek ("11 Δεκ", "Μαρ", "2026", "14:00"); times are already Athens wall time. */
function tickMark(time: unknown, type: number): string {
  const d = new Date(Number(time) * 1000);
  const [y, m, day] = [d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()];
  if (type === 0) return String(y);
  if (type === 1) return MONTHS[m];
  if (type === 2) return `${day} ${MONTHS[m]}`;
  return `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
}
const volFmt = (v: number) => new Intl.NumberFormat("el-GR", { notation: "compact", maximumFractionDigits: 1 }).format(v);
/** How many of the newest candles to show at first (the rest is one scroll / zoom away). */
const INITIAL_BARS = 180;
const NARROW = 520; // px: phones
const NARROW_BARS = 90;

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

const wholeFmt = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 0 });

/** On a phone the axis would take a third of the chart: no cents for prices in the thousands, no euro sign. */
const shortFmt = (v: number) => (Math.abs(v) >= 1000 ? wholeFmt.format(v) : priceFmt(v).replace(" €", ""));

/** Smallest price step of the axis. The library's default (1 cent) leaves coins far below 1 cent with no labels. */
function priceFormatFor(candles: ChartCandle[]) {
  const top = Math.max(...candles.map((c) => c.h));
  const precision = top >= 1 || !(top > 0) ? 2 : Math.min(15, Math.ceil(-Math.log10(top)) + 3);
  return { type: "price" as const, precision, minMove: 10 ** -precision, base: 10 ** precision };
}

export function PriceChart({ candles, levels, height = 420 }: { candles: ChartCandle[]; levels?: ChartLevels; height?: number }) {
  const box = useRef<HTMLDivElement>(null);
  const legend = useRef<HTMLDivElement>(null);
  /** Where the owner had scrolled or zoomed, for candles of the same length: newer figures keep the view. */
  const view = useRef<{ step: number; first: number; bars: number; from: number; to: number } | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el || candles.length === 0) return;
    let disposed = false;
    let cleanup = () => {};

    void import("lightweight-charts").then((lc) => {
      if (disposed) return;
      const narrow = el.clientWidth < NARROW;
      const chart = lc.createChart(el, {
        height,
        autoSize: true,
        layout: { background: { color: "transparent" }, textColor: COLORS.text, fontSize: 11, attributionLogo: false },
        grid: { vertLines: { color: COLORS.grid }, horzLines: { color: COLORS.grid } },
        rightPriceScale: { borderColor: COLORS.border },
        timeScale: { borderColor: COLORS.border, timeVisible: true, secondsVisible: false, tickMarkFormatter: tickMark },
        crosshair: { mode: lc.CrosshairMode.Normal },
        localization: { locale: "el-GR", priceFormatter: narrow ? shortFmt : priceFmt },
        // A finger that moves up or down scrolls the page, not the price.
        handleScroll: { vertTouchDrag: false },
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

      const priceFormat = priceFormatFor(candles);
      const series = chart.addSeries(lc.CandlestickSeries, {
        priceFormat,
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
          priceFormat,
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

      // Read-out of the candle under the cursor (or the newest one): date, OHLC, change, volume.
      const byTime = new Map(candles.map((c, i) => [time(c.t) as number, i]));
      const show = (i: number) => {
        const c = candles[i];
        const box2 = legend.current;
        if (!c || !box2) return;
        const prev = i > 0 ? candles[i - 1].c : c.o;
        const ch = Math.round((prev ? (c.c - prev) / prev : 0) * 10_000) / 100 || 0;
        const local = new Date(toAthens(c.t) * 1000);
        const when = `${local.getUTCDate()} ${MONTHS[local.getUTCMonth()]} ${local.getUTCFullYear()} ${pad2(local.getUTCHours())}:${pad2(local.getUTCMinutes())}`;
        const tone = ch > 0 ? COLORS.up : ch < 0 ? COLORS.down : COLORS.text;
        box2.innerHTML =
          `<span style="color:#c9cfdb">${when}</span>` +
          ` <span>Α ${priceFmt(c.o)}</span> <span>Υ ${priceFmt(c.h)}</span> <span>Χ ${priceFmt(c.l)}</span> <span>Κ ${priceFmt(c.c)}</span>` +
          ` <span style="color:${tone}">${ch > 0 ? "+" : ""}${ch.toLocaleString("el-GR", { maximumFractionDigits: 2 })}%</span>` +
          ` <span>Όγκος ${volFmt(c.v)}</span>`;
      };
      show(candles.length - 1);
      chart.subscribeCrosshairMove((p) => {
        const i = p.time === undefined ? undefined : byTime.get(p.time as number);
        show(i ?? candles.length - 1);
      });

      const bars = narrow ? NARROW_BARS : INITIAL_BARS;
      const step = candles.length > 1 ? candles[1].t - candles[0].t : 0;
      const kept = step > 0 && view.current?.step === step ? view.current : null;
      if (kept) {
        // The list has a fixed length: each new candle pushes the oldest one out, so positions move by one.
        const dropped = Math.max(0, Math.round((candles[0].t - kept.first) / step));
        const added = candles.length - (kept.bars - dropped);
        // At the newest candle the view follows; further back it stays on the same dates.
        const shift = (kept.to >= kept.bars - 1 ? added : 0) - dropped;
        chart.timeScale().setVisibleLogicalRange({ from: kept.from + shift, to: kept.to + shift });
      } else if (candles.length > bars + 40) {
        chart.timeScale().setVisibleLogicalRange({ from: candles.length - bars, to: candles.length + 2 });
      } else {
        chart.timeScale().fitContent();
      }
      if (!kept) el.firstElementChild?.classList.add("animate-fade");
      cleanup = () => {
        const range = chart.timeScale().getVisibleLogicalRange();
        view.current = range && { step, first: candles[0].t, bars: candles.length, from: range.from, to: range.to };
        chart.remove();
      };
    });

    return () => {
      disposed = true;
      cleanup();
    };
  }, [candles, levels, height]);

  return (
    <div className="relative">
      <div
        ref={legend}
        className="pointer-events-none z-10 mb-2 flex min-h-8 flex-wrap gap-x-2 text-[11px] tabular-nums text-ink-300 sm:absolute sm:left-2 sm:top-1 sm:mb-0 sm:min-h-0"
      />
      <div ref={box} style={{ height }} className="w-full" />
    </div>
  );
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
