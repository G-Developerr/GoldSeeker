"use client";

import Link from "next/link";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { scrollStyle } from "@/lib/device";
import { athens, count, money, number1, price, sign } from "@/lib/format";
import { REGIME_LABEL } from "@/lib/labels";
import type { Digest, DigestDay, DigestItem } from "@/lib/types";
import { noBuys, Result, stopsLabel } from "./digest";
import { Pct } from "./learning";
import { Beacon, Flash, Slider } from "./motion";
import { Close, useOpen } from "./tuck";
import { cx } from "./ui";

// ---------------------------------------------------------------- the most important

const LEVEL: Record<DigestItem["level"], { title: string; dot: string; edge: string }> = {
  urgent: { title: "Τώρα", dot: "bg-loss", edge: "border-l-loss" },
  important: { title: "Σημαντικά", dot: "bg-warn", edge: "border-l-warn" },
  todo: { title: "Όταν βρεις χρόνο", dot: "bg-gold-500", edge: "border-l-gold-600" },
  info: { title: "Για να ξέρεις", dot: "bg-ink-500", edge: "border-l-ink-600" },
};
const SHOWN: Record<DigestItem["level"], number> = { urgent: 99, important: 99, todo: 4, info: 4 };

const New = () => <span className="ml-2 rounded-sm bg-gold-500/15 px-1.5 py-0.5 align-middle text-[10px] font-semibold text-gold-300">Νέο</span>;

function Line({ i, strong }: { i: DigestItem; strong: boolean }) {
  return (
    <div className={cx("flex items-start rounded-lg border-l-2 pr-1 hover:bg-ink-800", LEVEL[i.level].edge, strong && "bg-ink-850")}>
    <Link href={i.link} className={cx("group flex min-w-0 flex-1 flex-wrap items-baseline gap-x-4 gap-y-1 px-3", strong ? "py-2.5" : "py-1.5")}>
      <span className="min-w-0 flex-1 basis-60 break-words">
        <span className={cx("block text-sm", strong ? "font-semibold text-ink-100" : "text-ink-200")}>
          {i.title}
          {i.new && <New />}
        </span>
        {i.text && <span className="mt-0.5 block text-xs text-ink-300">{i.text}</span>}
      </span>
      <span className="shrink-0 text-xs text-gold-300 group-hover:underline">{i.cta} →</span>
    </Link>
    <Close marks={i.marks} level={i.level} title={i.title} className={strong ? "mt-1.5 pointer-coarse:mt-0" : "mt-0.5 pointer-coarse:mt-0"} />
    </div>
  );
}

/** Many coins with the same news: one line, and each of them inside it. */
function Group({ i, strong }: { i: DigestItem; strong: boolean }) {
  const [open, setOpen] = useState(false);
  const stays = useOpen();
  const parts = i.parts?.filter((p) => stays(p.marks, p.level)) ?? [];
  return (
    <div className={cx("rounded-lg border-l-2", LEVEL[i.level].edge, strong && "bg-ink-850")}>
      <div className="flex items-start rounded-lg pr-1 hover:bg-ink-800">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className={cx("group flex min-w-0 flex-1 flex-wrap items-baseline gap-x-4 gap-y-1 px-3 text-left", strong ? "py-2.5" : "py-1.5")}>
        <span className={cx("min-w-0 flex-1 basis-60 break-words text-sm", strong ? "font-semibold text-ink-100" : "text-ink-200")}>
          {i.title}
          {i.new && <New />}
        </span>
        <span className="flex shrink-0 items-center gap-1.5 text-xs text-gold-300 group-hover:underline">
          {open ? "Κλείσιμο" : "Ένα ένα"}
          <svg width="12" height="12" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={cx("transition-transform duration-300 ease-glide", open && "rotate-180")} aria-hidden><path d="M5 8l5 5 5-5" /></svg>
        </span>
      </button>
      <Close marks={[...new Set(parts.flatMap((p) => p.marks))]} level={i.level} title={i.title} className={strong ? "mt-1.5 pointer-coarse:mt-0" : "mt-0.5 pointer-coarse:mt-0"} />
      </div>
      {open && (
        <ul className="space-y-1 px-2 pb-2">
          {parts.map((p, n) => <li key={p.title} className="animate-rise" style={{ animationDelay: `${Math.min(n, 8) * 35}ms` }}><Line i={p} strong={false} /></li>)}
          <li className="px-3 pt-1"><Link href={i.link} className="text-xs text-gold-300 hover:underline">{i.cta} →</Link></li>
        </ul>
      )}
    </div>
  );
}

/** Everything one line stands for: a group is closed when each coin inside it is. */
const marksOf = (i: DigestItem) => (i.parts ? [...new Set(i.parts.flatMap((p) => p.marks))] : i.marks);

function Level({ level, items: given }: { level: DigestItem["level"]; items: DigestItem[] }) {
  const [all, setAll] = useState(false);
  const stays = useOpen();
  const items = given.filter((i) => stays(marksOf(i), i.level) && (!i.parts || i.parts.some((p) => stays(p.marks, p.level))));
  if (items.length === 0) return null;
  const strong = level === "urgent" || level === "important";
  const shown = all ? items : items.slice(0, SHOWN[level]);
  return (
    <section aria-label={LEVEL[level].title}>
      <h3 className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-ink-300">
        {level === "urgent" ? <Beacon tone="loss" className="relative" /> : <span className={cx("h-2 w-2 rounded-full", LEVEL[level].dot)} aria-hidden />}
        {LEVEL[level].title} <span className="font-normal text-ink-400">{items.length}</span>
      </h3>
      <ul className={strong ? "space-y-2" : "space-y-1"}>
        {shown.map((i, n) => (
          <li key={i.kind && i.parts ? `${i.area} ${i.kind}` : `${i.area} ${i.coin ?? i.title}`} className="animate-rise" style={{ animationDelay: `${Math.min(n, 8) * 40}ms` }}>
            {i.parts ? <Group i={i} strong={strong} /> : <Line i={i} strong={strong} />}
          </li>
        ))}
      </ul>
      {items.length > SHOWN[level] && (
        <button type="button" onClick={() => setAll(!all)} className="mt-2 px-3 py-1 text-xs text-ink-400 hover:text-gold-300">
          {all ? "Λιγότερα" : `Ακόμα ${items.length - SHOWN[level]}`}
        </button>
      )}
    </section>
  );
}

const TONE: Record<Digest["verdict"]["tone"], string> = {
  urgent: "border-loss/50 from-loss/12",
  important: "border-warn/50 from-warn/10",
  calm: "border-gain/40 from-gain/10",
};
const LIGHT: Record<Digest["verdict"]["tone"], string> = { urgent: "text-loss", important: "text-warn", calm: "text-gain" };

export function Top({ d }: { d: Digest }) {
  return (
    <section id="top" className={cx("enter relative isolate min-w-0 scroll-mt-32 overflow-hidden rounded-xl border bg-linear-to-br to-ink-900 p-4 sm:p-6", TONE[d.verdict.tone])} aria-label="Τα πιο σημαντικά">
      <span aria-hidden className={cx("aurora", LIGHT[d.verdict.tone])} />
      <div className={cx("grid gap-6", d.day && "lg:grid-cols-[1.35fr_1fr]")}>
        <div className="min-w-0">
          <h2 className="text-lg font-semibold text-ink-100 sm:text-xl">{d.verdict.text}</h2>
          <ul className="mt-2 space-y-1 text-sm text-ink-200">
            {d.brief.map((b) => <li key={b}>{b}</li>)}
          </ul>
        </div>
        {d.day && <Day day={d.day} d={d} />}
      </div>
      <div className="mt-5 space-y-5">
        {(["urgent", "important", "todo", "info"] as const).map((l) => <Level key={l} level={l} items={d.folded.filter((i) => i.level === l)} />)}
        {d.hidden.length > 0 && <p className="px-3 text-xs text-ink-400">Έχεις βγάλει {count(d.hidden.length, "πράγμα", "πράγματα")} από εδώ. <Link href="/notifications#hidden" className="text-gold-300 hover:underline">Δες τα →</Link></p>}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- the day in euro

const BARS = 5;

/** What the owner's money did in 24 hours, and which coin did it: a bar to the right won, one to the left lost. */
function Day({ day, d }: { day: DigestDay; d: Digest }) {
  const btc = d.market?.coins.find((c) => c.coingecko_id === "bitcoin" && !c.stale)?.change_24h_pct ?? null;
  const rows = day.coins.slice(0, BARS);
  const most = Math.max(...rows.map((r) => Math.abs(Number(r.eur))), 0.01);
  const left = day.coins.length - rows.length;
  return (
    <div className="min-w-0 rounded-lg border border-ink-700/70 bg-ink-950/50 p-4">
      <p className="text-xs text-ink-400">Τα χρήματά σου σε 24 ώρες</p>
      {day.eur === null ? (
        <p className="mt-1 text-sm text-ink-200">Δεν το ξέρω τώρα: λείπουν πρόσφατες τιμές ({day.missing.join(", ")}).</p>
      ) : (
        <>
          <p className="mt-1 flex flex-wrap items-baseline gap-x-3">
            <Flash value={Number(day.eur)} className="text-2xl font-semibold"><Result v={day.eur} /></Flash>
            <span className="text-sm"><Pct v={day.pct} />{btc !== null && <span className="ml-2 text-xs text-ink-400">Bitcoin <Pct v={btc} /></span>}</span>
          </p>
          <ul className="mt-3 space-y-1.5" aria-label="Ανά νόμισμα">
            {rows.map((r, n) => {
              const s = sign(r.eur);
              const wide = `${Math.max(1.5, (Math.abs(Number(r.eur)) / most) * 50)}%`;
              return (
                <li key={r.symbol} className="grid grid-cols-[3.5rem_1fr_5rem] items-center gap-2 text-xs">
                  <span className="truncate font-medium text-ink-200">{r.symbol}</span>
                  <span className="relative h-2 rounded-full bg-ink-800" aria-hidden>
                    <span className="absolute inset-y-0 left-1/2 w-px bg-ink-600" />
                    {s !== 0 && <span className={cx("absolute inset-y-0 animate-grow", s > 0 ? "left-1/2 origin-left rounded-r-full bg-gain" : "right-1/2 origin-right rounded-l-full bg-loss")} style={{ width: wide, animationDelay: `${120 + n * 60}ms` }} />}
                  </span>
                  <span className="text-right"><Result v={r.eur} /></span>
                </li>
              );
            })}
          </ul>
          {(left > 0 || day.missing.length > 0 || day.coins.some((c) => c.traded)) && (
            <p className="mt-2 text-[11px] text-ink-400">
              {[left > 0 && (left === 1 ? "Και άλλο ένα με μικρότερη κίνηση." : `Και άλλα ${left} με μικρότερη κίνηση.`), day.missing.length > 0 && (day.missing.length === 1 ? `Δεν μετράει: ${day.missing[0]} (λείπει η τιμή ή η κίνησή του).` : `Δεν μετράνε: ${day.missing.join(", ")} (λείπει η τιμή ή η κίνησή τους).`), day.coins.some((c) => c.traded) && "Οι αγορές και οι πωλήσεις της ημέρας δεν μετράνε σαν κέρδος."].filter(Boolean).join(" ")}
            </p>
          )}
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- at a glance

function Tile({ label, href, value, sub, tone, share, over }: { label: string; href: string; value: ReactNode; sub?: ReactNode; tone?: string; share?: number | null; over?: boolean }) {
  return (
    <Link href={href} className="enter lit flex min-w-0 flex-col rounded-xl border border-ink-700 bg-ink-900/80 p-3.5 hover:border-gold-600 sm:p-4">
      <span className="text-[11px] text-ink-400">{label}</span>
      <span className={cx("mt-1 break-words text-base font-semibold tabular-nums sm:text-lg", tone ?? "text-ink-100")}>{value}</span>
      {share != null && (
        <span className="mt-2 block h-1 overflow-hidden rounded-full bg-ink-700" aria-hidden>
          <span className={cx("block h-full origin-left animate-grow rounded-full", over ? "bg-loss" : share >= 80 ? "bg-warn" : "bg-gold-500")} style={{ width: `${Math.min(100, Math.max(0, share))}%` }} />
        </span>
      )}
      {sub && <span className="mt-1.5 text-xs text-ink-300">{sub}</span>}
    </Link>
  );
}

const share = (part: string | null, whole: string | null) => (part !== null && whole !== null && Number(whole) > 0 ? (Number(part) / Number(whole)) * 100 : null);

/** The eight figures that answer "how do I stand" before any reading. A figure that is not known says so. */
export function Glance({ d }: { d: Digest }) {
  const { money: m, market } = d;
  const btc = market?.coins.find((c) => c.coingecko_id === "bitcoin");
  const regime = REGIME_LABEL[market?.regime ?? "unknown"] ?? REGIME_LABEL.unknown;
  const p = m.portfolio;
  const stops = m.at_stops;
  const t = m.tax;
  const no = noBuys(m);
  const next = [...d.ahead.events.map((e) => ({ at: e.at, when: e.when, title: e.title })), ...d.ahead.reminders.map((r) => ({ at: r.due_at, when: r.when, title: r.text }))].sort((a, b) => a.at.localeCompare(b.at))[0];
  const gap = market?.btc_gap_pct;
  if (!useOpen()(["card:glance"])) return null;
  return (
    <section id="glance" aria-label="Με μια ματιά" className="scroll-mt-32">
      <div className="mb-2 flex items-center justify-between"><h2 className="text-base font-semibold text-ink-100">Με μια ματιά</h2><Close marks={["card:glance"]} title="Με μια ματιά" /></div>
      <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
      <Tile label="Χαρτοφυλάκιο" href="/portfolio" value={p ? money(p.value_eur) : "Κενό"} sub={p ? p.stale ? <span className="text-warn">Με παλιές τιμές</span> : p.unrealized_eur === null ? "Κέρδος άγνωστο" : <><Result v={p.unrealized_eur} /> <span className="text-ink-400">στις ανοιχτές θέσεις</span></> : "Γράψε τις αγορές σου"} />
      <Tile label="Κέρδος ή ζημιά πωλήσεων του μήνα" href="/pnl" value={m.month ? <Result v={m.month.realized_eur} /> : "Καμία πώληση"} sub={m.has_profile ? `Περιθώριο ζημιάς: ${money(m.loss_left_eur)}` : "Χωρίς όριο ζημιάς ακόμα"} />
      <Tile
        label={stopsLabel(stops)} href="/guard" tone={stops.over ? "text-loss" : undefined}
        value={!p || p.open_positions === 0 ? "Καμία θέση" : stops.waiting && !stops.over ? "Ελέγχονται τώρα" : stops.loss_eur === null ? "Άγνωστο" : sign(stops.loss_eur) === 0 ? "Καμία ζημιά" : `−${money(stops.loss_eur)}`}
        share={p && p.open_positions > 0 && !stops.waiting ? share(stops.loss_eur, stops.loss_left_eur) : null} over={stops.over}
        sub={!p || p.open_positions === 0 ? "Δεν κινδυνεύει τίποτα" : stops.over ? "Πάνω από το όριο ζημιάς του μήνα" : stops.waiting ? "Σε λίγο θα το ξέρω" : [stops.loss_left_eur !== null && `Όριο: ${money(stops.loss_left_eur)}.`, stops.stands === "some" ? "Όπου δεν στέκει stop, μετράει η τιμή τώρα." : stops.stands === "none" ? "Τα stop έσπασαν ή δεν υπάρχουν." : stops.loss_left_eur === null && "Μετά τις χρεώσεις."].filter(Boolean).join(" ")}
      />
      <Tile label="Για κρυπτό αυτόν τον μήνα" href={m.has_profile ? "/plan" : "/finance"} tone={m.has_profile && no ? "text-warn" : undefined} value={!m.has_profile ? "Άγνωστο" : !m.real_money_allowed ? "Μόνο εικονικά" : no ? no.title : money(m.budget_left_eur)} sub={!m.has_profile ? "Θέλει το Οικονομικό Προφίλ" : m.real_money_allowed && no ? no.why : m.plan?.active ? (m.plan.done ? "Το πλάνο του μήνα έγινε" : m.plan.waiting ? "Το μηνιαίο πλάνο σε περιμένει" : "Έχεις μηνιαίο πλάνο") : m.real_money_allowed ? "Απομένουν μέσα στα όριά σου" : "Εξάσκηση χωρίς πραγματικά χρήματα"} />
      <Tile
        label="Bitcoin" href="/asset?id=bitcoin" value={btc ? <Flash value={btc.price_eur}>{price(btc.price_eur)}</Flash> : "Άγνωστο"}
        sub={btc ? btc.stale ? <span className="text-warn">Τιμή από {athens(btc.price_at)}</span> : <><Pct v={btc.change_24h_pct} /> <span className="text-ink-400">24 ώρες</span>{gap != null && <span className="block text-ink-400">{number1(Math.abs(gap))}% {gap >= 0 ? "πάνω" : "κάτω"} από τον μέσο όρο 200 ημερών</span>}</> : "Μετά την πρώτη σάρωση"}
      />
      <Tile label="Κλίμα της αγοράς" href="/market" value={regime.label.split(" κλίμα")[0]} tone={regime.tone === "gain" ? "text-gain" : regime.tone === "loss" ? "text-loss" : undefined} sub={market?.old ? <span className="text-warn">Από παλιά σάρωση</span> : market?.total_change_24h_pct != null ? <>Όλη η αγορά <Pct v={market.total_change_24h_pct} /></> : undefined} />
      <Tile
        label={t.started ? `Κέρδη ${t.year} για φόρο` : "Φόρος στα κέρδη"} href="/tax" value={t.started ? money(t.counts_eur) : "Από 1/1/2027"}
        share={t.started ? t.share_pct : null} over={t.state === "over"}
        sub={!t.started ? `10% αν το κέρδος του χρόνου περάσει τα ${money(t.free_eur)}` : t.state === "over" ? `Εκτίμηση φόρου: ${money(t.tax_eur)}` : `Αφορολόγητα έως ${money(t.free_eur)}`}
      />
      <Tile label="Τι έρχεται" href="#ahead" value={next ? next.when[0].toUpperCase() + next.when.slice(1) : d.ahead.known ? "Τίποτα μεγάλο" : "Άγνωστο"} sub={next ? next.title : d.ahead.known ? `Τις επόμενες ${count(d.ahead.days, "ημέρα", "ημέρες")}` : "Δεν ξέρω πιο μακριά"} />
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- the way around the page

const PARTS = [
  ["entry", "Σε ποιο να μπω"],
  ["top", "Σημαντικά"],
  ["glance", "Με μια ματιά"],
  ["coins", "Νομίσματα"],
  ["money", "Χρήματα"],
  ["ahead", "Τι έρχεται"],
  ["market", "Αγορά"],
  ["news", "Ειδήσεις"],
  ["system", "Σύστημα"],
] as const;

/** Stays under the header while the page moves, and marks the part that is on the screen. */
export function Parts({ closed }: { closed: string[] }) {
  const stays = useOpen();
  const parts = PARTS.filter(([id]) => !closed.includes(`card:${id}`) && stays([`card:${id}`]));
  const [at, setAt] = useState<string>("entry");
  const row = useRef<HTMLDivElement>(null);
  // What was picked stays marked until the reader moves the page: on a wide screen two parts stand side by side.
  const picked = useRef(false);
  useEffect(() => {
    let frame = 0;
    const look = () => {
      frame = 0;
      if (picked.current) return;
      const line = window.innerHeight * 0.32;
      const seen = PARTS.map(([id]) => ({ id, top: document.getElementById(id)?.getBoundingClientRect().top ?? Infinity })).filter((x) => x.top <= line);
      const end = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
      setAt(end && window.scrollY > 0 ? PARTS[PARTS.length - 1][0] : seen.length ? seen.reduce((a, b) => (b.top >= a.top ? b : a)).id : "entry");
    };
    const moved = () => {
      if (!frame) frame = requestAnimationFrame(look);
    };
    const mine = () => {
      picked.current = false;
    };
    const hands = ["wheel", "touchmove", "keydown", "pointerdown"];
    window.addEventListener("scroll", moved, { passive: true });
    hands.forEach((h) => window.addEventListener(h, mine, { passive: true }));
    return () => {
      window.removeEventListener("scroll", moved);
      hands.forEach((h) => window.removeEventListener(h, mine));
      cancelAnimationFrame(frame);
    };
  }, []);
  useEffect(() => {
    const box = row.current;
    const on = box?.querySelector<HTMLElement>("[data-on]");
    if (box && on) box.scrollTo({ left: on.offsetLeft - (box.clientWidth - on.offsetWidth) / 2, behavior: scrollStyle() });
  }, [at]);
  return (
    <nav aria-label="Μέρη της σύνοψης" className="no-print sticky top-[calc(3.5rem+env(safe-area-inset-top))] z-10 -mx-4 border-b border-ink-800 bg-ink-950 px-4 lg:-mx-8 lg:px-8">
      <div ref={row} className="no-bar relative flex gap-1 overflow-x-auto py-2">
        <Slider at={at} />
        {parts.map(([id, label]) => (
          <a key={id} href={`#${id}`} onClick={() => { picked.current = true; setAt(id); }} data-on={at === id || undefined} aria-current={at === id ? "location" : undefined} className={cx("shrink-0 rounded-md px-3 py-1.5 text-xs pointer-coarse:py-2.5", at === id ? "font-medium text-gold-300" : "text-ink-300 hover:text-ink-100")}>{label}</a>
        ))}
      </div>
    </nav>
  );
}
