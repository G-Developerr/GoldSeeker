"use client";

import { type ReactNode, type RefObject, useEffect, useRef, useState } from "react";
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

// One clock for every eye on the page: they belong to one assistant, so they blink together. It runs only while an
// eye is on the page and the page is in front of somebody.
type Beat = "blink" | "twice" | "glance";
const eyes = new Set<(b: Beat) => void>();
let clock = 0;
const calm = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function beat() {
  clock = 0;
  if (eyes.size === 0) return;
  if (!document.hidden && !calm()) {
    const r = Math.random();
    const b: Beat = r < 0.62 ? "blink" : r < 0.8 ? "twice" : "glance";
    eyes.forEach((f) => f(b));
  }
  clock = window.setTimeout(beat, 2800 + Math.random() * 4200);
}

const CLOSE: Keyframe[] = [
  { transform: "scaleY(1)", easing: "ease-in" },
  { transform: "scaleY(0.06)", offset: 0.38, easing: "ease-out" },
  { transform: "scaleY(1)" },
];

/** What an eye does by itself: a blink every few seconds, sometimes two, sometimes a look to the side. */
export function useAlive(lids: RefObject<SVGSVGElement | null>, roam: RefObject<SVGGElement | null>, on: boolean, busy: boolean) {
  useEffect(() => {
    if (!on) return;
    const act = (b: Beat) => {
      if (b !== "glance") lids.current?.animate(CLOSE, { duration: 240, iterations: b === "twice" ? 2 : 1 });
      else if (!busy) {
        const side = Math.random() < 0.5 ? -1 : 1;
        const there = `translate(${side * 1.9}px, ${(Math.random() - 0.5).toFixed(2)}px)`;
        roam.current?.animate(
          [{ transform: "translate(0, 0)", easing: "ease-out" }, { transform: there, offset: 0.16 }, { transform: there, offset: 0.72, easing: "ease-in-out" }, { transform: "translate(0, 0)" }],
          { duration: 1500 },
        );
      }
    };
    eyes.add(act);
    if (!clock) clock = window.setTimeout(beat, 1100);
    return () => {
      eyes.delete(act);
      if (eyes.size === 0) {
        window.clearTimeout(clock);
        clock = 0;
      }
    };
  }, [lids, roam, on, busy]);
}

/** The pill behind the choice that is on: it slides to the next one instead of jumping. Put it first inside a
 * `relative` row whose chosen child has `data-on`. The words change colour by themselves. */
export function Slider({ at, className }: { at: string | number; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const pill = ref.current;
    const row = pill?.parentElement;
    if (!pill || !row) return;
    let first = !pill.dataset.placed;
    const place = () => {
      const to = row.querySelector<HTMLElement>(":scope > [data-on]");
      pill.style.opacity = to ? "1" : "0";
      if (!to) return;
      if (first) pill.style.transition = "none";
      pill.style.width = `${to.offsetWidth}px`;
      pill.style.height = `${to.offsetHeight}px`;
      pill.style.transform = `translate(${to.offsetLeft}px, ${to.offsetTop}px)`;
      if (first) {
        void pill.offsetWidth;
        pill.style.transition = "";
        pill.dataset.placed = "1";
        first = false;
      }
    };
    place();
    const watch = new ResizeObserver(place);
    watch.observe(row);
    return () => watch.disconnect();
  }, [at]);
  return <span ref={ref} aria-hidden className={cx("slider pointer-events-none absolute left-0 top-0", className)} />;
}
