"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type FormEvent, Suspense, useRef, useState } from "react";
import { EvidenceCard } from "@/components/evidence";
import { Glossary } from "@/components/glossary";
import { BeforeSelling } from "@/components/presell";
import { Skeleton, Slider } from "@/components/motion";
import { WaitCard, WaitHistory } from "@/components/waits";
import { Alert, Button, Card, cx, Field, Input, PageHeader, Select, Stat } from "@/components/ui";
import { ApiError, post } from "@/lib/api";
import { athens, money, percent, price, quantity, sign } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { readAmount } from "@/lib/numbers";
import type { AssetRow, Precheck } from "@/lib/types";

const QUICK = ["25", "50", "100"];
const LIGHT = { no: "bg-loss", careful: "bg-warn", ok: "bg-gain" };
const FRAME = { no: "border-loss/60", careful: "border-warn/60", ok: "border-gain/60" };
const GROUPS = [
  { level: "stop", title: "Το σταματάει", dot: "bg-loss" },
  { level: "warn", title: "Θέλει προσοχή", dot: "bg-warn" },
  { level: "unknown", title: "Δεν το ξέρουμε", dot: "bg-ink-400" },
  { level: "ok", title: "Εντάξει", dot: "bg-gain" },
] as const;

export default function Page() {
  return (
    <Suspense fallback={<Skeleton />}>
      <Before />
    </Suspense>
  );
}

const SIDES = [
  { sell: false, label: "Αγορά", href: "/check" },
  { sell: true, label: "Πώληση", href: "/check?sell=" },
];

/** One page, two questions: what a purchase risks, what a sale leaves. */
function Before() {
  const asked = useSearchParams();
  const symbol = asked.get("sell");
  const selling = symbol !== null;
  return (
    <>
      <PageHeader
        title={selling ? "Πριν πουλήσεις" : "Πριν αγοράσεις"}
        subtitle={selling ? "Διάλεξε τι και πόσο. Σου λέω τι θα πάρεις μετά τις χρεώσεις, τι κερδίζεις ή χάνεις και τι σου μένει." : "Διάλεξε νόμισμα και ποσό. Τα βλέπω δίπλα στα όριά σου, στην έρευνα και στις χρεώσεις, και σου λέω τι βρήκα."}
      />
      <nav aria-label="Αγορά ή πώληση" className="relative mb-6 inline-grid grid-cols-2 gap-1 rounded-lg border border-ink-700 bg-ink-900 p-1">
        <Slider at={String(selling)} />
        {SIDES.map((s) => (
          <Link key={s.label} href={s.href} onClick={(e) => s.sell === selling && e.preventDefault()} aria-current={s.sell === selling ? "page" : undefined} data-on={s.sell === selling || undefined} className={cx("rounded-md px-6 py-1.5 text-center text-sm pointer-coarse:py-2.5", s.sell === selling ? "font-medium text-gold-300" : "text-ink-300 hover:text-ink-100")}>
            {s.label}
          </Link>
        ))}
      </nav>
      {selling ? <BeforeSelling key={symbol} asked={symbol.toUpperCase()} /> : <CheckPage />}
    </>
  );
}

const tone = (v: string | number | null) => ({ "1": "gain", "0": "default", "-1": "loss" } as const)[sign(v)];

/** Red on top, green at the bottom, like in the street. The title next to it says the same in words. */
function TrafficLight({ on }: { on: Precheck["verdict"] }) {
  return (
    <span className="flex shrink-0 flex-col gap-1.5 rounded-xl border border-ink-600 bg-ink-950 p-2" aria-hidden>
      {(["no", "careful", "ok"] as const).map((k) => (
        <span key={k} className={cx("h-5 w-5 rounded-full", k === on ? LIGHT[k] : "bg-ink-700")} />
      ))}
    </span>
  );
}

function CheckPage() {
  const asked = useSearchParams().get("coin") ?? "";
  const market = useApi<{ assets: AssetRow[] }>("/api/market/overview");
  const [picked, setPicked] = useState<string | null>(null);
  const [amount, setAmount] = useState("");
  const [r, setR] = useState<Precheck | null>(null);
  const act = useAction();
  const turn = useRef(0);
  const coin = picked ?? asked;
  const assets = [...(market.data?.assets ?? [])].sort((a, b) => a.symbol.localeCompare(b.symbol));

  async function check() {
    if (!coin) return act.setError("Διάλεξε νόμισμα.");
    const value = readAmount(amount);
    if (!value) return act.setError("Γράψε ένα ποσό σε ευρώ, π.χ. 50.");
    if (/\.\d{3,}$/.test(value)) return act.setError("Το ποσό παίρνει έως δύο δεκαδικά, π.χ. 50,25.");
    const mine = ++turn.current;
    await act.run(async () => {
      try {
        const answer = await post<Precheck>("/api/check", { coingecko_id: coin, amount_eur: value });
        if (mine === turn.current) setR(answer);
      } catch (err) {
        // About a coin or amount that is no longer on the screen: not worth a message, unless signed out.
        if (mine === turn.current || (err instanceof ApiError && err.status === 401)) throw err;
      }
    });
  }
  // An answer never stays on the screen next to a different coin or amount.
  const change = (f: () => void) => {
    f();
    turn.current++;
    setR(null);
    act.setError(null);
  };

  return (
    <>
      <Card className="mb-6">
        <form onSubmit={(e: FormEvent) => { e.preventDefault(); void check(); }} className="grid gap-4 sm:grid-cols-[2fr_1fr_auto] sm:items-start">
          <Field label="Νόμισμα" hint={market.data && assets.length === 0 ? "Τρέξε πρώτα μια έρευνα από το Κέντρο Έρευνας." : undefined}>
            <Select value={coin} onChange={(e) => change(() => setPicked(e.target.value))}>
              <option value="">Διάλεξε νόμισμα</option>
              {asked && !assets.some((a) => a.coingecko_id === asked) && <option value={asked}>{asked}</option>}
              {assets.map((a) => (
                <option key={a.coingecko_id} value={a.coingecko_id}>{a.symbol} · {a.name}</option>
              ))}
            </Select>
          </Field>
          <div>
            <Field label="Ποσό (€)">
              <Input inputMode="decimal" value={amount} placeholder="π.χ. 50" onChange={(e) => change(() => setAmount(e.target.value))} />
            </Field>
            <div className="mt-2 flex gap-2">
              {QUICK.map((q) => (
                <button key={q} type="button" onClick={() => change(() => setAmount(q))} className="rounded-full border border-ink-600 px-3 py-1 text-xs text-ink-200 hover:border-gold-600">
                  {q} €
                </button>
              ))}
            </div>
          </div>
          <Button type="submit" className="sm:mt-6" disabled={act.busy}>{act.busy ? "Ελέγχω…" : "Έλεγξέ το"}</Button>
        </form>
        {act.error && <div className="mt-4"><Alert tone="critical">{act.error}</Alert></div>}
      </Card>

      {market.error && <div className="mb-6"><Alert tone="warning">Δεν φορτώθηκε η λίστα νομισμάτων: {market.error}</Alert></div>}
      <div aria-live="polite">{r && r.coingecko_id === coin && <Answer r={r} again={check} />}</div>
      <p className="mt-6 text-xs text-ink-400">Ο έλεγχος δεν αποθηκεύει το ποσό, δεν το στέλνει πουθενά και δεν κάνει ποτέ αγορά. Η απόφαση είναι πάντα δική σου.</p>
      <WaitHistory />
      <Glossary terms={["stop", "ema200", "veto", "spread", "drawdown"]} />
    </>
  );
}

function Answer({ r, again }: { r: Precheck; again: () => Promise<void> }) {
  const n = r.numbers;
  const coin = encodeURIComponent(r.coingecko_id);
  return (
    <div className="space-y-6">
      <Card className={FRAME[r.verdict]}>
        <div className="flex items-center gap-5">
          <TrafficLight on={r.verdict} />
          <div>
            <div className="text-xs text-ink-400">{r.symbol} · {money(r.amount_eur)}</div>
            <h2 className="text-2xl font-semibold">{r.title}</h2>
            <p className="mt-1 text-sm text-ink-300">{r.text}</p>
          </div>
        </div>
      </Card>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="Μέγιστο ποσό τώρα" value={money(r.allowed_eur)} tone="gold" hint={Number(r.allowed_eur) > 0 ? "Από τα όρια που ενέκρινες" : "Τα όριά σου δεν αφήνουν αγορά τώρα"} />
        <Stat label="Αν πέσει ως το stop" value={n.known ? money(n.at_stop_eur) : "—"} tone={n.known ? tone(n.at_stop_eur) : "default"} hint={r.stop_eur ? `Stop στα ${price(r.stop_eur)}` : "Δεν υπάρχει επίπεδο ακύρωσης"} />
        <Stat label="Αν φτάσει στην αντίσταση" value={n.known ? money(n.at_target_eur) : "—"} tone={n.known ? tone(n.at_target_eur) : "default"} hint={r.target_eur ? `Αντίσταση στα ${price(r.target_eur)}` : "Δεν υπάρχει γνωστή αντίσταση"} />
        <Stat
          label="Χρεώσεις (αγορά και πώληση)"
          value={n.known ? money(n.round_trip_cost_eur) : "Άγνωστες"}
          hint={n.known ? `Βγαίνεις στα ίσα με άνοδο ${percent(n.breakeven_move_pct)}${n.spread_included ? "" : ", χωρίς το spread"}` : "Συμπλήρωσε τις χρεώσεις στις Πλατφόρμες Αγοράς"}
        />
      </div>

      <WaitCard r={r} onChanged={again} />

      <div className="grid gap-4 lg:grid-cols-2">
        {GROUPS.map((g) => {
          const mine = r.points.filter((p) => p.level === g.level);
          if (mine.length === 0) return null;
          return (
            <Card key={g.level} title={g.title}>
              <ul className="space-y-2 text-sm text-ink-200">
                {mine.map((p) => (
                  <li key={p.text} className="flex gap-3">
                    <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", g.dot)} aria-hidden />
                    <span className="min-w-0 break-words">{p.text}</span>
                  </li>
                ))}
              </ul>
            </Card>
          );
        })}
      </div>

      <EvidenceCard e={r.evidence} />

      <Card title="Τι μπορείς να κάνεις τώρα" subtitle={`Τιμή ${price(r.price_eur)} από τη σάρωση ${athens(r.price_at)}${r.quantity ? ` · ${money(r.amount_eur)} είναι περίπου ${quantity(r.quantity)} ${r.symbol}` : ""}`}>
        <div className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
          {r.can_journal && <Link href={`/paper?coin=${coin}`} className="text-gold-300 hover:underline">Δοκίμασέ το με εικονικά χρήματα →</Link>}
          {r.can_journal && <Link href={`/journal?skip=${coin}`} className="text-gold-300 hover:underline">Δεν το αγοράζω, γράφω γιατί →</Link>}
          <Link href={`/asset?id=${coin}`} className="text-gold-300 hover:underline">Δες το {r.symbol} αναλυτικά →</Link>
          <Link href="/risk" className="text-gold-300 hover:underline">Τα όριά μου →</Link>
          <Link href="/finance" className="text-gold-300 hover:underline">Οικονομικό Προφίλ →</Link>
        </div>
      </Card>
    </div>
  );
}
