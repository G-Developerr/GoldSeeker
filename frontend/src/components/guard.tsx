"use client";

import { Beacon } from "@/components/motion";
import { price, shortDay } from "@/lib/format";
import type { GuardCoin } from "@/lib/types";

const [W, H] = [320, 96];

/** The price since the purchase and, under it, the stop that climbs like a staircase. */
export function StopStairs({ c }: { c: GuardCoin }) {
  const days = c.path;
  if (days.length < 2) return <p className="text-xs text-ink-400">{c.broken_at ? "Έσπασε από την πρώτη ημέρα, οπότε δεν υπάρχει πορεία να φανεί." : "Το σχέδιο φαίνεται από τη δεύτερη ημέρα μετά την αγορά."}</p>;
  const all = days.flatMap((d) => [d.close, d.stop]);
  const lo = Math.min(...all);
  const span = Math.max(...all) - lo || 1;
  const x = (i: number) => (i / (days.length - 1)) * W;
  const y = (v: number) => 6 + (1 - (v - lo) / span) * (H - 12);
  const line = days.map((d, i) => `${x(i).toFixed(1)},${y(d.close).toFixed(1)}`).join(" ");
  // Each day's stop holds until the next one: flat steps, never a slope.
  const stairs = days.flatMap((d, i) => (i === 0 ? [`${x(0).toFixed(1)},${y(d.stop).toFixed(1)}`] : [`${x(i).toFixed(1)},${y(days[i - 1].stop).toFixed(1)}`, `${x(i).toFixed(1)},${y(d.stop).toFixed(1)}`])).join(" ");
  const last = days[days.length - 1];
  const tone = c.state === "broken" ? "loss" : c.state === "near" || c.state === "stale" ? "warn" : "gain";
  return (
    <div role="img" aria-label={`Από ${shortDay(days[0].day)}: stop από ${price(days[0].stop)} σε ${price(last.stop)}, τιμή κλεισίματος ${price(last.close)}`}>
      <div className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="none" className="block h-24 w-full" aria-hidden>
          <g className="origin-bottom animate-stand">
            <polygon points={`0,${H} ${stairs} ${W},${H}`} fill={`var(--color-${tone})`} opacity="0.1" />
            <polyline points={stairs} fill="none" stroke={`var(--color-${tone})`} strokeWidth="1.8" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
          </g>
          <g className="animate-reveal">
            <polyline points={line} fill="none" stroke="var(--color-gold-400)" strokeWidth="1.8" vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
          </g>
        </svg>
        {c.state !== "broken" && !c.price_stale && <Beacon className="absolute -right-1 -translate-y-1/2" style={{ top: `${(y(last.close) / H) * 100}%` }} />}
      </div>
      <div className="mt-1.5 flex flex-wrap justify-between gap-x-3 text-[11px] text-ink-400">
        <span><span className="mr-1 inline-block h-0.5 w-3 bg-gold-400 align-middle" />Τιμή</span>
        <span><span className={`mr-1 inline-block h-0.5 w-3 align-middle ${{ loss: "bg-loss", warn: "bg-warn", gain: "bg-gain" }[tone]}`} />Stop: ανεβαίνει, δεν κατεβαίνει</span>
        <span className="tabular-nums">{shortDay(days[0].day)} – {shortDay(last.day)}{c.broken_at && ", που έσπασε"}</span>
      </div>
    </div>
  );
}
