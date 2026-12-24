"use client";

import { type ReactNode, useEffect, useRef } from "react";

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
  const box = useRef<HTMLSpanElement>(null);
  const drawn = useRef(false);
  const [w, h] = [200, 36];
  const shape = points.join();
  // A light draws the line when it comes into sight, over the real points: it stays on the edge of what is drawn.
  useEffect(() => {
    const el = box.current;
    const ys = shape.split(",").map(Number);
    if (!el || drawn.current || ys.length < 2 || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const [lo, hi] = [Math.min(...ys), Math.max(...ys)];
    const play = () => {
      drawn.current = true; // once: a new price does not draw it all again
      const time = { duration: 1000, easing: "cubic-bezier(0.3, 0, 0.2, 1)" };
      const [line, light] = el.children;
      line.animate([{ clipPath: "inset(-10% 100% -10% 0)" }, { clipPath: "inset(-10% 0% -10% 0)" }], time);
      const step = Math.max(1, Math.ceil(ys.length / 48));
      const at = ys.map((y, i) => [i, y]).filter(([i]) => i % step === 0 || i === ys.length - 1);
      light.animate(
        at.map(([i, y]) => ({ offset: i / (ys.length - 1), opacity: i === ys.length - 1 ? 0 : 1, transform: `translate(${((i / (ys.length - 1)) * 100).toFixed(2)}%, ${(((36 - 3 - ((y - lo) / (hi - lo || 1)) * 30) / 36) * 100).toFixed(2)}%)` })),
        time,
      );
    };
    const watch = new IntersectionObserver((seen) => {
      if (!seen.some((x) => x.isIntersecting)) return;
      watch.disconnect();
      play();
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, [shape]);
  if (points.length < 2) return <span className="block h-9" />;
  const min = Math.min(...points);
  const span = Math.max(...points) - min || 1;
  const xy = points.map((p, i) => `${((i / (points.length - 1)) * w).toFixed(1)},${(h - 3 - ((p - min) / span) * (h - 6)).toFixed(1)}`).join(" ");
  const color = `var(--color-${tone === "gold" ? "gold-500" : tone})`;
  return (
    <span ref={box} className="relative block h-9 overflow-hidden" aria-hidden>
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="block h-full w-full">
        <polygon points={`0,${h} ${xy} ${w},${h}`} fill={color} opacity="0.12" />
        <polyline points={xy} fill="none" stroke={color} strokeWidth="1.6" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
      </svg>
      <span className="pointer-events-none absolute inset-0 opacity-0">
        <span className="absolute -left-2.5 -top-2.5 h-5 w-5 rounded-full" style={{ background: `radial-gradient(circle, #fff 0 12%, ${color} 20%, transparent 65%)` }} />
      </span>
    </span>
  );
}
