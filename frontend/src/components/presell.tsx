"use client";

import Link from "next/link";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { ApiError, post } from "@/lib/api";
import { athens, money, percent, price, quantity, sign } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { scrollStyle } from "@/lib/device";
import { readAmount } from "@/lib/numbers";
import type { Presell, SaleTax, Sellable } from "@/lib/types";
import { Trouble } from "./data-state";
import { Skeleton } from "./motion";
import { Alert, Button, Card, cx, Field, Input, ProgressBar, Select, Stat } from "./ui";

const SHARES = [25, 50, 75, 100];
const DOT = { warn: "bg-warn", info: "bg-gold-500", unknown: "bg-ink-400" };
const tone = (v: string | number | null) => ({ "1": "gain", "0": "default", "-1": "loss" } as const)[sign(v)];
const signed = (v: string | number | null) => `${sign(v) > 0 ? "+" : ""}${money(v)}`;

/** What a sale would leave in the hand, before it is made. Arithmetic: nothing is ordered and nothing is kept. */
export function BeforeSelling({ asked }: { asked: string }) {
  const own = useApi<{ coins: Sellable[] }>("/api/check/sell");
  const [picked, setPicked] = useState<string | null>(null);
  const [share, setShare] = useState<number | null>(50);
  const [amount, setAmount] = useState("");
  const [r, setR] = useState<Presell | null>(null);
  const act = useAction();
  const turn = useRef(0);
  const coins = own.data?.coins ?? [];
  const coin = picked ?? (coins.some((c) => c.symbol === asked) ? asked : !asked && coins.length === 1 ? coins[0].symbol : "");
  const c = coins.find((x) => x.symbol === coin);

  // An answer never stays on the screen next to a different coin or amount.
  const change = (f: () => void) => {
    f();
    turn.current++;
    setR(null);
    act.setError(null);
  };

  async function check(e: FormEvent) {
    e.preventDefault();
    if (!coin) return act.setError("Διάλεξε νόμισμα.");
    let how: { percent: number } | { amount_eur: string };
    if (share !== null) how = { percent: share };
    else {
      const value = readAmount(amount);
      if (!value) return act.setError("Διάλεξε ένα μέρος ή γράψε ποσό σε ευρώ, π.χ. 50.");
      if (/\.\d{3,}$/.test(value)) return act.setError("Το ποσό παίρνει έως δύο δεκαδικά, π.χ. 50,25.");
      how = { amount_eur: value };
    }
    const mine = ++turn.current;
    await act.run(async () => {
      try {
        const answer = await post<Presell>("/api/check/sell", { symbol: coin, ...how });
        if (mine === turn.current) setR(answer);
      } catch (err) {
        if (mine === turn.current || (err instanceof ApiError && err.status === 401)) throw err;
      }
    });
  }

  if (own.loading && !own.data) return <Skeleton cards={1} />;
  if (!own.data) return <Trouble of={own} />;
  if (coins.length === 0)
    return (
      <Card>
        <p className="text-sm text-ink-200">Δεν έχεις γραμμένη καμία αγορά, άρα δεν υπάρχει κάτι να υπολογίσω.</p>
        <Link href="/portfolio" className="mt-3 inline-block text-sm text-gold-300 hover:underline">Γράψε τις αγορές σου →</Link>
      </Card>
    );

  return (
    <>
      {asked && !coins.some((x) => x.symbol === asked) && <div className="mb-6"><Alert tone="info">Δεν έχεις {asked} στις συναλλαγές σου. Διάλεξε κάποιο από όσα έχεις.</Alert></div>}
      <Card className="mb-6">
        <form onSubmit={check} className="grid gap-4 sm:grid-cols-[2fr_2fr_auto] sm:items-start">
          <Field label="Νόμισμα" hint={c ? `Έχεις ${quantity(c.quantity)} ${c.symbol}${c.value_eur === null ? "" : `, αξίας ${money(c.value_eur)}`}` : undefined}>
            <Select value={coin} onChange={(e) => change(() => setPicked(e.target.value))}>
              <option value="">Διάλεξε νόμισμα</option>
              {coins.map((x) => <option key={x.symbol} value={x.symbol}>{x.symbol}</option>)}
            </Select>
          </Field>
          <div>
            <span className="mb-1 block text-xs font-medium text-ink-300" id="how-much">Πόσο θα πουλούσες</span>
            <div className="grid grid-cols-4 gap-2" role="group" aria-labelledby="how-much">
              {SHARES.map((s) => (
                <button
                  key={s}
                  type="button"
                  aria-pressed={share === s}
                  onClick={() => change(() => { setShare(s); setAmount(""); })}
                  className={cx("rounded-lg border px-2 py-2 text-sm", share === s ? "border-gold-500 bg-gold-500/15 text-gold-300" : "border-ink-600 text-ink-200 hover:border-gold-600")}
                >
                  {s === 100 ? "Όλο" : `${s}%`}
                </button>
              ))}
            </div>
            <div className="mt-3">
              <Field label="ή ποσό (€)">
                <Input inputMode="decimal" value={amount} placeholder="π.χ. 50" onChange={(e) => change(() => { setAmount(e.target.value); setShare(null); })} />
              </Field>
            </div>
          </div>
          <Button type="submit" className="sm:mt-6" disabled={act.busy}>{act.busy ? "Υπολογίζω…" : "Υπολόγισε"}</Button>
        </form>
        {act.error && <div className="mt-4"><Alert tone="critical">{act.error}</Alert></div>}
      </Card>
      <div aria-live="polite">{r && r.symbol === coin && <Outcome key={`${r.quantity}${r.net_eur}`} r={r} />}</div>
      <p className="mt-6 text-xs text-ink-400">Ο υπολογισμός δεν αποθηκεύει τίποτα και δεν κάνει ποτέ πώληση. Την κάνεις εσύ στην πλατφόρμα σου και μετά τη γράφεις στο Χαρτοφυλάκιο.</p>
    </>
  );
}

/** How far the year's gain is from the line above which all of it is taxed, before and after this sale. */
function SaleTaxCard({ t }: { t: Extract<SaleTax, { started: true }> }) {
  const free = Number(t.free_eur);
  return (
    <Card title={`Φόρος του ${t.year}`} subtitle="Εκτίμηση από τις κινήσεις σου, όχι φορολογική συμβουλή" actions={<Link href="/tax" className="text-sm text-gold-300 hover:underline">Αναλυτικά →</Link>}>
      <div className="grid gap-4 sm:grid-cols-[1fr_auto_1fr] sm:items-end">
        <div>
          <p className="mb-1.5 text-xs text-ink-400">Κέρδος ως τώρα: <span className="tabular-nums text-ink-200">{money(t.before_eur)}</span></p>
          <ProgressBar value={Math.max(0, Number(t.before_eur))} max={free} label="Κέρδος πριν από την πώληση" />
        </div>
        <span className="hidden text-ink-400 sm:block" aria-hidden>→</span>
        <div>
          <p className="mb-1.5 text-xs text-ink-400">Μετά την πώληση: <span className={cx("tabular-nums", t.crosses ? "text-warn" : "text-ink-200")}>{money(t.after_eur)}</span> από {money(t.free_eur)}</p>
          <ProgressBar value={Math.max(0, Number(t.after_eur))} max={free} label="Κέρδος μετά την πώληση" />
        </div>
      </div>
      <p className="mt-3 text-sm text-ink-200">{Number(t.tax_after_eur) > 0 ? `Φόρος χρονιάς μετά την πώληση: περίπου ${money(t.tax_after_eur)}.` : "Μετά την πώληση δεν βγαίνει φόρος για τη χρονιά."}</p>
    </Card>
  );
}

function Outcome({ r }: { r: Presell }) {
  const unknown = r.net_eur === null;
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // In braces: newer browsers return a promise from it, and React would take that for the clean-up.
    box.current?.scrollIntoView({ block: "nearest", behavior: scrollStyle() });
  }, []);
  return (
    <div className="enter space-y-6">
      <div ref={box} className="grid scroll-mb-24 scroll-mt-20 grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Θα πάρεις περίπου" value={unknown ? "Άγνωστο" : money(r.net_eur)} tone="gold" hint={unknown ? "Λείπει η χρέωση πώλησης της πλατφόρμας" : `Αφού φύγουν ${money(r.costs_eur)} χρεώσεις`} />
        <Stat label="Αποτέλεσμα πώλησης" value={unknown ? "—" : signed(r.result_eur)} tone={unknown ? "default" : tone(r.result_eur)} hint={r.result_pct === null ? `Κόστισε ${money(r.cost_eur)}` : `${percent(r.result_pct)} σε όσα κόστισε, ${money(r.cost_eur)}`} />
        <Stat label="Θα σου μείνουν" value={r.everything ? "Τίποτα" : money(r.left.value_eur)} hint={r.everything ? `Πουλάς όλο το ${r.symbol}` : `${quantity(r.left.quantity)} ${r.symbol}`} />
        <Stat label="Πωλήσεις του μήνα" value={r.month_after_eur === null ? "—" : signed(r.month_after_eur)} tone={r.month_after_eur === null ? "default" : tone(r.month_after_eur)} hint={r.month_eur === null ? "Δεν βγαίνει σύνολο" : `Τώρα είναι ${signed(r.month_eur)}`} />
      </div>
      {r.tax?.started && <SaleTaxCard t={r.tax} />}
      <Card title="Τι να ξέρεις πριν το κάνεις" subtitle={`${quantity(r.quantity)} ${r.symbol} στα ${price(r.price_eur)}, τιμή ${r.price_stale ? "παλιά, " : ""}${athens(r.price_at)}${r.venue_name ? ` · χρεώσεις: ${r.venue_name}` : ""}`}>
        <ul className="space-y-2 text-sm text-ink-200">
          {r.points.map((p) => (
            <li key={p.text} className="flex gap-3">
              <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", DOT[p.level])} aria-hidden />
              <span className="min-w-0 break-words">{p.text}</span>
            </li>
          ))}
        </ul>
        <div className="mt-4 flex flex-wrap gap-x-5 gap-y-2 border-t border-ink-800 pt-3 text-sm">
          <Link href="/guard" className="text-gold-300 hover:underline pointer-coarse:py-1.5">Τα stop μου →</Link>
          <Link href="/journal" className="text-gold-300 hover:underline pointer-coarse:py-1.5">Γράφω γιατί το σκέφτομαι →</Link>
          <Link href="/portfolio" className="text-gold-300 hover:underline pointer-coarse:py-1.5">Χαρτοφυλάκιο →</Link>
        </div>
      </Card>
    </div>
  );
}
