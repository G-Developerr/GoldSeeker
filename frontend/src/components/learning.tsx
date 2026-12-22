"use client";

import { cx } from "./ui";
import { change } from "@/lib/format";
import type { Calibration } from "@/lib/types";

export const signTone = (v: number | string | null | undefined) =>
  v === null || v === undefined || v === "" ? "" : Number(v) > 0 ? "text-gain" : Number(v) < 0 ? "text-loss" : "";

/** Signed % with one decimal; a value that rounds to 0 shows as plain 0% (never a red "-0%"). */
export function Pct({ v }: { v: number | null | undefined }) {
  const r = v === null || v === undefined || !Number.isFinite(v) ? v : Math.round(v * 10) / 10 || 0;
  return <span className={cx("tabular-nums", signTone(r))}>{change(r)}</span>;
}

export type LineSeries = { name: string; color: string; values: (number | null)[]; dashed?: boolean };

/** Simple SVG line chart for return curves (values in %). */
export function LineChart({ labels, series, height = 220 }: { labels: string[]; series: LineSeries[]; height?: number }) {
  const W = 800;
  const H = height;
  const pad = { l: 48, r: 12, t: 12, b: 24 };
  const all = series.flatMap((s) => s.values.filter((v): v is number => v !== null && Number.isFinite(v)));
  if (labels.length < 2 || all.length === 0) return <p className="text-sm text-ink-400">Δεν υπάρχουν αρκετά σημεία για γράφημα.</p>;
  let lo = Math.min(0, ...all);
  let hi = Math.max(0, ...all);
  if (hi - lo < 1) {
    hi += 0.5;
    lo -= 0.5;
  }
  const x = (i: number) => pad.l + (i / (labels.length - 1)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo)) * (H - pad.t - pad.b);
  const ticks = [lo, lo + (hi - lo) / 2, hi, 0];
  const labelIdx = [0, Math.floor((labels.length - 1) / 2), labels.length - 1];
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label="Γράφημα απόδοσης">
        {ticks.map((t, i) => (
          <g key={i}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke={t === 0 ? "#3a4256" : "#1b2030"} strokeDasharray={t === 0 ? "4 4" : undefined} />
            {i < 3 && (
              <text x={pad.l - 6} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#7b8499">
                {change(t)}
              </text>
            )}
          </g>
        ))}
        {labelIdx.map((i) => (
          <text key={i} x={x(i)} y={H - 6} textAnchor={i === 0 ? "start" : i === labels.length - 1 ? "end" : "middle"} fontSize="11" fill="#7b8499">
            {labels[i]}
          </text>
        ))}
        {series.map((s) => {
          let d = "";
          s.values.forEach((v, i) => {
            if (v === null || !Number.isFinite(v)) return;
            d += `${d ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
          });
          return <path key={s.name} d={d} fill="none" stroke={s.color} strokeWidth={2} strokeDasharray={s.dashed ? "5 4" : undefined} />;
        })}
      </svg>
      <div className="mt-2 flex flex-wrap gap-4 text-xs text-ink-300">
        {series.map((s) => (
          <span key={s.name} className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4" style={{ background: s.color }} />
            {s.name}
            <span className={signTone(s.values[s.values.length - 1])}>{change(s.values[s.values.length - 1])}</span>
          </span>
        ))}
      </div>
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
          <div className="text-lg font-semibold tabular-nums">{c.brier?.toFixed(3) ?? "—"}</div>
        </div>
        <div>
          <div className="text-xs text-ink-400">Σημείο αναφοράς (πάντα η μέση συχνότητα)</div>
          <div className="text-lg font-semibold tabular-nums">{c.reference?.toFixed(3) ?? "—"}</div>
        </div>
        <div>
          <div className="text-xs text-ink-400">Δεξιότητα</div>
          <div className={cx("text-lg font-semibold tabular-nums", skill === null ? "" : skill > 0 ? "text-gain" : "text-loss")}>
            {skill === null ? "—" : `${skill > 0 ? "+" : ""}${(skill * 100).toFixed(0)}%`}
          </div>
        </div>
      </div>
      <p className="text-xs text-ink-400">
        Το σκορ ÷ 100 διαβάζεται σαν «πόσο σίγουρο είναι το σύστημα» ότι {event}. Δεξιότητα πάνω από 0 σημαίνει ότι το σκορ
        προβλέπει καλύτερα από το να λες πάντα τη μέση συχνότητα ({c.base_rate_pct ?? "—"}%). Κάτω από 0: το σκορ δεν βοηθά ακόμα.
      </p>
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
              <td className="py-1 text-right tabular-nums">{b.predicted_pct}%</td>
              <td className={cx("py-1 text-right tabular-nums", Math.abs(b.observed_pct - b.predicted_pct) <= 10 ? "text-gain" : "text-warn")}>
                {b.observed_pct}%
              </td>
              <td className="py-1 pl-4">
                <div className="relative h-2 rounded-full bg-ink-800">
                  <div className="absolute inset-y-0 left-0 rounded-full bg-gold-500/60" style={{ width: `${b.observed_pct}%` }} />
                  <div className="absolute inset-y-[-3px] w-0.5 bg-ink-100" style={{ left: `${b.predicted_pct}%` }} title="Σιγουριά" />
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
