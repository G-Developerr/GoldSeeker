"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { cx } from "./ui";

/** The shape of something that is on its way: a page of cards, or with `bare` a few lines inside a card. */
export function Skeleton({ cards = 3, lines = 3, bare, className }: { cards?: number; lines?: number; bare?: boolean; className?: string }) {
  return (
    <div role="status" aria-label="Φόρτωση" className={cx("skeleton space-y-4", className)}>
      {Array.from({ length: bare ? 1 : cards }, (_, i) => (
        <div key={i} aria-hidden className={bare ? undefined : "rounded-xl border border-ink-800 bg-ink-900/80 p-4 sm:p-5"}>
          {!bare && <div className="skeleton-block mb-4 h-4 w-2/5" />}
          <div className="space-y-2.5">
            {Array.from({ length: lines }, (_, j) => <div key={j} className="skeleton-block h-3" style={{ width: `${[100, 86, 64, 92, 74][(i + j) % 5]}%` }} />)}
          </div>
        </div>
      ))}
    </div>
  );
}

/** A figure that changed while the page was open: a green or red light behind it, once. The figure itself changes
 * at once, so what is read is always true. */
export function Flash({ value, children, className }: { value: number | null | undefined; children: ReactNode; className?: string }) {
  const [seen, setSeen] = useState(value);
  const [light, setLight] = useState<{ n: number; up: boolean } | null>(null);
  if (value !== seen) {
    setSeen(value);
    if (typeof value === "number" && typeof seen === "number") setLight({ n: (light?.n ?? 0) + 1, up: value > seen });
  }
  return (
    <span className={cx("relative isolate inline-block", className)}>
      {light && <span key={light.n} aria-hidden className={cx("absolute -inset-x-1.5 -inset-y-0.5 -z-10 animate-flash rounded-md", light.up ? "bg-gain/30" : "bg-loss/30")} />}
      {children}
    </span>
  );
}

/** "This is now": a point with a quiet ring around it. Only for a price that is really fresh. */
export function Beacon({ tone = "gold", className, style }: { tone?: "gold" | "gain" | "loss" | "warn"; className?: string; style?: React.CSSProperties }) {
  const color = { gold: "bg-gold-400", gain: "bg-gain", loss: "bg-loss", warn: "bg-warn" }[tone];
  return (
    <span aria-hidden className={cx("pointer-events-none grid h-2 w-2 place-items-center", className)} style={style}>
      <span className={cx("absolute h-2 w-2 animate-ping-soft rounded-full", color)} />
      <span className={cx("h-1.5 w-1.5 rounded-full", color)} />
    </span>
  );
}

/** The eye looks at the mouse. Returns the ref of the part that moves. */
export function useGaze<T extends SVGElement>(on: boolean, reach = 2.2) {
  const ref = useRef<T>(null);
  useEffect(() => {
    if (!on || !window.matchMedia("(hover: hover) and (pointer: fine)").matches || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    let frame = 0;
    const look = (e: PointerEvent) => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const iris = ref.current;
        const r = iris?.ownerSVGElement?.getBoundingClientRect();
        if (!iris || !r) return;
        const [dx, dy] = [e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2];
        const far = Math.hypot(dx, dy) || 1;
        const pull = Math.min(1, far / 160) * reach;
        iris.style.transform = `translate(${((dx / far) * pull).toFixed(2)}px, ${((dy / far) * pull * 0.6).toFixed(2)}px)`;
      });
    };
    window.addEventListener("pointermove", look, { passive: true });
    return () => {
      window.removeEventListener("pointermove", look);
      cancelAnimationFrame(frame);
    };
  }, [on, reach]);
  return ref;
}
