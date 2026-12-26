"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { post } from "@/lib/api";
import { NOTIFICATIONS_CHANGED } from "@/lib/hooks";
import type { NotificationItem } from "@/lib/types";
import { cx } from "./ui";

const TOLD = "gs-notifications-told-at";
const REMEMBERED = 60;
const STAYS_MS = 20_000;

/** Which ones were told on this device: by the moment they were written, not by number, because on the phone every new
 * copy of the computer brings its own numbers. One by one, because a copy may also bring one that is older than the last. */
function told(): number[] | null {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(TOLD) ?? "null");
    return Array.isArray(v) ? v.filter((t) => typeof t === "number") : null;
  } catch {
    return null;
  }
}

const when = (n: NotificationItem) => Date.parse(n.created_at);
const withThese = (old: number[] | null, items: NotificationItem[]) => [...new Set([...(old ?? []), ...items.map(when)])].slice(-REMEMBERED);

/** Something new, inside the app: it comes out in the corner of whatever page is open. Reminders and critical
 * ones stay until they are closed, the rest leave by themselves and wait in «Ειδοποιήσεις». */
export function HeadsUp({ fresh }: { fresh: NotificationItem[] | null }) {
  const [known, setKnown] = useState(told); // null: the first time on this device, what is already there is not news
  const there = usePathname().startsWith("/notifications");
  const show = (fresh ?? []).filter((n) => !known?.includes(when(n)));
  if (fresh !== null && (known === null || (there && show.length > 0))) setKnown(withThese(known, fresh));
  const first = show.find((n) => n.kind === "reminder") ?? show.find((n) => n.severity === "critical") ?? show[0];
  const stays = first && (first.kind === "reminder" || first.severity === "critical");

  useEffect(() => {
    if (known === null) return;
    try {
      localStorage.setItem(TOLD, JSON.stringify([...new Set([...(told() ?? []), ...known])].slice(-REMEMBERED))); // another window may be open too
    } catch {}
  }, [known]);

  useEffect(() => {
    if (!first || stays || there) return;
    const timer = window.setTimeout(() => setKnown((k) => withThese(k, fresh ?? [])), STAYS_MS);
    return () => window.clearTimeout(timer);
  }, [first, stays, there, fresh]);

  if (!first || there || known === null) return null;
  const others = show.length - 1;
  const close = () => setKnown((k) => withThese(k, fresh ?? []));
  const seen = () => {
    close();
    void post(`/api/notifications/${first.id}/read`).then(() => window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)), () => undefined);
  };
  return (
    <section
      key={first.id}
      role={stays ? "alert" : "status"}
      aria-label="Νέα ειδοποίηση"
      className={cx("enter pointer-events-auto rounded-xl border bg-ink-900 p-4 text-sm shadow-2xl shadow-black/60", first.severity === "critical" ? "border-loss" : "border-gold-500")}
    >
      <p className="text-xs text-gold-300">{first.kind === "reminder" ? "Υπενθύμιση" : first.kind_el}</p>
      <p className="mt-0.5 font-semibold text-ink-100 [overflow-wrap:anywhere]">{first.title}</p>
      {first.kind !== "reminder" && <p className="mt-1 line-clamp-3 whitespace-pre-line text-xs text-ink-300 [overflow-wrap:anywhere]">{first.body}</p>}
      <div className="mt-3 flex items-center gap-3">
        <Link href={first.link ?? "/notifications"} onClick={seen} className="flex-1 rounded-lg bg-gold-500 px-4 py-2 text-center font-semibold text-ink-950 hover:bg-gold-400">Δες το</Link>
        <button type="button" className="p-1 text-xs text-ink-400 hover:text-ink-100 pointer-coarse:py-2.5" onClick={seen}>Εντάξει</button>
      </div>
      {others > 0 && (
        <Link href="/notifications" onClick={close} className="mt-2 block text-xs text-gold-300 hover:underline">
          {others === 1 ? "Και άλλη μία νέα" : `Και άλλες ${others} νέες`}
        </Link>
      )}
    </section>
  );
}
