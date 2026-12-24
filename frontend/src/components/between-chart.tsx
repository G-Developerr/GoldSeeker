"use client";

import { useId, useState } from "react";
import { axisTick, niceTicks, signTone, useWidth } from "./learning";
import { cx } from "./ui";
import { shortDay } from "@/lib/format";

const LINE = "#e9c25a";
const BASE = "#5b9cf0";

export type BetweenPoint = { day: string; value: number | null; base: number; more?: number | null };

/** One line against another, day by day, with the space between them coloured: green while the first is above, red
 * while it is below. A day whose value is not known breaks the line: nothing is drawn over it. */
export function BetweenChart({ points, names, label, show, showMore, unit = " €" }: {
  points: BetweenPoint[];
  /** the line, what it is compared with, and what `more` says */
  names: [string, string, string?];
  label: string;
  show: (v: number | null) => string;
  showMore?: (v: number | null) => string;
  unit?: string;
}) {
  const id = useId();
  const [hover, setHover] = useState<number | null>(null);
  const [W, box] = useWidth(800);
  const H = 240;
  const pad = { l: 62, r: 16, t: 12, b: 26 };
  const n = points.length;
  const all = points.flatMap((p) => (p.value === null ? [p.base] : [p.value, p.base]));
  if (n < 2 || points.every((p) => p.value === null)) return <p className="text-sm text-ink-400">Το γράφημα αρχίζει τη δεύτερη ημέρα.</p>;
  const [min, max] = [Math.min(...all), Math.max(...all)];
  const ticks = niceTicks(min, max === min ? min + 1 : max);
  const [lo, hi] = [ticks[0], ticks[ticks.length - 1]];
  const x = (i: number) => pad.l + (i / (n - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo || 1)) * (H - pad.t - pad.b);
  const at = (i: number, v: number) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`;
  const runs: number[][] = [];
  points.forEach((p, i) => {
    if (p.value === null) return;
    const last = runs[runs.length - 1];
    if (last && last[last.length - 1] === i - 1) last.push(i);
    else runs.push([i]);
  });
  const paid = points.map((p, i) => at(i, p.base));
  const above = `${x(0)},0 ${paid.join(" ")} ${x(n - 1)},0`;
  const below = `${x(0)},${H} ${paid.join(" ")} ${x(n - 1)},${H}`;
  const xTicks = Array.from(new Set((W < 420 ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1]).map((f) => Math.round(f * (n - 1)))));
  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((((e.clientX - r.left) / r.width) * W - pad.l) / (W - pad.l - pad.r)) * (n - 1));
    setHover(i >= 0 && i < n ? i : null);
  };
  const tip = hover === null ? null : points[hover];
  const left = hover === null ? 0 : (x(hover) / W) * 100;
  const end = [...points].reverse().find((p) => p.value !== null);
  return (
    <div className="relative" ref={box}>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full touch-pan-y select-none" role="img" aria-label={label} onPointerDown={onMove} onPointerMove={onMove} onPointerLeave={() => setHover(null)} onPointerCancel={() => setHover(null)}>
        <defs>
          <clipPath id={`${id}a`}><polygon points={above} /></clipPath>
          <clipPath id={`${id}b`}><polygon points={below} /></clipPath>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke="#1b2030" />
            <text x={pad.l - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#7b8499">{axisTick(t, ticks, unit)}</text>
          </g>
        ))}
        {xTicks.map((i) => (
          <text key={i} x={x(i)} y={H - 6} textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"} fontSize="11" fill="#7b8499">{shortDay(points[i].day)}</text>
        ))}
        <g className="animate-reveal">
          {runs.map((r) => {
            const space = `${r.map((i) => at(i, points[i].value ?? 0)).join(" ")} ${[...r].reverse().map((i) => paid[i]).join(" ")}`;
            return (
              <g key={r[0]}>
                <polygon points={space} fill="var(--color-gain)" opacity="0.16" clipPath={`url(#${id}a)`} />
                <polygon points={space} fill="var(--color-loss)" opacity="0.16" clipPath={`url(#${id}b)`} />
              </g>
            );
          })}
          <polyline points={paid.join(" ")} fill="none" stroke={BASE} strokeWidth={1.75} strokeDasharray="5 4" strokeLinejoin="round" />
          {runs.map((r) => (r.length === 1 ? <circle key={r[0]} cx={x(r[0])} cy={y(points[r[0]].value ?? 0)} r={2} fill={LINE} /> : <polyline key={r[0]} points={r.map((i) => at(i, points[i].value ?? 0)).join(" ")} fill="none" stroke={LINE} strokeWidth={2.25} strokeLinejoin="round" />))}
        </g>
        {points[n - 1].value !== null && (
          <g className="course-end" style={{ transformOrigin: `${x(n - 1)}px ${y(points[n - 1].value ?? 0)}px` }}>
            <circle cx={x(n - 1)} cy={y(points[n - 1].value ?? 0)} r={9} fill={LINE} opacity="0.2" />
            <circle cx={x(n - 1)} cy={y(points[n - 1].value ?? 0)} r={4} fill={LINE} stroke="#0c0e13" strokeWidth={1.5} />
          </g>
        )}
        {hover !== null && tip && (
          <g>
            <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} stroke="#7b8499" strokeDasharray="3 3" />
            <circle cx={x(hover)} cy={y(tip.base)} r={3.5} fill={BASE} stroke="#0b0d12" strokeWidth={1.5} />
            {tip.value !== null && <circle cx={x(hover)} cy={y(tip.value)} r={3.5} fill={LINE} stroke="#0b0d12" strokeWidth={1.5} />}
          </g>
        )}
      </svg>
      {tip && (
        <div className="pointer-events-none absolute top-2 z-10 min-w-44 rounded-lg border border-ink-700 bg-ink-900/95 px-3 py-2 text-xs shadow-lg" style={left > 55 ? { right: `${100 - left + 2}%` } : { left: `${left + 2}%` }}>
          <div className="mb-1 font-medium text-ink-100">{shortDay(tip.day)}</div>
          <div className="flex justify-between gap-3 text-ink-300"><span>{names[0]}</span><span className="tabular-nums text-ink-100">{tip.value === null ? "άγνωστη" : show(tip.value)}</span></div>
          <div className="flex justify-between gap-3 text-ink-300"><span>{names[1]}</span><span className="tabular-nums text-ink-100">{show(tip.base)}</span></div>
          {showMore && <div className="flex justify-between gap-3 text-ink-300"><span>{names[2]}</span><span className={cx("tabular-nums", signTone(tip.more ?? null))}>{showMore(tip.more ?? null)}</span></div>}
        </div>
      )}
      <div className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-300">
        <span className="inline-flex items-center gap-1.5"><span className="inline-block h-0.5 w-4" style={{ background: LINE }} />{names[0]} {end && <span className="tabular-nums text-ink-100">{show(end.value)}</span>}</span>
        <span className="inline-flex items-center gap-1.5"><span className="inline-block w-4 border-t-2 border-dashed" style={{ borderColor: BASE }} />{names[1]} <span className="tabular-nums text-ink-100">{show(points[n - 1].base)}</span></span>
      </div>
    </div>
  );
}
