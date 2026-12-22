import type { ReactNode } from "react";

/** Progress as a ring with the number in the middle. */
export function Ring({ pct, size = 84, label, children }: { pct: number; size?: number; label: string; children?: ReactNode }) {
  const p = Math.min(100, Math.max(0, pct));
  const r = (size - 10) / 2;
  return (
    <span className="relative inline-grid shrink-0 place-items-center" style={{ width: size, height: size }} role="img" aria-label={`${label}: ${p}%`}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--color-ink-700)" strokeWidth="6" />
        {p > 0 && (
          <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--color-gold-500)" strokeWidth="6" strokeLinecap="round" pathLength={100} strokeDasharray={`${p} 100`} className="animate-ring" />
        )}
      </svg>
      <span className="absolute text-center text-sm font-semibold tabular-nums text-ink-100">{children ?? `${p}%`}</span>
    </span>
  );
}

/** Progress in pieces: one per step when there are few, otherwise twelve. */
export function Segments({ value, target }: { value: number; target: number }) {
  const n = target > 0 && target <= 12 ? target : 12;
  const full = target > 0 ? Math.floor((Math.min(value, target) / target) * n) : 0;
  return (
    <span className="flex gap-1" aria-hidden>
      {Array.from({ length: n }, (_, i) => (
        <span key={i} className="h-1.5 flex-1 rounded-full bg-ink-700">{i < full && <span className="block h-full origin-left animate-grow rounded-full bg-gold-400" style={{ animationDelay: `${i * 40}ms` }} />}</span>
      ))}
    </span>
  );
}

/** Wide sparkline with a soft fill, for the cards. Shape only. */
export function Area({ points, tone = "gold" }: { points: number[]; tone?: "gold" | "gain" | "loss" }) {
  if (points.length < 2) return <span className="block h-9" />;
  const [w, h] = [200, 36];
  const min = Math.min(...points);
  const span = Math.max(...points) - min || 1;
  const xy = points.map((p, i) => `${((i / (points.length - 1)) * w).toFixed(1)},${(h - 3 - ((p - min) / span) * (h - 6)).toFixed(1)}`).join(" ");
  const color = `var(--color-${tone === "gold" ? "gold-500" : tone})`;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="animate-reveal block h-9 w-full" aria-hidden>
      <polygon points={`0,${h} ${xy} ${w},${h}`} fill={color} opacity="0.12" />
      <polyline points={xy} fill="none" stroke={color} strokeWidth="1.6" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}
