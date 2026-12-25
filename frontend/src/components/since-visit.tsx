"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Result } from "./digest";
import { Pct, signTone } from "./learning";
import { cx } from "./ui";
import { X } from "./tuck";
import { post } from "@/lib/api";
import { athens, change, count, signed } from "@/lib/format";
import { NOTIFICATIONS_CHANGED } from "@/lib/hooks";
import type { SinceVisit } from "@/lib/types";

const AGAIN = 3 * 3600_000; // the server counts openings closer than this as one visit

function ago(hours: number): string {
  if (hours < 48) return count(Math.round(hours), "ώρα", "ώρες");
  return count(Math.round(hours / 24), "ημέρα", "ημέρες");
}

/** What changed while the owner was away. Asked once when the page opens, and again when somebody comes back to a
 * window that stayed open for hours. */
const CLOSED = "gs-since-closed";
const wasClosed = (since: string) => {
  try {
    return localStorage.getItem(CLOSED) === since;
  } catch {
    return false;
  }
};

export function Since() {
  const [v, setV] = useState<SinceVisit | null>(null);
  const asked = useRef(0);
  useEffect(() => {
    let here = true;
    const ask = () => {
      if (document.visibilityState !== "visible" || Date.now() - asked.current < AGAIN) return;
      asked.current = Date.now();
      post<SinceVisit | null>("/api/today/visit", {})
        .then((r) => here && setV(r && wasClosed(r.since) ? null : r))
        .catch(() => undefined); // the rest of the page says when the app does not answer
    };
    ask();
    document.addEventListener("visibilitychange", ask);
    window.addEventListener("focus", ask);
    return () => {
      here = false;
      asked.current = 0;
      document.removeEventListener("visibilitychange", ask);
      window.removeEventListener("focus", ask);
    };
  }, []);
  if (!v || (!v.mine && v.told === 0)) return null;
  const m = v.mine;
  const close = () => {
    try {
      localStorage.setItem(CLOSED, v.since);
    } catch {
      // storage disabled: it is back with the next opening
    }
    setV(null);
  };
  /** Read and out of the list; it stays in the notifications. */
  const read = (n: SinceVisit["messages"][number]) => {
    setV({ ...v, told: v.told - n.ids.length, serious: v.serious - (n.severity === "info" ? 0 : n.ids.length), messages: v.messages.filter((x) => x.id !== n.id) });
    void Promise.all(n.ids.map((id) => post(`/api/notifications/${id}/read`))).then(() => window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)), () => undefined);
  };
  return (
    <section aria-label="Από την τελευταία σου επίσκεψη" className="enter min-w-0 rounded-xl border border-gold-600/40 bg-ink-900/80 p-4 sm:p-5">
      <header className="flex items-center gap-x-4">
        <h2 className="text-sm font-semibold text-ink-100">Όσο έλειπες</h2>
        <p className="min-w-0 flex-1 text-right text-xs text-ink-400">από {athens(v.since)} · {ago(v.hours)} · {count(v.scans, "σάρωση", "σαρώσεις")}</p>
        <X onClick={close} label="Κλείσε το «Όσο έλειπες»" className="-my-1 -mr-1.5" />
      </header>
      <div className={cx("mt-3 grid gap-5", m && v.messages.length > 0 && "lg:grid-cols-[1fr_1.4fr]")}>
        {m && (
          <div className="min-w-0">
            <p className="text-xs text-ink-400">Τα νομίσματά σου</p>
            <p className="mt-0.5 flex flex-wrap items-baseline gap-x-2 text-xl font-semibold tabular-nums"><Result v={m.eur} /> <span className="text-sm font-normal"><Pct v={m.pct} /></span></p>
            {v.btc_pct !== null && <p className="mt-0.5 text-xs text-ink-400">Το Bitcoin στο ίδιο διάστημα: <span className="tabular-nums text-ink-200">{change(v.btc_pct)}</span></p>}
            <ul className="mt-2.5 flex flex-wrap gap-1.5">
              {m.coins.map((c, i) => (
                <li key={c.symbol} className="animate-pop rounded-md border border-ink-700 px-2 py-1 text-xs" style={{ animationDelay: `${i * 50}ms` }}>
                  {c.symbol} <span className={cx("tabular-nums", signTone(Number(c.eur)))}>{signed(c.eur)}</span>
                </li>
              ))}
            </ul>
            {m.missing.length > 0 && <p className="mt-2 text-xs text-ink-400">Χωρίς τιμή για όλο το διάστημα: {m.missing.join(", ")}.</p>}
          </div>
        )}
        {v.messages.length > 0 && (
          <div className="min-w-0">
            <p className="text-xs text-ink-400">{count(v.told, "ειδοποίηση", "ειδοποιήσεις")}{v.serious > 0 && v.serious < v.told && <>, {count(v.serious, "σημαντική", "σημαντικές")}</>}</p>
            <ul className="mt-1.5 space-y-1.5 text-sm">
              {v.messages.map((n, i) => (
                <li key={n.id} className="flex animate-rise items-center gap-2.5" style={{ animationDelay: `${60 + i * 50}ms` }}>
                  <span aria-hidden className={cx("h-1.5 w-1.5 shrink-0 rounded-full", n.severity === "critical" ? "bg-loss" : n.severity === "warning" ? "bg-warn" : "bg-ink-500")} />
                  <Link href={n.link || "/notifications"} className="min-w-0 flex-1 break-words text-ink-200 hover:text-gold-300">{n.title}</Link>
                  <span className="shrink-0 text-xs tabular-nums text-ink-400">{athens(n.at)}</span>
                  <X onClick={() => read(n)} label={`Βγάλε από εδώ: ${n.title}`} className="-my-1" />
                </li>
              ))}
            </ul>
            {v.told > v.messages.length && <Link href="/notifications" className="mt-2 inline-block text-xs text-gold-300 hover:underline pointer-coarse:py-2">Όλες οι ειδοποιήσεις →</Link>}
          </div>
        )}
      </div>
    </section>
  );
}
