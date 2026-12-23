import type { CSSProperties } from "react";
import { cx, ProgressBar } from "@/components/ui";

/* A drawing, not data: the shape is always the same, has no axis and no numbers, and is hidden from screen readers.
 * The light in globals.css (pulse-run) passes through these very points. */
const LINE = "0,50 2.08,44.1 4.17,40.9 6.25,41.7 8.33,43.5 10.42,42.8 12.5,40.1 14.58,39.4 16.67,41.9 18.75,43.3 20.83,39.1 22.92,30.9 25,26.2 27.08,30.3 29.17,40.5 31.25,49.2 33.33,53.7 35.42,58.3 37.5,67.9 39.58,79.7 41.67,85.2 43.75,79.7 45.83,68.8 47.92,61.9 50,62.4 52.08,64.8 54.17,62.6 56.25,57.3 58.33,56 60.42,61.6 62.5,67.9 64.58,66.4 66.67,55.6 68.75,42.8 70.83,35.5 72.92,33.3 75,30.8 77.08,25.4 79.17,21.5 81.25,24.6 83.33,34.2 85.42,43.5 87.5,47.2 89.58,46.5 91.67,46.2 93.75,48.2 95.83,50.1 97.92,50 100,50";
const SECONDS = 4.2;
/** x, highest, lowest, top of the body, its height, up or down */
const CANDLES = [
  [2.1, 37.2, 55.9, 42.6, 8.9, 1],
  [6.2, 32.7, 47.3, 40.2, 3.2, 1],
  [10.4, 34.6, 50.0, 41.3, 3.0, 1],
  [14.6, 34.1, 49.4, 37.9, 4.9, 1],
  [18.8, 35.4, 51.0, 39.1, 5.8, 0],
  [22.9, 25.5, 47.3, 29.4, 13.9, 1],
  [27.1, 19.8, 40.3, 25.8, 6.0, 0],
  [31.2, 30.0, 55.6, 34.2, 16.5, 0],
  [35.4, 43.3, 69.0, 50.6, 9.2, 0],
  [39.6, 54.6, 87.1, 61.5, 19.7, 0],
  [43.8, 68.9, 89.3, 78.2, 7.3, 1],
  [47.9, 51.8, 80.4, 60.4, 14.7, 1],
  [52.1, 55.7, 70.5, 60.0, 6.2, 0],
  [56.2, 50.5, 74.1, 55.8, 9.9, 1],
  [60.4, 49.6, 70.1, 54.2, 8.9, 0],
  [64.6, 56.8, 73.7, 64.2, 3.8, 0],
  [68.8, 34.5, 66.6, 41.3, 21.4, 1],
  [72.9, 27.9, 44.1, 31.8, 7.5, 1],
  [77.1, 16.3, 39.8, 23.9, 9.9, 1],
  [81.2, 15.7, 33.2, 21.1, 5.1, 0],
  [85.4, 21.9, 50.3, 28.1, 16.9, 0],
  [89.6, 36.6, 55.7, 44.8, 3.2, 0],
  [93.8, 39.6, 56.6, 44.5, 5.1, 0],
  [97.9, 41.3, 60.3, 48.0, 3.6, 0],
];

function Trace({ width, opacity }: { width: number; opacity: number }) {
  return <polyline points={LINE} fill="none" stroke="var(--color-gold-400)" strokeWidth={width} opacity={opacity} vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round" />;
}

/** Something is being worked on right now: a light runs along a price line and the candles it passes light up.
 * Only while it is true. The percentage and the words are the real progress. */
export function LivePulse({ stage, pct, compact, label = "Πρόοδος" }: { stage: string; pct?: number | null; compact?: boolean; label?: string }) {
  const svg = "absolute inset-0 h-full w-full";
  const layer = "absolute inset-0 will-change-transform";
  return (
    <div className="animate-fade">
      <div className={cx("live-pulse relative overflow-hidden rounded-lg border border-gold-600/30", compact ? "h-16" : "h-28")} aria-hidden>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className={svg}>
          {CANDLES.map(([x, hi, lo, top, h, up]) => (
            <g key={x} fill={up ? "var(--color-gain)" : "var(--color-gold-600)"} stroke={up ? "var(--color-gain)" : "var(--color-gold-600)"} className="animate-pulse-candle" style={{ opacity: 0.16, animationDelay: `${((x / 100) * SECONDS).toFixed(2)}s` } as CSSProperties}>
              <line x1={x} x2={x} y1={hi} y2={lo} strokeWidth="1" vectorEffect="non-scaling-stroke" />
              <rect x={x - 0.9} y={top} width="1.8" height={h} stroke="none" />
            </g>
          ))}
          <Trace width={1.2} opacity={0.22} />
        </svg>
        <div className={cx(layer, "live-pulse-tail animate-pulse-window overflow-hidden")}>
          <div className={cx(layer, "animate-pulse-line")}>
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" className={svg}>
              <Trace width={7} opacity={0.16} />
              <Trace width={2} opacity={1} />
            </svg>
          </div>
        </div>
        <div className={cx(layer, "live-pulse-light animate-pulse-run")}>
          <span className="live-pulse-halo absolute -left-5 -top-5 h-10 w-10 rounded-full" />
          <span className="absolute -left-1 -top-1 h-2 w-2 rounded-full bg-gold-300" />
        </div>
      </div>
      <div className="mt-2 flex items-baseline justify-between gap-3 text-sm">
        {/* With a percentage the bar speaks; reading every coin aloud would be noise. */}
        <span className="min-w-0 text-ink-200" role={pct == null ? "status" : undefined}>{stage}</span>
        {pct != null && <span className="shrink-0 font-semibold tabular-nums text-gold-300">{Math.round(pct)}%</span>}
      </div>
      {pct != null && <div className="mt-2"><ProgressBar value={pct} max={100} label={label} /></div>}
    </div>
  );
}
