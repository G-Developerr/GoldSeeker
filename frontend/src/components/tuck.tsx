"use client";

import Link from "next/link";
import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { post } from "@/lib/api";
import type { DigestItem } from "@/lib/types";
import { CardClose, cx } from "./ui";

interface Thing {
  marks: string[];
  title: string;
  level?: DigestItem["level"];
}

const Tucked = createContext<{ closed: Set<string>; close: (t: Thing) => void } | null>(null);
/** With its level: what becomes more serious is not the thing that was closed. */
const id = (marks: string[], level?: string) => [...marks, level].filter(Boolean).join(" ");
const SHOWN = 8000;

/** What the owner closes on the digest leaves at once, and waits in the notifications. `closed`: whole cards and coins
 * that were closed before. */
export function Tucks({ closed, onChange, children }: { closed: string[]; onChange: () => void; children: ReactNode }) {
  const [gone, setGone] = useState<string[]>([]);
  const [last, setLast] = useState<(Thing & { failed?: boolean }) | null>(null);
  const send = useCallback(
    async (t: Thing, hidden: boolean) => {
      const key = id(t.marks, t.level);
      setGone((g) => (hidden ? [...g, key] : g.filter((k) => k !== key)));
      setLast(hidden ? t : null);
      try {
        await post("/api/intelligence/digest/hidden", { marks: t.marks, level: t.level ?? "info", hidden });
        onChange();
      } catch {
        setGone((g) => (hidden ? g.filter((k) => k !== key) : [...g, key]));
        setLast({ ...t, failed: true });
      }
    },
    [onChange],
  );
  useEffect(() => {
    if (!last) return;
    const t = setTimeout(() => setLast(null), SHOWN);
    return () => clearTimeout(t);
  }, [last]);
  const value = useMemo(() => ({ closed: new Set([...closed, ...gone]), close: (t: Thing) => void send(t, true) }), [closed, gone, send]);
  return (
    <Tucked.Provider value={value}>
      {children}
      {last && (
        <div role="status" className="no-print fixed inset-x-4 bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-30 mx-auto flex max-w-md animate-rise items-center gap-3 rounded-xl border border-gold-600/60 bg-ink-900 px-4 py-3 text-sm shadow-2xl lg:bottom-6">
          <span className="min-w-0 flex-1">
            <span className="block truncate text-ink-100">{last.failed ? "Δεν αποθηκεύτηκε. Δοκίμασε ξανά." : `Έφυγε: ${last.title}`}</span>
            {!last.failed && <span className="block text-xs text-ink-400">Το βρίσκεις στις <Link href="/notifications#hidden" className="text-gold-300 hover:underline">Ειδοποιήσεις</Link>.</span>}
          </span>
          {!last.failed && <button type="button" onClick={() => void send(last, false)} className="shrink-0 rounded-lg border border-ink-700 px-3 py-1.5 text-gold-300 hover:border-gold-600 pointer-coarse:py-2.5">Αναίρεση</button>}
        </div>
      )}
    </Tucked.Provider>
  );
}

/** Is it still on the page? Everything is, where nothing can be closed. */
export function useOpen(): (marks: string[], level?: string) => boolean {
  const t = useContext(Tucked);
  return useCallback((marks: string[], level?: string) => !t?.closed.has(id(marks, level)), [t]);
}

export function X({ onClick, label, className }: { onClick: () => void; label: string; className?: string }) {
  return (
    <button type="button" onClick={onClick} aria-label={label} title="Βγάλ’ το από εδώ" className={cx("grid h-7 w-7 shrink-0 place-items-center rounded-md text-ink-400 hover:bg-ink-700 hover:text-ink-100 pointer-coarse:h-10 pointer-coarse:w-10", className)}>
      <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden><path d="M2 2l8 8M10 2l-8 8" /></svg>
    </button>
  );
}

/** The small ✕. Nothing is drawn where nothing can be closed (an earlier day, another page). */
export function Close({ marks, title, level, className }: Thing & { className?: string }) {
  const t = useContext(Tucked);
  if (!t) return null;
  return <X onClick={() => t.close({ marks, title, level })} label={`Βγάλε από τη σύνοψη: ${title}`} className={className} />;
}

/** A whole card of the digest: its ✕ stands in the card's own header. */
export function Closable({ card, title, children, id: anchor }: { card: string; title: string; children: ReactNode; id?: string }) {
  const marks = [`card:${card}`];
  if (!useOpen()(marks)) return null;
  return <div id={anchor}><CardClose.Provider value={<Close marks={marks} title={title} />}>{children}</CardClose.Provider></div>;
}
