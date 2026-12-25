"use client";

import { useEffect, useRef } from "react";
import type { Fibonacci, VolumeProfile } from "@/lib/types";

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
const NARROW = 520; // px: phones
const DAY = 86_400;
/** Past this many times the lowest price, a plain scale would flatten the first years into a line. */
const WIDE = 15;

/** From the first to the last coin price there is: does the scale count in percent? */
export const inPercent = (candles: ChartCandle[], days: number | null) =>
  days === null && candles.length > 0 && Math.max(...candles.map((c) => c.h)) > WIDE * Math.min(...candles.map((c) => c.l));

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
  fibonacci: "#a9a3c9",
  busiest: "#e9c25a",
};

export const EMA_LEGEND = [
  { key: "ema20", label: "Μέσος όρος 20 κεριών", color: COLORS.ema20 },
  { key: "ema50", label: "50 κεριών", color: COLORS.ema50 },
  { key: "ema200", label: "200 κεριών", color: COLORS.ema200 },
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

/** The candle's date, with its hour only when it lasts less than a day. `local`: already Athens wall time. */
function candleDate(local: number, step: number): string {
  const d = new Date(local * 1000);
  const day = `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  return step < DAY ? `${day} ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}` : step > DAY ? `Εβδομάδα από ${day}` : day;
}

const wholeFmt = new Intl.NumberFormat("el-GR", { maximumFractionDigits: 0 });

/** On a phone the axis would take a third of the chart: no cents for prices in the thousands, no euro sign. */
const shortFmt = (v: number) => (Math.abs(v) >= 1000 ? wholeFmt.format(v) : priceFmt(v).replace(" €", ""));

/** Smallest price step of the axis. The library's default (1 cent) leaves coins far below 1 cent with no labels. */
function priceFormatFor(candles: ChartCandle[]) {
  const top = Math.max(...candles.map((c) => c.h));
  const precision = top >= 1 || !(top > 0) ? 2 : Math.min(15, Math.ceil(-Math.log10(top)) + 3);
  return { type: "price" as const, precision, minMove: 10 ** -precision, base: 10 ** precision };
}

/** Bars from the left edge: how much of the volume was traded at each price. */
function profileBars(lc: typeof import("lightweight-charts"), series: import("lightweight-charts").ISeriesApi<"Candlestick">, p: VolumeProfile) {
  const top = Math.max(...p.bins.map((b) => b.share_pct));
  const view = {
    zOrder: () => "bottom" as const,
    renderer: () => ({
      draw: (target: Parameters<import("lightweight-charts").IPrimitivePaneRenderer["draw"]>[0]) =>
        target.useBitmapCoordinateSpace(({ context: c, bitmapSize, verticalPixelRatio: v }) => {
          for (const b of p.bins) {
            const [y1, y2] = [series.priceToCoordinate(b.to), series.priceToCoordinate(b.from)];
            if (y1 === null || y2 === null) continue;
            c.fillStyle = b.in_value_area ? "rgba(233,194,90,0.20)" : "rgba(123,132,153,0.16)";
            c.fillRect(0, y1 * v, (bitmapSize.width * 0.3 * b.share_pct) / top, Math.max(1, (y2 - y1) * v - 1));
          }
        }),
    }),
  };
  series.attachPrimitive({ paneViews: () => [view] });
  series.createPriceLine({ price: p.busiest, color: COLORS.busiest, lineWidth: 1, lineStyle: lc.LineStyle.SparseDotted, axisLabelVisible: true, title: "Περισσότερος όγκος" });
}

/** Thin lines with the share given back written on them. The price scale stays free for the levels that matter. */
function fibonacciLines(series: import("lightweight-charts").ISeriesApi<"Candlestick">, f: Fibonacci) {
  const [end, start] = f.direction === "up" ? [f.high, f.low] : [f.low, f.high];
  const marks = [{ ratio: 0, price: end }, ...f.levels, { ratio: 1, price: start }];
  const view = {
    zOrder: () => "bottom" as const,
    renderer: () => ({
      draw: (target: Parameters<import("lightweight-charts").IPrimitivePaneRenderer["draw"]>[0]) =>
        target.useBitmapCoordinateSpace(({ context: c, bitmapSize, horizontalPixelRatio: h, verticalPixelRatio: v }) => {
          c.font = `${Math.round(10 * v)}px sans-serif`;
          c.textAlign = "center";
          let last = -Infinity;
          for (const m of marks) {
            const at = series.priceToCoordinate(m.price);
            if (at === null) continue;
            const y = Math.round(at * v);
            c.fillStyle = "rgba(143,138,168,0.45)";
            for (let x = 0; x < bitmapSize.width; x += 10 * h) c.fillRect(x, y, 5 * h, Math.max(1, Math.round(v)));
            if (Math.abs(y - last) < 11 * v) continue; // squeezed scale: no labels over each other
            last = y;
            c.fillStyle = COLORS.fibonacci;
            c.fillText(`${(m.ratio * 100).toLocaleString("el-GR", { maximumFractionDigits: 1 })}%`, bitmapSize.width * 0.45, y - 3 * v);
          }
        }),
    }),
  };
  series.attachPrimitive({ paneViews: () => [view] });
}

export function PriceChart({
  candles,
  levels,
  fibonacci,
  profile,
  days,
  height = 420,
}: {
  candles: ChartCandle[];
  levels?: ChartLevels;
  fibonacci?: Fibonacci | null;
  profile?: VolumeProfile | null;
  /** How far back to show at first (the rest is one scroll / zoom away); null: from the first candle there is. */
  days: number | null;
  height?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const legend = useRef<HTMLDivElement>(null);
  /** Where the owner had scrolled or zoomed, for candles of the same length: newer figures keep the view. */
  const view = useRef<{ step: number; days: number | null; first: number; bars: number; from: number; to: number } | null>(null);

  useEffect(() => {
    const el = box.current;
    if (!el || candles.length === 0) return;
    let disposed = false;
    let cleanup = () => {};
    // The wheel scrolls the page, also over the chart. With Ctrl it zooms; sideways it goes back in time.
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey && !e.metaKey && Math.abs(e.deltaX) <= Math.abs(e.deltaY)) e.stopPropagation();
    };
    el.addEventListener("wheel", wheel, { capture: true, passive: true });

    void import("lightweight-charts").then((lc) => {
      if (disposed) return;
      const narrow = el.clientWidth < NARROW;
      const step = candles.length > 1 ? candles[1].t - candles[0].t : 0;
      const chart = lc.createChart(el, {
        height,
        autoSize: true,
        layout: { background: { color: "transparent" }, textColor: COLORS.text, fontSize: 11, attributionLogo: false },
        grid: { vertLines: { color: COLORS.grid }, horzLines: { color: COLORS.grid } },
        rightPriceScale: { borderColor: COLORS.border },
        timeScale: { borderColor: COLORS.border, minBarSpacing: 0.3, timeVisible: true, secondsVisible: false, tickMarkFormatter: tickMark },
        crosshair: { mode: lc.CrosshairMode.Normal },
        localization: { locale: "el-GR", priceFormatter: narrow ? shortFmt : priceFmt, timeFormatter: (t: unknown) => candleDate(Number(t), step) },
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
      chart.priceScale("right").applyOptions({
        scaleMargins: { top: 0.08, bottom: 0.22 },
        mode: inPercent(candles, days) ? lc.PriceScaleMode.Logarithmic : lc.PriceScaleMode.Normal,
      });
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
        ["resistance", "Πάνω όριο"],
        ["support", "Στήριξη"],
        ["invalidation", "Κάτω όριο"],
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

      if (fibonacci) fibonacciLines(series, fibonacci);
      if (profile) profileBars(lc, series, profile);

      // Read-out of the candle under the cursor (or the newest one): date, OHLC, change, volume.
      const byTime = new Map(candles.map((c, i) => [time(c.t) as number, i]));
      const show = (i: number) => {
        const c = candles[i];
        const box2 = legend.current;
        if (!c || !box2) return;
        const prev = i > 0 ? candles[i - 1].c : c.o;
        const ch = Math.round((prev ? (c.c - prev) / prev : 0) * 10_000) / 100 || 0;
        const when = candleDate(toAthens(c.t), step);
        const tone = ch > 0 ? COLORS.up : ch < 0 ? COLORS.down : COLORS.text;
        box2.innerHTML =
          `<span style="color:#c9cfdb">${when}</span>` +
          [["Άνοιγμα", c.o], ["Υψηλό", c.h], ["Χαμηλό", c.l], ["Κλείσιμο", c.c]].map(([k, v]) => ` <span>${k} ${priceFmt(v as number)}</span>`).join("") +
          ` <span style="color:${tone}">${ch > 0 ? "+" : ""}${ch.toLocaleString("el-GR", { maximumFractionDigits: 2 })}%</span>` +
          ` <span>Όγκος ${volFmt(c.v)}</span>`;
      };
      show(candles.length - 1);
      chart.subscribeCrosshairMove((p) => {
        const i = p.time === undefined ? undefined : byTime.get(p.time as number);
        show(i ?? candles.length - 1);
      });

      const kept = step > 0 && view.current?.step === step && view.current.days === days ? view.current : null;
      if (kept) {
        // The list has a fixed length: each new candle pushes the oldest one out, so positions move by one.
        const dropped = Math.max(0, Math.round((candles[0].t - kept.first) / step));
        const added = candles.length - (kept.bars - dropped);
        // At the newest candle the view follows; further back it stays on the same dates.
        const shift = (kept.to >= kept.bars - 1 ? added : 0) - dropped;
        chart.timeScale().setVisibleLogicalRange({ from: kept.from + shift, to: kept.to + shift });
      } else {
        const start = days === null ? 0 : candles.findIndex((c) => c.t >= candles[candles.length - 1].t - days * DAY);
        if (start > 0) chart.timeScale().setVisibleLogicalRange({ from: start, to: candles.length + 1 });
        else chart.timeScale().fitContent();
      }
      if (!kept) el.firstElementChild?.classList.add("animate-fade");
      cleanup = () => {
        const range = chart.timeScale().getVisibleLogicalRange();
        view.current = range && { step, days, first: candles[0].t, bars: candles.length, from: range.from, to: range.to };
        chart.remove();
      };
    });

    return () => {
      disposed = true;
      el.removeEventListener("wheel", wheel, { capture: true });
      cleanup();
    };
  }, [candles, levels, fibonacci, profile, days, height]);

  return (
    <div className="relative">
      <div
        ref={legend}
        className="pointer-events-none z-10 mb-2 flex min-h-16 content-start flex-wrap gap-x-2 text-[11px] tabular-nums text-ink-300 sm:absolute sm:left-2 sm:top-1 sm:mb-0 sm:min-h-0"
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
