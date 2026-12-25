"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { type ReactNode, Suspense, useEffect, useState } from "react";
import { FlowDays, flowText } from "@/components/flows";
import { FundamentalsView, NewsList, RedFlags } from "@/components/fundamentals";
import { changeTone, StatusBadge } from "@/components/market";
import { EMA_LEGEND, inPercent, PriceChart, Sparkline } from "@/components/price-chart";
import { WatchButton } from "@/components/phase4";
import { DataState, LoadFailed, Settling, Stale, Trouble } from "@/components/data-state";
import { Alert, Badge, Card, PageHeader, Spinner, Stat, cx } from "@/components/ui";
import { EvidenceCard } from "@/components/evidence";
import { FuturesCard } from "@/components/futures";
import { Glance } from "@/components/glance";
import { Slider } from "@/components/motion";
import { athens, change, compactMoney, number1, percent, price, shortDay } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { COMPONENT_LABEL } from "@/lib/labels";
import type { AssetChart, AssetDetail, Fundamentals, NewsResponse } from "@/lib/types";

/** One chart for each stretch of time, one of them open. The size of the candles goes with it (services/charts.py). */
const RANGES: { key: AssetChart["range"]; label: string; title: string; candle: string }[] = [
  { key: "4h", label: "4 ώρες", title: "Οι τελευταίες 4 ώρες", candle: "5 λεπτά" },
  { key: "1d", label: "1 ημέρα", title: "Οι τελευταίες 24 ώρες", candle: "15 λεπτά" },
  { key: "1w", label: "1 εβδομάδα", title: "Οι τελευταίες 7 ημέρες", candle: "1 ώρα" },
  { key: "1m", label: "1 μήνας", title: "Ο τελευταίος μήνας", candle: "4 ώρες" },
  { key: "3m", label: "3 μήνες", title: "Οι τελευταίοι 3 μήνες", candle: "1 ημέρα" },
  { key: "6m", label: "6 μήνες", title: "Οι τελευταίοι 6 μήνες", candle: "1 ημέρα" },
  { key: "1y", label: "1 χρόνος", title: "Ο τελευταίος χρόνος", candle: "1 ημέρα" },
  { key: "all", label: "Από την αρχή", title: "Από την πρώτη ημέρα στο Binance", candle: "1 εβδομάδα" },
];
const RANGE_KEY = "goldseeker:chart-range";
const LIVE_MS = 60_000; // the last hours move on while they are being looked at

function lastRange() {
  let key: string | null = null;
  try {
    key = localStorage.getItem(RANGE_KEY);
  } catch {
    /* not remembered, still works */
  }
  return RANGES.find((r) => r.key === key) ?? RANGES[5];
}

export default function AssetPage() {
  return (
    <Suspense
      fallback={
        <div className="flex justify-center py-20">
          <Spinner />
        </div>
      }
    >
      <AssetView />
    </Suspense>
  );
}

function AssetView() {
  const id = useSearchParams().get("id") ?? "";
  const valid = /^[a-z0-9][a-z0-9-]{0,119}$/.test(id);
  const list = useApi<{ coingecko_id: string }[]>("/api/watchlist");
  const watched = !!list.data?.some((w) => w.coingecko_id === id);
  const page = useApi<AssetDetail>(valid ? `/api/research/assets/${id}` : null);
  const { data: a, error, loading } = page;

  if (!valid) return <Alert tone="warning">Δεν επιλέχθηκε νόμισμα. Διάλεξε ένα από την Αγορά ή το Κέντρο Έρευνας.</Alert>;
  if (loading && !a) {
    return (
      <div className="flex justify-center py-20">
        <Spinner />
      </div>
    );
  }
  if (!a) {
    return (
      <>
        <PageHeader title="Νόμισμα" />
        {error ? <LoadFailed of={page} /> : <Alert tone="warning">Δεν βρέθηκε.</Alert>}
        <p className="mt-4 text-sm">
          <Link href="/market" className="text-gold-400 hover:underline">
            ← Πίσω στην Αγορά
          </Link>
        </p>
      </>
    );
  }

  const t = a.technical;
  // Cycles where the coin was filtered have no score: they are left out, never drawn as 0.
  const scores = a.history.map((h) => h.technical_score).filter((v): v is number => v != null);
  return (
    <>
      <Stale of={page} />
      <div className="mb-2 text-xs">
        <Link href="/market" className="text-ink-400 hover:text-gold-300">
          ← Αγορά
        </Link>
      </div>
      <PageHeader
        title={`${a.symbol} · ${a.name}`}
        subtitle={`Από τη σάρωση ${athens(a.cycle_started_at)}${a.rank ? ` · #${a.rank} σε κεφαλαιοποίηση` : ""}`}
        actions={
          <span className="flex flex-wrap items-center gap-2">
            <Link href={`/check?coin=${encodeURIComponent(a.coingecko_id)}`} className="rounded-lg bg-gold-500 px-3 py-1.5 text-sm font-medium text-ink-950 hover:bg-gold-400">
              Πριν αγοράσεις
            </Link>
            <WatchButton key={String(watched)} coingeckoId={a.coingecko_id} watched={watched} />
            {a.stage === "filtered" && !a.status ? <Badge>{a.reasons_el[0] ?? "Φιλτραρίστηκε"}</Badge> : <StatusBadge s={a.status} reasons={a.reasons} />}
          </span>
        }
      />

      <div className="grid gap-4 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Τιμή" value={price(a.price_eur)} hint={`CoinGecko · ${athens(a.price_retrieved_at)}`} />
        <Stat
          label="Μεταβολή"
          value={<span className={changeTone(a.change_24h_pct)}>{change(a.change_24h_pct)}</span>}
          hint={
            <>
              24 ώρες · 7 ημέρες <span className={changeTone(a.change_7d_pct)}>{change(a.change_7d_pct)}</span>
            </>
          }
        />
        <Stat label="Κεφαλαιοποίηση" value={compactMoney(a.market_cap_eur)} hint={`Όγκος 24ω ${compactMoney(a.volume_24h_eur)}`} />
        <Stat
          label="Τεχνικό σκορ"
          tone="gold"
          value={t?.sufficient_data ? (a.technical_score ?? "—") : "—"}
          hint={a.data_quality != null ? `ποιότητα δεδομένων ${a.data_quality}%` : "δεν αναλύθηκε"}
        />
      </div>

      <Glance lines={a.glance} />
      <ChartCard key={a.coingecko_id} id={a.coingecko_id} />

      {t && (
        <div className="mt-6 grid gap-4 lg:grid-cols-3">
          <Card title="Βαθμολογία" subtitle="Από τι αποτελείται το τεχνικό σκορ">
            <div className="space-y-2">
              {!t.sufficient_data && <p className="text-xs text-warn">Λίγο ιστορικό τιμών: δεν βαθμολογείται ακόμα.</p>}
              {Object.entries(COMPONENT_LABEL).map(([k, { label, max }]) => (
                <div key={k} className="flex items-center gap-2 text-xs">
                  <span className="w-12 text-ink-400">{label}</span>
                  <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-700">
                    <div className="h-full origin-left animate-grow rounded-full bg-gold-500" style={{ width: `${((t.components[k] ?? 0) / max) * 100}%` }} />
                  </div>
                  <span className="w-10 text-right tabular-nums text-ink-300">
                    {t.sufficient_data ? `${t.components[k] ?? 0}/${max}` : "—"}
                  </span>
                </div>
              ))}
            </div>
            {scores.length > 1 && (
              <div className="mt-4">
                <div className="mb-1 text-[11px] text-ink-400">Σκορ στις τελευταίες {scores.length} σαρώσεις με ανάλυση</div>
                <Sparkline points={scores} width={260} height={40} />
              </div>
            )}
          </Card>
          <Card title="Επίπεδα" subtitle="Σημεία αναφοράς, όχι εντολές">
            <dl className="space-y-1.5 text-sm">
              <Level k="Πάνω όριο (αντίσταση)" v={t.resistance_eur} color="bg-warn" />
              <Level k="Στήριξη" v={t.support_eur} color="bg-gain" />
              <Level k="Κάτω όριο (ακύρωση)" v={t.invalidation_eur} color="bg-loss" />
            </dl>
            <p className="mt-3 text-[11px] text-ink-400">Κάτω από το κάτω όριο χαλάει η καλή εικόνα του νομίσματος. Δεν είναι έτοιμο stop-loss.</p>
          </Card>
          <Card title="Δείκτες">
            <dl className="space-y-1.5 text-sm">
              <Ind k="RSI 14" v={number1(t.rsi_14)} />
              <Ind k="Μεταβλητότητα (ετήσια)" v={t.volatility_annual_pct != null ? `${number1(t.volatility_annual_pct)}%` : "—"} />
              <Ind k="Μέγ. πτώση 90 ημ." v={t.max_drawdown_90d_pct != null ? `${number1(t.max_drawdown_90d_pct)}%` : "—"} />
              <Ind k="Μεταβολή 30 ημ." v={change(t.change_30d_pct)} />
              <Ind k="Μεταβολή 90 ημ." v={change(t.change_90d_pct)} />
              <Ind k="Τάση 4 ωρών" v={t.trend_4h_up == null ? "—" : t.trend_4h_up ? "Ανοδική" : "Πτωτική"} />
              <Ind k="Spread (Binance)" v={t.spread_pct != null ? `${t.spread_pct.toFixed(3).replace(".", ",")}%` : "μόνο για υποψήφιους"} />
            </dl>
          </Card>
        </div>
      )}

      {t?.flow && (
        <Card className="mt-6" title="Ποιος πιέζει την τιμή" subtitle="Κάθε ημέρα του μήνα: ποιος βιάστηκε περισσότερο στο Binance, αγοραστές ή πωλητές.">
          <FlowDays days={t.flow.days} until={t.flow.as_of} />
          <p className="mt-3 text-sm text-ink-200">
            {flowText(t.flow)} Αυτή την εβδομάδα οι αγοραστές ήταν το {percent(t.flow.buyers_pct)} του όγκου, με συνηθισμένο το {percent(t.flow.usual_pct)}.
          </p>
          <p className="mt-1 text-xs text-ink-400">
            Δεν προβλέπει τι θα γίνει μετά. <Link href="/smart-money" className="text-gold-400 hover:underline">Γιατί, και όλα τα νομίσματα →</Link>
          </p>
        </Card>
      )}

      <EvidenceCard e={a.evidence} className="mt-6" />
      <FuturesCard f={a.futures} className="mt-6" />
      <FundamentalsSection key={`f:${a.coingecko_id}`} id={a.coingecko_id} />
      <AssetNews key={`n:${a.symbol}`} symbol={a.symbol} />
      <Glossary terms={["ema200", "rsi", "support", "high", "low", "spread", "drawdown", "fibonacci", "profile", "funding"]} />
    </>
  );
}

function ChartCard({ id }: { id: string }) {
  const [range, setRange] = useState(lastRange);
  const chart = useApi<AssetChart>(`/api/research/assets/${id}/chart?range=${range.key}`);
  const { data, loading, reload } = chart;
  const [fib, setFib] = useState(false);
  const [byPrice, setByPrice] = useState(false);
  const live = range.key === "4h" || range.key === "1d";
  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => !document.hidden && void reload(), LIVE_MS);
    return () => window.clearInterval(timer);
  }, [live, reload]);

  function pick(r: (typeof RANGES)[number]) {
    setRange(r);
    try {
      localStorage.setItem(RANGE_KEY, r.key);
    } catch {
      /* not remembered, still works */
    }
  }

  const s = data?.summary;
  const last = data?.candles.at(-1);
  const step = data && data.candles.length > 1 ? data.candles[1].t - data.candles[0].t : 0;
  const days = data?.span_s ? data.span_s / 86_400 : null;
  return (
    <Card className="mt-6" title="Γράφημα τιμής" subtitle={`${range.title}. Κάθε κερί είναι ${range.candle}.`}>
      <div role="group" aria-label="Διάστημα" className="relative mb-4 grid grid-cols-4 rounded-lg border border-ink-700 p-0.5 text-xs sm:inline-flex sm:max-w-full sm:flex-wrap">
        <Slider at={range.key} />
        {RANGES.map((r) => (
          <button
            key={r.key}
            type="button"
            aria-pressed={range === r}
            data-on={range === r || undefined}
            onClick={() => pick(r)}
            className={cx("rounded-md px-1 py-1.5 sm:px-3 pointer-coarse:py-2.5", range === r ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}
          >
            {r.key === "all" ? <><span className="sm:hidden">Όλα</span><span className="hidden sm:inline">{r.label}</span></> : r.label}
          </button>
        ))}
      </div>
      {data && <Stale of={chart} />}
      {loading && !data ? (
        <div className="grid h-[420px] place-items-center">
          <Spinner />
        </div>
      ) : !data ? (
        <LoadFailed of={chart} />
      ) : data.available ? (
        <Settling of={chart}>
          {s && (
            <dl className="mb-3 flex flex-wrap justify-between gap-x-3 gap-y-1 text-sm sm:justify-start sm:gap-x-6" aria-label="Στο διάστημα">
              <Of k="Μεταβολή" v={<span className={changeTone(s.change_pct)}>{change(s.change_pct)}</span>} />
              <Of k="Πιο χαμηλά" v={price(s.low)} />
              <Of k="Πιο ψηλά" v={price(s.high)} />
            </dl>
          )}
          {last && step > 0 && late(last.t, step) && (
            <div className="mb-3"><Alert tone="warning">Η πηγή δεν έχει νεότερες τιμές. Το τελευταίο κερί είναι της {athens(new Date(last.t * 1000).toISOString())}.</Alert></div>
          )}
          <PriceChart candles={data.candles} levels={data.levels} fibonacci={fib ? data.fibonacci : null} profile={byPrice ? data.volume_profile : null} days={days} />
          {s && !s.whole && (
            <p className="mt-3 text-sm text-ink-300">
              Οι τιμές ξεκινούν {data.interval === "1w" ? "την εβδομάδα" : "στις"} {shortDay(new Date(s.from * 1000).toISOString())}, όταν άρχισαν οι συναλλαγές του στο Binance. Η πηγή δεν έχει παλιότερες.
              {inPercent(data.candles, days) && " Η κλίμακα εδώ είναι σε ποσοστά: ίδιο ύψος σημαίνει ίδιο ποσοστό ανόδου ή πτώσης, για να φαίνονται και τα πρώτα χρόνια."}
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-400">
            {EMA_LEGEND.filter((e) => last?.[e.key] != null).map((e) => (
              <span key={e.key} className="flex items-center gap-1.5">
                <span className="h-0.5 w-4 rounded" style={{ background: e.color }} />
                {e.label}
              </span>
            ))}
            <span>Κάτω: όγκος συναλλαγών</span>
          </div>
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-ink-800 pt-4 text-xs" role="group" aria-label="Επιπλέον στο γράφημα">
            <span className="text-ink-400">Δείξε και:</span>
            {([["Fibonacci", fib, setFib, data.fibonacci], ["Όγκος ανά τιμή", byPrice, setByPrice, data.volume_profile]] as const).map(([label, on, set, found]) => (
              <button key={label} type="button" aria-pressed={on && !!found} disabled={!found} title={found ? undefined : "Σε αυτό το διάστημα τα στοιχεία είναι λίγα ή η κίνηση πολύ μικρή"} onClick={() => set(!on)} className={cx("rounded-full border px-3 py-1 disabled:opacity-40 pointer-coarse:py-2", on && found ? "border-gold-500 bg-gold-500/10 text-gold-300" : "border-ink-700 text-ink-300 hover:border-ink-500")}>
                {label}
              </button>
            ))}
          </div>
          {fib && data.fibonacci && (
            <p className="mt-3 text-sm text-ink-300">
              Fibonacci: η μεγαλύτερη {data.fibonacci.direction === "up" ? "άνοδος" : "πτώση"} στο διάστημα, από {price(data.fibonacci.direction === "up" ? data.fibonacci.low : data.fibonacci.high)} σε {price(data.fibonacci.direction === "up" ? data.fibonacci.high : data.fibonacci.low)}. Οι γραμμές δείχνουν πόσο μέρος της δόθηκε πίσω.
            </p>
          )}
          {byPrice && data.volume_profile && (
            <p className="mt-3 text-sm text-ink-300">
              Οι περισσότερες συναλλαγές έγιναν γύρω στα {price(data.volume_profile.busiest)}, και το 70% τους από {price(data.volume_profile.area_low)} έως {price(data.volume_profile.area_high)}. Εκτίμηση από τα {data.volume_profile.candles} κεριά του διαστήματος.
            </p>
          )}
          {((fib && data.fibonacci) || (byPrice && data.volume_profile)) && <p className="mt-1 text-xs text-ink-400">Βοηθούν στην ανάγνωση του γραφήματος. Δεν έχει αποδειχθεί ότι προβλέπουν την τιμή, γι᾽ αυτό δεν μπαίνουν σε σκορ ή σήμα.</p>}
          <p className="mt-3 text-[11px] text-ink-400">
            Πηγή: Binance, {data.pair}
            {data.quote && data.quote !== "EUR" && data.eur_per_quote ? `. Όλες οι τιμές έγιναν ευρώ με την ισοτιμία της τελευταίας σάρωσης (1 ${data.quote} = ${data.eur_per_quote.toFixed(4).replace(".", ",")} €), άρα η μεταβολή είναι απέναντι στο ${data.quote}` : ""}. Ώρα Ελλάδας.
            <span className="pointer-coarse:hidden"> Σύρε το γράφημα για παλιότερα, Ctrl και ροδέλα για μεγέθυνση.</span>
          </p>
        </Settling>
      ) : (
        <p className="text-sm text-ink-400">{data.reason ?? "Δεν υπάρχει γράφημα."}</p>
      )}
    </Card>
  );
}

/** The newest candle should have ended by now, and the one after it too. */
const late = (opened: number, step: number) => Date.now() / 1000 - opened > 2 * step + 600;

function Of({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="sm:flex sm:items-baseline sm:gap-2">
      <dt className="text-xs text-ink-400">{k}</dt>
      <dd className="tabular-nums text-ink-100">{v}</dd>
    </div>
  );
}

function FundamentalsSection({ id }: { id: string }) {
  const page = useApi<Fundamentals>(`/api/research/assets/${id}/fundamentals`);
  const { data, loading } = page;
  return (
    <section className="mt-8">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-semibold">Θεμελιώδη</h2>
        {data && <RedFlags flags={data.red_flags.filter((f) => f.severity === "critical")} />}
      </div>
      {loading && !data ? (
        <div className="flex items-center gap-3 text-sm text-ink-400">
          <Spinner /> Συλλογή στοιχείων από CoinGecko, DeFiLlama και GitHub… (την πρώτη φορά παίρνει λίγα δευτερόλεπτα)
        </div>
      ) : (
        <>
          <Trouble of={page} />
          {data && <FundamentalsView f={data} />}
        </>
      )}
    </section>
  );
}

function AssetNews({ symbol }: { symbol: string }) {
  const news = useApi<NewsResponse>(`/api/news?symbol=${encodeURIComponent(symbol)}&limit=10`);
  return (
    <Card className="mt-6" title={`Ειδήσεις για ${symbol}`} subtitle="Από επίσημα RSS ειδησεογραφικών sites. Οι τίτλοι είναι στα αγγλικά.">
      <DataState of={news}>{(d) => <NewsList items={d.items} />}</DataState>
      <p className="mt-3 text-xs">
        <Link href="/news" className="text-gold-400 hover:underline">
          Όλες οι ειδήσεις →
        </Link>
      </p>
    </Card>
  );
}

function Level({ k, v, color }: { k: string; v: number | null | undefined; color: string }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <dt className="flex items-center gap-2 text-ink-400">
        <span className={cx("h-2 w-2 rounded-full", color)} />
        {k}
      </dt>
      <dd className="tabular-nums">{price(v)}</dd>
    </div>
  );
}

function Ind({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-ink-400">{k}</dt>
      <dd className="tabular-nums">{v}</dd>
    </div>
  );
}
