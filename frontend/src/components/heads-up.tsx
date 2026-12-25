"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { post } from "@/lib/api";
import { NOTIFICATIONS_CHANGED } from "@/lib/hooks";
import type { NotificationItem } from "@/lib/types";
import { cx } from "./ui";

const TOLD = "gs-notifications-told";
const STAYS_MS = 20_000;

function told(): number | null {
  try {
    const v = localStorage.getItem(TOLD);
    return v === null ? null : Number(v) || 0;
  } catch {
    return null;
  }
}

/** Something new, inside the app: it comes out in the corner of whatever page is open. Reminders and critical
 * ones stay until they are closed, the rest leave by themselves and wait in «Ειδοποιήσεις». */
export function HeadsUp({ fresh }: { fresh: NotificationItem[] | null }) {
  const [closed, setClosed] = useState(0); // up to this id
  const [before] = useState(told); // null: the first time on this device, what is already there is not news
  const there = usePathname().startsWith("/notifications");
  const newest = fresh?.length ? Math.max(...fresh.map((n) => n.id)) : 0;
  const [start, setStart] = useState<number | null>(before);
  if (start === null && fresh !== null) setStart(newest);
  const show = there || start === null ? [] : (fresh ?? []).filter((n) => n.id > Math.max(closed, start));
  const first = show.find((n) => n.kind === "reminder") ?? show.find((n) => n.severity === "critical") ?? show[0];
  const stays = first && (first.kind === "reminder" || first.severity === "critical");

  useEffect(() => {
    if (fresh === null || start === null) return;
    const upTo = Math.max(there ? newest : closed, start);
    try {
      if (upTo > (told() ?? -1)) localStorage.setItem(TOLD, String(upTo));
    } catch {}
  }, [fresh, start, there, newest, closed]);

  useEffect(() => {
    if (!first || stays) return;
    const timer = window.setTimeout(() => setClosed(newest), STAYS_MS);
    return () => window.clearTimeout(timer);
  }, [first, stays, newest]);

  if (!first) return null;
  const others = show.length - 1;
  const seen = () => {
    setClosed(newest);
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
        <Link href="/notifications" onClick={() => setClosed(newest)} className="mt-2 block text-xs text-gold-300 hover:underline">
          {others === 1 ? "Και άλλη μία νέα" : `Και άλλες ${others} νέες`}
        </Link>
      )}
    </section>
  );
}
