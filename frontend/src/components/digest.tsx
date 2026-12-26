"use client";

import Link from "next/link";
import { type ReactNode, useState } from "react";
import { athens, change, compactMoney, count, money, number1, price, quantity, sign } from "@/lib/format";
import { REGIME_LABEL } from "@/lib/labels";
import { PHONE } from "@/lib/where";
import type { AccountSafety, Digest, DigestCoin, DigestNews } from "@/lib/types";
import { Pct } from "./learning";
import { StatusBadge, changeTone } from "./market";
import { scoreTone } from "./phase4";
import { Close, useOpen } from "./tuck";
import { Badge, Card, cx } from "./ui";
import { Flash } from "./motion";
import { Area } from "./visual";

const asset = (id: string) => `/asset?id=${encodeURIComponent(id)}`;

// ---------------------------------------------------------------- the week ahead

/** Announcements that move the market and the owner's own reminders, in the order they come. */
export function Ahead({ a }: { a: Digest["ahead"] }) {
  const rows = [
    ...a.events.map((e) => ({ at: e.at, when: e.when, title: e.title, text: e.text, link: e.link, source: e.source, mine: false })),
    ...a.reminders.map((r) => ({ at: r.due_at, when: r.when, title: r.text, text: "", link: "", source: "", mine: true })),
  ].sort((x, y) => x.at.localeCompare(y.at));
  return (
    <Card title="Τι έρχεται" subtitle={`Οι επόμενες ${a.days} ημέρες`} actions={<Go href="/notifications#reminders">Υπενθυμίσεις</Go>}>
      {rows.length > 0 ? (
        <ol className="space-y-4 border-l border-ink-700 pl-5">
          {rows.map((r) => (
            <li key={`${r.at}${r.title}`} className="relative">
              <span className={cx("absolute -left-[25px] top-1.5 h-2.5 w-2.5 rounded-full ring-4 ring-ink-900", r.mine ? "bg-gold-400" : "bg-warn")} aria-hidden />
              <p className="text-xs tabular-nums text-ink-400">{r.mine ? "Υπενθύμισή σου · " : ""}{r.when}</p>
              <p className="mt-0.5 break-words text-sm font-medium text-ink-100">{r.title}</p>
              {r.text && <p className="mt-0.5 text-xs text-ink-300">{r.text}</p>}
              {r.link && <a href={r.link} target="_blank" rel="noopener noreferrer" className="mt-0.5 inline-block text-[11px] text-ink-400 hover:text-gold-300 pointer-coarse:py-2">Πηγή: {r.source}</a>}
            </li>
          ))}
        </ol>
      ) : (
        <p className="text-sm text-ink-300">
          {a.known ? "Καμία μεγάλη ανακοίνωση και καμία υπενθύμιση." : "Το ημερολόγιό μου δεν φτάνει ως εδώ: δεν ξέρω τι ανακοινώνεται."}
          {a.next && <span className="mt-1 block text-xs text-ink-400">Η επόμενη: {a.next.title}, {a.next.when}</span>}
        </p>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- the owner's coins

const KIND: Record<DigestCoin["kinds"][number], string> = { real: "Αγορασμένο", wallet: "Σε πορτοφόλι", paper: "Εικονικό", watch: "Το παρακολουθείς" };
const EDGE = { urgent: "border-loss/60", important: "border-warn/60", todo: "border-ink-700", info: "border-ink-700" };

/** Where the price stands between the level that breaks the idea and the next resistance. */
function Between({ c }: { c: DigestCoin }) {
  const [low, high, p] = [c.invalidation_eur, c.resistance_eur, c.price_eur];
  if (!low || !high || !p || high <= low) return null;
  const at = Math.min(100, Math.max(0, ((p - low) / (high - low)) * 100));
  return (
    <div className="mt-3" role="img" aria-label={`Κάτω όριο ${price(low)}, τώρα ${price(p)}, πάνω όριο ${price(high)}`}>
      <div className="relative h-1.5 rounded-full bg-linear-to-r from-loss/60 via-ink-600 to-gain/60">
        <span className="absolute top-1/2 h-3.5 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-gold-300 ring-2 ring-ink-900" style={{ left: `${at}%` }} />
      </div>
      <div className="mt-1.5 flex justify-between gap-3 text-[11px] tabular-nums text-ink-400">
        <span>Κάτω όριο {price(low)}</span>
        <span className="text-right">Πάνω όριο {price(high)}</span>
      </div>
    </div>
  );
}

function Score({ label, v, before }: { label: string; v: number | null; before?: number | null }) {
  const moved = v !== null && before !== null && before !== undefined ? v - before : 0;
  return (
    <span className="text-xs text-ink-400">
      {label} <b className={cx("tabular-nums", scoreTone(v))}>{v ?? "—"}</b>
      {moved !== 0 && <span className={cx("ml-1 tabular-nums", moved > 0 ? "text-gain" : "text-loss")}>{moved > 0 ? "▲" : "▼"}{Math.abs(moved)}</span>}
    </span>
  );
}

function Shield() {
  return (
    <svg width="13" height="13" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" aria-hidden>
      <path d="M10 2.5l6.5 2.4v4.6c0 4-2.7 6.6-6.5 8-3.8-1.4-6.5-4-6.5-8V4.9L10 2.5z" />
    </svg>
  );
}

function CoinCard({ c }: { c: DigestCoin }) {
  const h = c.holding;
  const close = <Close marks={[c.mark]} title={`η κάρτα του ${c.symbol}`} className="-mr-2 -mt-1" />;
  const head = (
    <>
      <span className="min-w-0">
        <span className="block truncate font-semibold text-ink-100">{c.symbol} <span className="text-xs font-normal text-ink-400">{c.name}</span></span>
        <span className="mt-0.5 block text-[11px] text-gold-300">{c.kinds.map((k) => KIND[k]).join(" · ")}</span>
      </span>
      <span className="shrink-0 text-right">
        <Flash value={c.price_eur} className="font-semibold tabular-nums">{price(c.price_eur)}</Flash>
        <span className="block text-xs">{c.change_1h_pct !== null && <><Pct v={c.change_1h_pct} /> <span className="mr-2 text-ink-400">1ω</span></>}
          <Pct v={c.change_24h_pct} /> <span className="text-ink-400">24ω</span>
        </span>
      </span>
    </>
  );
  return (
    <article className={cx("enter lit flex min-w-0 flex-col rounded-xl border bg-ink-900/80 p-4", c.level ? EDGE[c.level] : "border-ink-700")} aria-label={c.name}>
      {c.coingecko_id && c.has_page ? (
        <div className="flex items-start gap-1"><Link href={asset(c.coingecko_id)} className="flex min-w-0 flex-1 items-start justify-between gap-3 hover:opacity-80">{head}</Link>{close}</div>
      ) : (
        <div className="flex items-start gap-1"><div className="flex min-w-0 flex-1 items-start justify-between gap-3">{head}</div>{close}</div>
      )}
      {c.price_stale && <p className="mt-1 text-[11px] text-warn">{c.price_eur === null ? "Δεν έχω τιμή ακόμα" : `Τιμή από ${athens(c.price_at)}`}</p>}

      {h && (
        <p className="mt-3 text-sm tabular-nums">
          <span className="font-semibold">{money(h.value_eur)}</span>
          {h.unrealized_eur === null ? <span className="ml-2 text-xs text-ink-400">κέρδος άγνωστο, λείπει {h.value_eur === null ? "η τιμή" : "η χρέωση της πλατφόρμας"}</span> : <span className={cx("ml-2", sign(h.unrealized_eur) > 0 ? "text-gain" : sign(h.unrealized_eur) < 0 ? "text-loss" : "text-ink-300")}>
            {sign(h.unrealized_eur) > 0 && "+"}{money(h.unrealized_eur)} ({change(h.unrealized_pct)})
          </span>}
          <span className="block text-xs text-ink-400">{quantity(h.quantity)} {c.symbol} · κόστος {money(h.cost_eur)}{h.weight_pct !== null && ` · ${number1(h.weight_pct)}% του χαρτοφυλακίου`}</span>
        </p>
      )}

      <div className="mt-3"><Area points={c.series} tone={(c.change_7d_pct ?? 0) >= 0 ? "gain" : "loss"} /></div>
      <p className="mt-1 text-xs text-ink-400">7 ημέρες <Pct v={c.change_7d_pct} /> · 30 ημέρες <Pct v={c.change_30d_pct} /></p>

      {c.reasons.length > 0 && c.level !== "info" && (
        <p className={cx("mt-3 text-xs font-medium", c.level === "urgent" ? "text-loss" : "text-warn")}>{c.reasons.join(" · ")}</p>
      )}
      <p className="mt-2 text-sm text-ink-200">{c.text}</p>
      <Between c={c} />
      {c.stop_eur !== null && (
        <Link href="/guard" className={cx("mt-2 inline-flex items-center gap-1.5 text-xs hover:underline pointer-coarse:py-2", c.stop_broken ? "text-loss" : "text-gold-300")}>
          <Shield /> {c.stop_broken ? `Έσπασε το stop του (${price(c.stop_eur)})` : `Stop του Φύλακα ${price(c.stop_eur)}`}
        </Link>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5">
        {c.status && <StatusBadge s={c.status} waitsForBtc={c.waits_for_btc} />}
        <Score label="Εικόνα τιμής" v={c.technical_score} before={c.score_before} />
        {c.score_now !== null && <Score label="Τώρα" v={c.score_now} />}
        {c.composite_score !== null && <Score label="Συνολικός βαθμός" v={c.composite_score} />}
        {c.funding?.crowded && c.funding.crowded !== "even" && <Badge tone="warn">{c.funding.crowded === "buyers" ? "Πολλοί ποντάρουν στην άνοδο" : "Πολλοί ποντάρουν στην πτώση"}</Badge>}
      </div>
      {(c.vetoes_el.length > 0 || c.red_flags.length > 0) && (
        <p className="mt-2 text-xs text-warn">{[...c.vetoes_el, ...c.red_flags.map((f) => f.label)].join(" · ")}</p>
      )}

      {c.checked_at && <p className="mt-2 text-[11px] text-ink-400">Όρια και εικόνα από τον ωριαίο έλεγχο, {athens(c.checked_at)}</p>}

      <div className="mt-auto pt-3">
        {c.news.length > 0 ? (
          <ul className="space-y-1.5 border-t border-ink-800 pt-3">
            {c.news.slice(0, 2).map((n) => <Headline key={n.id} n={n} />)}
          </ul>
        ) : (
          <p className="border-t border-ink-800 pt-3 text-xs text-ink-400">Καμία είδηση γι’ αυτό στις τελευταίες 3 ημέρες.</p>
        )}
      </div>
    </article>
  );
}

function Headline({ n, closes }: { n: DigestNews; closes?: boolean }) {
  const body = (
    <div className="min-w-0 flex-1">
      <a href={n.url} target="_blank" rel="noopener noreferrer nofollow" className="break-words text-ink-200 hover:text-gold-300">{n.title}</a>
      <span className="mt-0.5 block text-[11px] text-ink-400">
        {n.flags_el.length > 0 && <b className={n.severity === "critical" ? "text-loss" : "text-warn"}>{n.flags_el.join(", ")} · </b>}
        {n.trust.also.length > 0 ? `${n.source}, ${n.trust.also.join(", ")}` : n.source}
        {n.trust.code !== "several" && n.trust.code !== "single" && ` (${n.trust.label.toLowerCase()})`} · {athens(n.published_at)}
      </span>
    </div>
  );
  return <li className="flex items-start gap-1 text-xs">{body}{closes && <Close marks={[`news:${n.id}`]} title={n.title} className="-mt-1" />}</li>;
}

const FIRST = 6;

export function MyCoins({ d }: { d: Digest }) {
  const [all, setAll] = useState(false);
  const stays = useOpen();
  const bought = (c: DigestCoin) => c.kinds.includes("real") || c.kinds.includes("wallet");
  const open = d.coins.filter((c) => stays([c.mark]));
  const held = open.filter(bought);
  const rest = open.filter((c) => !bought(c));
  const none = !d.coins.some(bought);
  const away = d.coins.length - open.length;
  if (!stays(["card:coins"])) return null;
  const shown = all ? rest : rest.slice(0, FIRST);
  const grid = "grid gap-4 md:grid-cols-2 xl:grid-cols-3";
  return (
    <section aria-label="Τα νομίσματά σου" className="space-y-6">
      <div>
        <div className="flex items-center justify-between"><h2 className="text-base font-semibold text-ink-100">Τα αγορασμένα σου</h2><Close marks={["card:coins"]} title="Τα νομίσματά σου" /></div>
        <p className="mb-3 text-xs text-ink-400">Τιμές κάθε 5 λεπτά, όρια και εικόνα τιμής κάθε ώρα, πλήρης ανάλυση κάθε 3 ώρες. Σε μεγάλη κίνηση ή σπάσιμο ορίου έρχεται ειδοποίηση.</p>
        {held.length > 0 ? (
          <div className={grid}>{held.map((c) => <CoinCard key={c.coingecko_id ?? c.symbol} c={c} />)}</div>
        ) : !none ? <p className="text-sm text-ink-300">Τα έβγαλες από εδώ.</p> : (
          <Card>
            <p className="text-sm text-ink-200">Δεν έχεις γράψει ακόμα κάποια αγορά. Μόλις τη βάλεις στο Χαρτοφυλάκιο, το νόμισμα μπαίνει εδώ με την αξία, το κέρδος ή τη ζημιά του και πλήρη ανάλυση κάθε 3 ώρες.</p>
            <div className="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-sm">
              <Link href="/portfolio" className="text-gold-300 hover:underline">Γράψε τις αγορές σου →</Link>
              <Link href="/wallets" className="text-gold-300 hover:underline">Σύνδεσε πορτοφόλι με δημόσια διεύθυνση →</Link>
            </div>
          </Card>
        )}
      </div>
      <div>
        <h2 className="mb-3 text-base font-semibold text-ink-100">Αυτά που σε ενδιαφέρουν</h2>
        {rest.length > 0 ? (
          <>
            <div className={grid}>{shown.map((c) => <CoinCard key={c.coingecko_id ?? c.symbol} c={c} />)}</div>
            {rest.length > FIRST && (
              <button type="button" onClick={() => setAll(!all)} className="mt-3 text-sm text-gold-300 hover:underline">
                {all ? "Λιγότερα" : `Δείξε και τα άλλα ${rest.length - FIRST}`}
              </button>
            )}
          </>
        ) : (
          <p className="text-sm text-ink-300">
            {away > 0 || held.length > 0 ? "Κανένα άλλο εδώ." : "Η λίστα σου είναι άδεια."} <Link href="/watchlist" className="text-gold-300 hover:underline">Βάλε όσα σε ενδιαφέρουν →</Link>
          </p>
        )}
        {away > 0 && <p className="mt-3 text-xs text-ink-400">Έχεις βγάλει {count(away, "νόμισμα", "νομίσματα")}. <Link href="/notifications#hidden" className="text-gold-300 hover:underline">Δες τα →</Link></p>}
      </div>
    </section>
  );
}

// ---------------------------------------------------------------- money, market, news, system

function Rows({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return (
    <dl className="divide-y divide-ink-800 text-sm">
      {rows.map(([k, v], i) => (
        <div key={i} className="flex items-baseline justify-between gap-4 py-2">
          <dt className="text-ink-400">{k}</dt>
          <dd className="min-w-0 text-right tabular-nums text-ink-100">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

const Go = ({ href, children }: { href: string; children: ReactNode }) => <Link href={href} className="shrink-0 text-xs text-gold-300 hover:underline">{children} →</Link>;

/** «+12,30 €»: a result, with its sign and its colour. */
export function Result({ v }: { v: string | null | undefined }) {
  const s = sign(v);
  return <span className={cx("tabular-nums", s > 0 ? "text-gain" : s < 0 ? "text-loss" : "text-ink-200")}>{s > 0 && "+"}{money(v)}</span>;
}

/** What the sum over all stops really is right now: a stop that broke, or that is not there, counts as today's price. */
export function stopsLabel(s: Digest["money"]["at_stops"]) {
  return s.stands === "none" && !s.waiting ? "Ζημιά αν πουλούσες τώρα" : "Ζημιά αν χτυπήσουν όλα τα stop";
}

const NO_BUYS: Record<string, string> = {
  drawdown_freeze: "Μεγάλη πτώση από την κορυφή",
  drawdown_unknown: "Δεν ξέρω την πτώση από την κορυφή",
  monthly_loss_reached: "Τελείωσε το περιθώριο ζημιάς του μήνα",
};

/** Why nothing new should be bought for now, or null. */
export function noBuys(m: Digest["money"]): { title: string; why: string } | null {
  if (!m.no_buys) return null;
  const why = m.no_buys.why.find((w) => w in NO_BUYS);
  if (m.no_buys.why.length) return { title: "Πάγωμα αγορών", why: why ? NO_BUYS[why] : "Δες τη Διαχείριση Ρίσκου" };
  return { title: "Σε παύση", why: `Τρεις ζημιές στη σειρά, έως ${athens(m.no_buys.until)}` };
}

export function Money({ m }: { m: Digest["money"] }) {
  const e = m.expenses;
  const no = noBuys(m);
  const rows: [ReactNode, ReactNode][] = [["Χαρτοφυλάκιο", m.portfolio ? <>{money(m.portfolio.value_eur)} <Pct v={m.portfolio.unrealized_pct} />{m.portfolio.stale && <span className="block text-xs text-warn">με παλιές τιμές</span>}</> : "Κενό"]];
  if (m.portfolio) rows.push(["Κέρδος ή ζημιά ανοιχτών θέσεων", m.portfolio.unrealized_eur === null ? "Άγνωστο" : <Result key="u" v={m.portfolio.unrealized_eur} />]);
  if (m.month) rows.push(["Κέρδος ή ζημιά πωλήσεων του μήνα", <Result key="r" v={m.month.realized_eur} />], ["Αγορές αυτόν τον μήνα", money(m.month.invested_eur)]);
  if (m.fees_year_eur) rows.push([`Χρεώσεις του ${m.year}`, money(m.fees_year_eur)]);
  if (m.at_stops.known && m.at_stops.loss_eur !== null) rows.push([stopsLabel(m.at_stops), m.at_stops.waiting ? "Τα stop ελέγχονται τώρα" : <span key="s" className={m.at_stops.over ? "text-loss" : undefined}>{money(m.at_stops.loss_eur)}</span>]);
  if (m.btc_fall) rows.push(["Αν το Bitcoin πέσει 20%, περίπου", <span key="f" className="text-loss">{money(m.btc_fall.loss_eur)}</span>]);
  if (m.drawdown_pct !== null && m.freeze_pct !== null) rows.push(["Πτώση από την κορυφή", `${number1(m.drawdown_pct)}% (πάγωμα στο ${number1(m.freeze_pct)}%)`]);
  if (m.has_profile) rows.push(["Απομένει για κρυπτό τον μήνα", m.real_money_allowed ? <>{money(m.budget_left_eur)}{no && <span className="block text-xs text-warn">{no.title}: {no.why}</span>}</> : "Μόνο εικονικά προς το παρόν"], ["Περιθώριο ζημιάς του μήνα", money(m.loss_left_eur)]);
  if (m.plan) rows.push(["Μηνιαίο πλάνο", <Link key="p" href="/plan" className="hover:text-gold-300">{!m.plan.active ? "Σε παύση" : m.plan.done ? "Έγινε για αυτόν τον μήνα" : m.plan.waiting ? "Σε περιμένει" : `Επόμενο ${athens(m.plan.next_at)}`}</Link>]);
  rows.push(
    ["Paper trading", m.paper?.equity_eur === null ? "Η πρώτη μέτρηση γίνεται σε λίγο" : m.paper ? <>{money(m.paper.equity_eur)} <Pct v={m.paper.return_pct} /></> : "Δεν ξεκίνησε"],
    ["Έξοδα προηγούμενου μήνα", e.written ? <>{money(e.spent)}{e.over_plan !== null && sign(e.over_plan) !== 0 && <span className={sign(e.over_plan) > 0 ? "text-loss" : "text-gain"}> ({money(Math.abs(Number(e.over_plan)))} {sign(e.over_plan) > 0 ? "πάνω" : "κάτω"} από το πλάνο)</span>}</> : <Link href="/expenses" className="text-gold-300 hover:underline">Γράψ’ τα</Link>],
    ["Η εφαρμογή ξόδεψε τον μήνα", money(m.app_spent_eur)],
  );
  const off = m.checks.filter((c) => c.state === "warn" || c.state === "blocked");
  return (
    <Card title="Τα χρήματά σου" actions={<Go href="/risk">Όρια</Go>}>
      <Rows rows={rows} />
      {!m.has_profile && <p className="mt-3 text-xs text-ink-300">Τα όριά σου υπολογίζονται μόλις εγκρίνεις το <Link href="/finance" className="text-gold-300 hover:underline">Οικονομικό Προφίλ</Link>.</p>}
      {m.has_profile && <p className={cx("mt-3 text-xs", off.length ? "text-warn" : "text-gain")}>{off.length ? `Όρια που θέλουν προσοχή: ${off.map((c) => c.label).join(", ")}` : "Κανένα όριο δεν πιέζεται."}</p>}
    </Card>
  );
}

/** How the app itself has done. It stands here on the bad days too. */
export function Accuracy({ a }: { a: Digest["accuracy"] }) {
  const s = a.signals;
  return (
    <Card title="Πόσο σωστή ήταν η εφαρμογή" actions={<Go href="/truth">Πίνακας Αλήθειας</Go>}>
      <p className="text-sm text-ink-200">{s.verdict}</p>
      {s.closed > 0 && (
        <div className="mt-3">
          <Rows rows={[
            ["Μέσος όρος ανά σήμα, μετά τα έξοδα", <Pct key="a" v={s.avg_pct} />],
            ["Το Bitcoin στις ίδιες ημέρες", <Pct key="b" v={s.avg_btc_pct} />],
          ]} />
        </div>
      )}
      {a.race.rows.length > 0 && (
        <div className="mt-4 border-t border-ink-800 pt-3">
          <p className="mb-1 flex justify-between gap-3 text-xs text-ink-400"><span>Εικονικός αγώνας, {count(a.race.days ?? 0, "ημέρα", "ημέρες")}</span><Go href="/race">Τρεις κανόνες</Go></p>
          <Rows rows={a.race.rows.map((r) => [r.label, <Pct key={r.key} v={r.return_pct} />])} />
          {a.race.early && <p className="mt-2 text-xs text-ink-400">Πολύ λίγες ημέρες για συμπέρασμα.</p>}
        </div>
      )}
    </Card>
  );
}

function Movers({ label, rows }: { label: string; rows: { coingecko_id: string; symbol: string; change_24h_pct: number | null }[] }) {
  if (rows.length === 0) return null;
  return (
    <p className="text-xs text-ink-400">
      {label}: {rows.map((r, i) => (
        <span key={r.coingecko_id}>{i > 0 && " · "}<Link href={asset(r.coingecko_id)} className="text-ink-100 hover:text-gold-300">{r.symbol}</Link> <span className={changeTone(r.change_24h_pct)}>{change(r.change_24h_pct)}</span></span>
      ))}
    </p>
  );
}

export function Market({ m }: { m: NonNullable<Digest["market"]> }) {
  const regime = REGIME_LABEL[m.regime ?? "unknown"] ?? REGIME_LABEL.unknown;
  const sectors = (rows: { label: string; change_7d_pct: number }[]) => rows.map((s) => `${s.label} ${change(s.change_7d_pct)}`).join(" · ");
  const rows: [ReactNode, ReactNode][] = [
    ["Κλίμα", <Badge key="r" tone={regime.tone}>{regime.label}</Badge>],
    ["Τάση του Bitcoin", m.btc_trend === "above" || m.btc_trend === "below" ? `${m.btc_trend === "above" ? "Ανοδική" : "Πτωτική"}, ${m.btc_gap_pct == null ? "" : `${number1(Math.abs(m.btc_gap_pct))}% `}${m.btc_trend === "above" ? "πάνω" : "κάτω"} από τον μέσο όρο 200 ημερών` : "Άγνωστη"],
    ["Όλη η αγορά", <>{compactMoney(m.total_cap_eur)} <Pct v={m.total_change_24h_pct} /></>],
  ];
  if (m.btc_dominance_pct !== null) rows.push(["Μερίδιο του Bitcoin στην αγορά", `${number1(m.btc_dominance_pct)}%`]);
  if (m.breadth_pct !== null) rows.push(["Σε ανοδική τάση", `${number1(m.breadth_pct)}% των νομισμάτων`]);
  if (m.buyers_pct !== null) rows.push(["Αγοραστές, 7 ημέρες", `${number1(m.buyers_pct)}% του όγκου`]);
  if (m.beat_btc) rows.push(["Πάνε καλύτερα από το BTC", `${m.beat_btc.beat_btc} από ${m.beat_btc.coins} (30 ημέρες)`]);
  if (m.eth_btc_30d_pct !== null) rows.push(["ETH απέναντι στο BTC", <><Pct key="e" v={m.eth_btc_30d_pct} /> σε 30 ημέρες</>]);
  const crowd = m.coins.filter((c) => (m.futures[c.coingecko_id] ?? "even") !== "even");
  if (Object.keys(m.futures).length > 0) rows.push(["Στοιχήματα με δανεικά", crowd.length === 0 ? "Ισορροπημένα" : crowd.map((c) => `${c.symbol}: πολλοί στην ${m.futures[c.coingecko_id] === "buyers" ? "άνοδο" : "πτώση"}`).join(" · ")]);
  return (
    <Card title="Η αγορά" subtitle={m.old ? `Από τη σάρωση ${athens(m.at)}: έχουν περάσει πάνω από 6 ώρες` : undefined} actions={<Go href="/market">Αγορά</Go>}>
      <div className="mb-3 grid grid-cols-2 gap-3">
        {m.coins.map((c) => (
          <Link key={c.coingecko_id} href={asset(c.coingecko_id)} className="lit min-w-0 rounded-lg border border-ink-800 p-3 hover:border-gold-600">
            <span className="flex flex-wrap justify-between gap-x-2 text-xs text-ink-400">{c.symbol} <span><Pct v={c.change_24h_pct} /></span></span>
            <Flash value={c.price_eur} className="max-w-full break-words text-sm font-semibold tabular-nums">{price(c.price_eur)}</Flash>
            {c.stale && <span className="block text-[11px] text-warn">Τιμή από {athens(c.price_at)}</span>}
            <Area points={c.series} tone={(c.change_7d_pct ?? 0) >= 0 ? "gain" : "loss"} />
          </Link>
        ))}
      </div>
      <Rows rows={rows} />
      <div className="mt-3 space-y-1.5">
        <Movers label="Ανεβαίνουν πιο πολύ, 24 ώρες" rows={m.up} />
        <Movers label="Πέφτουν πιο πολύ, 24 ώρες" rows={m.down} />
        {m.sectors_up.length > 0 && <p className="text-xs text-ink-400">Πρώτοι κλάδοι, 7 ημέρες: <span className="text-ink-200">{sectors(m.sectors_up)}</span></p>}
        {m.sectors_down.length > 0 && <p className="text-xs text-ink-400">Τελευταίοι κλάδοι, 7 ημέρες: <span className="text-ink-200">{sectors(m.sectors_down)}</span></p>}
      </div>
    </Card>
  );
}

export function News({ d }: { d: Digest }) {
  const stays = useOpen();
  const news = d.news.filter((n) => stays([`news:${n.id}`]));
  return (
    <Card title="Άλλες ειδήσεις που αξίζουν" subtitle="Το τελευταίο 24ωρο: κίνδυνοι, επίσημες ανακοινώσεις και όσα γράφουν πολλοί μαζί." actions={<Go href="/news">Όλες</Go>}>
      {news.length ? <ul className="space-y-3">{news.map((n) => <Headline key={n.id} n={n} closes />)}</ul> : <p className="text-sm text-ink-300">Τίποτα που να ξεχωρίζει.</p>}
    </Card>
  );
}

/** What protects the administrator's account, with what is still missing. */
export function Safety({ s }: { s: AccountSafety }) {
  return (
    <>
      <ul className="space-y-2.5">
        {s.checks.map((c) => (
          <li key={c.key}>
            <Link href={c.link} className="group flex items-start gap-3 text-sm">
              <span aria-hidden className={cx("mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border text-[11px]", c.ok ? "border-gain/60 text-gain" : "border-warn/60 text-warn")}>{c.ok ? "✓" : "!"}</span>
              <span className="min-w-0"><span className="block text-ink-100 group-hover:text-gold-300">{c.label}<span className="sr-only">{c.ok ? ": εντάξει" : ": λείπει"}</span></span><span className="block text-xs text-ink-400">{c.text}</span></span>
            </Link>
          </li>
        ))}
      </ul>
      <p className={cx("mt-3 border-t border-ink-800 pt-3 text-xs", s.failed_7d >= 3 ? "text-warn" : "text-ink-400")}>
        {s.failed_7d ? `${count(s.failed_7d, "αποτυχημένη σύνδεση", "αποτυχημένες συνδέσεις")} σε 7 ημέρες (τελευταία: ${athens(s.last_failed_at)}).` : "Καμία αποτυχημένη σύνδεση σε 7 ημέρες."}{" "}
        {s.other_devices ? `Ανοιχτές συνδέσεις από άλλες συσκευές: ${s.other_devices}.` : "Καμία ανοιχτή σύνδεση από άλλη συσκευή."}
      </p>
    </>
  );
}

const HEALTH = { ok: ["Όλα δουλεύουν", "text-gain"], unknown: ["Λίγα στοιχεία ακόμα", "text-ink-300"], warning: ["Κάτι θέλει ματιά", "text-warn"], critical: ["Υπάρχει πρόβλημα", "text-loss"] } as const;

export function System({ d, next }: { d: Digest; next: ReactNode }) {
  const [label, tone] = HEALTH[d.system.status];
  return (
    <Card title="Το σύστημα" actions={PHONE ? undefined : <Go href="/health">Υγεία</Go>}>
      <Rows
        rows={[
          ["Κατάσταση", <span key="s" className={tone}>{label}</span>],
          ["Τελευταία σάρωση", d.scan ? athens(d.scan.at) : "Καμία ακόμα"],
          ["Επόμενη σάρωση", next],
          ...(PHONE ? [] : [["Τελευταίο backup", d.system.backup_at ? athens(d.system.backup_at) : "Κανένα"] as [string, ReactNode]]),
          ["Αδιάβαστες ειδοποιήσεις", <Link key="n" href="/notifications" className="hover:text-gold-300">{d.system.unread}</Link>],
        ]}
      />
    </Card>
  );
}
