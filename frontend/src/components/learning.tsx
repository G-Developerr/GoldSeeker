"use client";

import { useEffect, useState } from "react";
import { cx } from "./ui";
import { change, number, percent, sign } from "@/lib/format";
import type { Calibration } from "@/lib/types";

export const signTone = (v: number | string | null | undefined) =>
  ({ "1": "text-gain", "0": "", "-1": "text-loss" })[sign(v)];

/** Signed % with one decimal; a value that rounds to 0 shows as plain 0% (never a red "-0%"). */
export function Pct({ v }: { v: number | null | undefined }) {
  const r = v === null || v === undefined || !Number.isFinite(v) ? v : Math.round(v * 10) / 10 || 0;
  return <span className={cx("tabular-nums", signTone(r))}>{change(r)}</span>;
}

export type LineSeries = { name: string; color: string; values: (number | null)[]; dashed?: boolean };

/** Round axis steps (1, 2, 2.5, 5 x 10^n) so the scale reads 0%, 10%, 20%... instead of odd numbers. */
export function niceTicks(lo: number, hi: number, target = 5): number[] {
  const span = hi - lo || 1;
  const raw = span / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= target) ?? 10 * mag;
  const out: number[] = [];
  // The last tick is at or above `hi`: the top of every line must fit inside the scale.
  for (let k = Math.floor(lo / step + 1e-6), end = Math.ceil(hi / step - 1e-6); k <= end; k++) out.push(k * step || 0);
  return out;
}

const fmtTick = (t: number, unit: string) =>
  unit === "%" ? (t === 0 ? "0%" : change(t)) : t.toLocaleString("el-GR", { maximumFractionDigits: 2 }) + unit;

/** Axis label with as many decimals as the step needs: ticks 0,02% apart must not all read "0%". */
export function axisTick(t: number, ticks: number[], unit: string): string {
  const step = ticks.length > 1 ? Math.abs(ticks[1] - ticks[0]) : 1;
  const digits = Math.min(6, Math.max(0, Math.ceil(-Math.log10(step) - 1e-9) + (/^2\.?5/.test((step / 10 ** Math.floor(Math.log10(step))).toFixed(1)) ? 1 : 0)));
  const usual = unit === "%" ? 1 : 2;
  if (digits <= usual) return fmtTick(t, unit);
  if (Math.abs(t) < step / 2) return `0${unit}`;
  return `${unit === "%" && t > 0 ? "+" : ""}${t.toLocaleString("el-GR", { maximumFractionDigits: digits })}${unit}`;
}

/** The width a chart really has, so its text keeps its size on a phone instead of shrinking with the picture. */
export function useWidth(start: number): [number, (el: HTMLDivElement | null) => void] {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(start);
  useEffect(() => {
    if (!box) return;
    const seen = new ResizeObserver(([e]) => e.contentRect.width > 0 && setWidth(Math.max(220, Math.round(e.contentRect.width))));
    seen.observe(box);
    return () => seen.disconnect();
  }, [box]);
  return [width, setBox];
}

/** SVG line chart (returns in % by default) with a round scale, several dates and a hover read-out. */
export function LineChart({
  labels,
  series,
  height = 240,
  unit = "%",
  zero = true,
}: {
  labels: string[];
  series: LineSeries[];
  height?: number;
  unit?: string;
  zero?: boolean;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const [W, box] = useWidth(800);
  const H = height;
  const pad = { l: 56, r: 16, t: 12, b: 26 };
  const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null && Number.isFinite(v)));
  if (labels.length < 2 || all.length === 0) return <p className="text-sm text-ink-400">Δεν υπάρχουν αρκετά σημεία για γράφημα.</p>;
  const rawLo = zero ? Math.min(0, ...all) : Math.min(...all);
  const rawHi = zero ? Math.max(0, ...all) : Math.max(...all);
  const ticks = niceTicks(rawLo, rawHi === rawLo ? rawLo + 1 : rawHi);
  const lo = ticks[0];
  const hi = ticks[ticks.length - 1];
  const n = labels.length;
  const x = (i: number) => pad.l + (i / (n - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo || 1)) * (H - pad.t - pad.b);
  const xTicks = Array.from(new Set((W < 420 ? [0, 0.5, 1] : [0, 0.25, 0.5, 0.75, 1]).map((f) => Math.round(f * (n - 1)))));
  const onMove = (e: React.PointerEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const i = Math.round(((px - pad.l) / (W - pad.l - pad.r)) * (n - 1));
    setHover(i >= 0 && i < n ? i : null);
  };
  const tipLeft = hover !== null ? (x(hover) / W) * 100 : 0;
  return (
    <div>
      <div className="relative" ref={box}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="w-full touch-pan-y select-none"
          role="img"
          aria-label="Γράφημα"
          onPointerDown={onMove}
          onPointerMove={onMove}
          onPointerLeave={() => setHover(null)}
          onPointerCancel={() => setHover(null)}
        >
          {ticks.map((t) => (
            <g key={t}>
              <line
                x1={pad.l}
                x2={W - pad.r}
                y1={y(t)}
                y2={y(t)}
                stroke={t === 0 && unit === "%" ? "#4a5368" : "#1b2030"}
                strokeDasharray={t === 0 && unit === "%" ? "4 4" : undefined}
              />
              <text x={pad.l - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#7b8499">
                {axisTick(t, ticks, unit)}
              </text>
            </g>
          ))}
          {xTicks.map((i) => (
            <g key={i}>
              <line x1={x(i)} x2={x(i)} y1={H - pad.b} y2={H - pad.b + 4} stroke="#3a4256" />
              <text x={x(i)} y={H - 6} textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"} fontSize="11" fill="#7b8499">
                {labels[i]}
              </text>
            </g>
          ))}
          <g className="animate-reveal">
          {series.map((s) => {
            let d = "";
            s.values.forEach((v, i) => {
              if (v === null || !Number.isFinite(v)) return;
              d += `${d ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
            });
            return <path key={s.name} d={d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeDasharray={s.dashed ? "5 4" : undefined} />;
          })}
          </g>
          {hover !== null && (
            <g>
              <line x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} stroke="#7b8499" strokeDasharray="3 3" />
              {series.map((s) => {
                const v = s.values[hover];
                return v === null || v === undefined || !Number.isFinite(v) ? null : (
                  <circle key={s.name} cx={x(hover)} cy={y(v)} r={3.5} fill={s.color} stroke="#0b0d12" strokeWidth={1.5} />
                );
              })}
            </g>
          )}
        </svg>
        {hover !== null && (
          <div
            className="pointer-events-none absolute top-2 z-10 min-w-40 rounded-lg border border-ink-700 bg-ink-900/95 px-3 py-2 text-xs shadow-lg"
            style={tipLeft > 60 ? { right: `${100 - tipLeft + 2}%` } : { left: `${tipLeft + 2}%` }}
          >
            <div className="mb-1 font-medium text-ink-100">{labels[hover]}</div>
            {series.map((s) => (
              <div key={s.name} className="flex items-center justify-between gap-3">
                <span className="inline-flex items-center gap-1.5 text-ink-300">
                  <span className="inline-block h-0.5 w-3" style={{ background: s.color }} />
                  {s.name}
                </span>
                {unit === "%" ? <Pct v={s.values[hover]} /> : <span className="tabular-nums">{fmtTick(s.values[hover] ?? NaN, unit)}</span>}
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-300">
        {series.map((s) => {
          const last = [...s.values].reverse().find((v) => v !== null && Number.isFinite(v)) ?? null;
          return (
            <span key={s.name} className="inline-flex items-center gap-1.5">
              <span className="inline-block h-0.5 w-4" style={{ background: s.color, opacity: s.dashed ? 0.8 : 1 }} />
              {s.name}
              {unit === "%" ? <Pct v={last} /> : <span className="tabular-nums">{last === null ? "—" : fmtTick(last, unit)}</span>}
            </span>
          );
        })}
      </div>
    </div>
  );
}

/** Monthly bars around zero (green up / red down), with the value on hover. Missing months stay empty. */
export function BarChart({ labels, values, height = 220, unit = "%" }: { labels: string[]; values: (number | null)[]; height?: number; unit?: string }) {
  const [W, box] = useWidth(520);
  const H = height;
  const pad = { l: 52, r: 8, t: 12, b: 26 };
  const known = values.filter((v): v is number => v !== null && Number.isFinite(v));
  if (known.length === 0) return <p className="text-sm text-ink-400">Δεν υπάρχουν ακόμα τιμές.</p>;
  const ticks = niceTicks(Math.min(0, ...known), Math.max(0, ...known) || 1, 4);
  const lo = ticks[0];
  const hi = ticks[ticks.length - 1];
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo || 1)) * (H - pad.t - pad.b);
  const slot = (W - pad.l - pad.r) / labels.length;
  const bw = Math.min(42, slot * 0.6);
  return (
    <div ref={box}>
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="Μηνιαίο γράφημα">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? "#4a5368" : "#1b2030"} />
          <text x={pad.l - 8} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#7b8499">
            {axisTick(t, ticks, unit)}
          </text>
        </g>
      ))}
      {labels.map((l, i) => {
        const v = values[i];
        const cx = pad.l + slot * (i + 0.5);
        return (
          <g key={l}>
            {v !== null && Number.isFinite(v) && (
              <rect x={cx - bw / 2} y={Math.min(y(v), y(0))} width={bw} height={Math.max(1, Math.abs(y(v) - y(0)))} rx={3} fill={v >= 0 ? "#3fb27f" : "#e5534b"} opacity={0.85}>
                <title>{`${l}: ${unit === "%" ? change(v) : fmtTick(v, unit)}`}</title>
              </rect>
            )}
            {i % Math.ceil(30 / slot) === 0 && (
              <text x={cx} y={H - 8} textAnchor="middle" fontSize="11" fill="#7b8499">
                {l}
              </text>
            )}
          </g>
        );
      })}
    </svg>
    </div>
  );
}

/** Brier score + calibration table: "predicted" is the score / 100, "observed" how often the coin ended higher. */
export function CalibrationView({ c, event }: { c: Calibration; event: string }) {
  if (!c.n) return <p className="text-sm text-ink-400">Δεν υπάρχουν ακόμα αποτελέσματα για βαθμονόμηση.</p>;
  const skill = c.skill;
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <div className="text-xs text-ink-400">Brier score (0 = τέλειο)</div>
          <div className="text-lg font-semibold tabular-nums">{number(c.brier, 3, 3)}</div>
        </div>
        <div>
          <div className="text-xs text-ink-400">Σημείο αναφοράς (πάντα η μέση συχνότητα)</div>
          <div className="text-lg font-semibold tabular-nums">{number(c.reference, 3, 3)}</div>
        </div>
        <div>
          <div className="text-xs text-ink-400">Δεξιότητα</div>
          <div className={cx("text-lg font-semibold tabular-nums", skill === null ? "" : skill > 0 ? "text-gain" : "text-loss")}>
            {skill === null ? "—" : change(skill * 100)}
          </div>
        </div>
      </div>
      <p className="text-xs text-ink-400">
        Το σκορ ÷ 100 διαβάζεται σαν «πόσο σίγουρο είναι το σύστημα» ότι {event}. Δεξιότητα πάνω από 0 σημαίνει ότι το σκορ
        προβλέπει καλύτερα από το να λες πάντα τη μέση συχνότητα ({percent(c.base_rate_pct)}). Κάτω από 0: το σκορ δεν βοηθά ακόμα.
      </p>
      <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-xs text-ink-400">
          <tr className="text-left">
            <th className="py-1 font-medium">Σκορ</th>
            <th className="py-1 text-right font-medium">Σήματα</th>
            <th className="py-1 text-right font-medium">«Σιγουριά»</th>
            <th className="py-1 text-right font-medium">Έγινε</th>
            <th className="w-1/3 py-1 pl-4 font-medium" />
          </tr>
        </thead>
        <tbody>
          {c.buckets.map((b) => (
            <tr key={b.range} className="border-t border-ink-800">
              <td className="py-1">{b.range}</td>
              <td className="py-1 text-right tabular-nums">{b.n}</td>
              <td className="py-1 text-right tabular-nums">{percent(b.predicted_pct)}</td>
              <td className={cx("py-1 text-right tabular-nums", Math.abs(b.observed_pct - b.predicted_pct) <= 10 ? "text-gain" : "text-warn")}>
                {percent(b.observed_pct)}
              </td>
              <td className="py-1 pl-4">
                <div className="relative h-2 rounded-full bg-ink-800">
                  <div className="absolute inset-y-0 left-0 origin-left animate-grow rounded-full bg-gold-500/60" style={{ width: `${b.observed_pct}%` }} />
                  <div className="absolute inset-y-[-3px] w-0.5 bg-ink-100" style={{ left: `${b.predicted_pct}%` }} title="Σιγουριά" />
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      </div>
      <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-400">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-2 w-5 rounded-full bg-gold-500/60" /> πόσο συχνά έγινε
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-3 w-0.5 bg-ink-100" /> η «σιγουριά» του σκορ
        </span>
        <span>Όσο πιο κοντά η μπάρα στη γραμμή, τόσο πιο αξιόπιστο το σκορ.</span>
      </p>
    </div>
  );
}
