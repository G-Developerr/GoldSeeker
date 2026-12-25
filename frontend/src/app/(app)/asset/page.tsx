"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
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

const INTERVALS = [
  { key: "4h", label: "4 ώρες" },
  { key: "1d", label: "1 ημέρα" },
  { key: "1w", label: "1 εβδομάδα" },
] as const;
type Candles = (typeof INTERVALS)[number]["key"];

/** How far back the chart goes. `fits`: the candles that reach that far and can still be told apart, the best one first. */
const RANGES: { key: string; label: string; days: number | null; fits: Candles[] }[] = [
  { key: "1m", label: "1 μήνας", days: 30, fits: ["4h", "1d"] },
  { key: "3m", label: "3 μήνες", days: 91, fits: ["1d", "4h"] },
  { key: "6m", label: "6 μήνες", days: 182, fits: ["1d", "1w"] },
  { key: "1y", label: "1 χρόνος", days: 365, fits: ["1d", "1w"] },
  { key: "all", label: "Από την αρχή", days: null, fits: ["1w"] },
];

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
              <Level k="Αντίσταση" v={t.resistance_eur} color="bg-warn" />
              <Level k="Στήριξη" v={t.support_eur} color="bg-gain" />
              <Level k="Ακύρωση σεναρίου" v={t.invalidation_eur} color="bg-loss" />
            </dl>
            <p className="mt-3 text-[11px] text-ink-400">Η «ακύρωση» είναι το σημείο όπου το τεχνικό σενάριο παύει να ισχύει, όχι έτοιμο stop-loss.</p>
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
      <Glossary terms={["ema200", "rsi", "support", "invalidation", "spread", "drawdown", "fibonacci", "profile", "funding"]} />
    </>
  );
}

function ChartCard({ id }: { id: string }) {
  const [range, setRange] = useState(RANGES[2]);
  const [interval, setTf] = useState<Candles>("1d");
  const chart = useApi<AssetChart>(`/api/research/assets/${id}/chart?interval=${interval}`);
  const { data, loading } = chart;
  const [fib, setFib] = useState(false);
  const [byPrice, setByPrice] = useState(false);
  const goBack = (r: (typeof RANGES)[number]) => {
    setRange(r);
    if (!r.fits.includes(interval)) setTf(r.fits[0]);
  };
  const candles = (c: Candles) => {
    setTf(c);
    const away = (r: (typeof RANGES)[number]) => Math.abs(RANGES.indexOf(r) - RANGES.indexOf(range));
    setRange(RANGES.filter((r) => r.fits.includes(c)).reduce((x, y) => (away(y) < away(x) ? y : x)));
  };
  const [first, last] = [data?.candles[0], data?.candles.at(-1)];
  const short = first && last && range.days !== null && last.t - first.t < (range.days - 7) * 86_400;
  return (
    <Card
      className="mt-6"
      title="Γράφημα τιμής"
      subtitle={
        data?.pair && data.eur_per_quote
          ? `Κεριά ${data.pair} (Binance) σε €, με ισοτιμία 1 ${data.quote} = ${data.eur_per_quote.toFixed(4).replace(".", ",")} € της τελευταίας σάρωσης · ώρα Ελλάδας`
          : "Κεριά από τη Binance, σε ευρώ"
      }
      actions={
        <div role="group" aria-label="Πόσο πίσω" className="relative flex flex-wrap rounded-lg border border-ink-700 p-0.5 text-xs">
          <Slider at={range.key} />
          {RANGES.map((r) => (
            <button
              key={r.key}
              aria-pressed={range === r}
              data-on={range === r || undefined}
              onClick={() => goBack(r)}
              className={cx("rounded-md px-2.5 py-1 pointer-coarse:py-2", range === r ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}
            >
              {r.label}
            </button>
          ))}
        </div>
      }
    >
      <div className="mb-3 flex flex-wrap items-center gap-2 text-xs">
        <span className="text-ink-400">Κάθε κερί:</span>
        <div role="group" aria-label="Κάθε κερί" className="relative flex rounded-lg border border-ink-700 p-0.5">
          <Slider at={interval} />
          {INTERVALS.map((i) => (
            <button
              key={i.key}
              aria-pressed={interval === i.key}
              data-on={interval === i.key || undefined}
              onClick={() => candles(i.key)}
              className={cx("rounded-md px-2.5 py-1", interval === i.key ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}
            >
              {i.label}
            </button>
          ))}
        </div>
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
          <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Επιπλέον στο γράφημα">
            {([["Fibonacci", fib, setFib, data.fibonacci], ["Όγκος ανά τιμή", byPrice, setByPrice, data.volume_profile]] as const).map(([label, on, set, found]) => (
              <button key={label} type="button" aria-pressed={on} disabled={!found} title={found ? undefined : "Δεν φτάνουν τα στοιχεία"} onClick={() => set(!on)} className={cx("rounded-full border px-3 py-1 text-xs disabled:opacity-40", on ? "border-gold-500 bg-gold-500/10 text-gold-300" : "border-ink-700 text-ink-300 hover:border-ink-500")}>
                {label}
              </button>
            ))}
          </div>
          <PriceChart candles={data.candles} levels={data.levels} fibonacci={fib ? data.fibonacci : null} profile={byPrice ? data.volume_profile : null} days={range.days} />
          {first && (range.days === null || short) && (
            <p className="mt-3 text-sm text-ink-300">
              Οι τιμές ξεκινούν {data.interval === "1w" ? "την εβδομάδα" : "στις"} {shortDay(new Date(first.t * 1000).toISOString())}, όταν άρχισαν οι συναλλαγές του στο Binance. Η πηγή δεν έχει παλιότερες.
              {inPercent(data.candles, range.days) && " Η κλίμακα εδώ είναι σε ποσοστά: ίδιο ύψος σημαίνει ίδιο ποσοστό ανόδου ή πτώσης, για να φαίνονται και τα πρώτα χρόνια."}
            </p>
          )}
          {fib && data.fibonacci && (
            <p className="mt-3 text-sm text-ink-300">
              Fibonacci: η μεγαλύτερη {data.fibonacci.direction === "up" ? "άνοδος" : "πτώση"} στα τελευταία 120 κεριά, από {price(data.fibonacci.direction === "up" ? data.fibonacci.low : data.fibonacci.high)} σε {price(data.fibonacci.direction === "up" ? data.fibonacci.high : data.fibonacci.low)}. Οι γραμμές δείχνουν πόσο μέρος της δόθηκε πίσω.
            </p>
          )}
          {byPrice && data.volume_profile && (
            <p className="mt-3 text-sm text-ink-300">
              Οι περισσότερες συναλλαγές έγιναν γύρω στα {price(data.volume_profile.busiest)}, και το 70% τους από {price(data.volume_profile.area_low)} έως {price(data.volume_profile.area_high)}. Εκτίμηση από τα τελευταία {data.volume_profile.candles} κεριά.
            </p>
          )}
          {(fib || byPrice) && <p className="mt-1 text-xs text-ink-400">Βοηθούν στην ανάγνωση του γραφήματος. Δεν έχει αποδειχθεί ότι προβλέπουν την τιμή, γι᾽ αυτό δεν μπαίνουν σε σκορ ή σήμα.</p>}
          <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-400">
            {EMA_LEGEND.map((e) => (
              <span key={e.key} className="flex items-center gap-1.5">
                <span className="h-0.5 w-4 rounded" style={{ background: e.color }} />
                {e.label}
              </span>
            ))}
            <span className="flex items-center gap-1.5">
              <span className="h-0 w-4 border-t border-dotted border-gain" />
              Στήριξη
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-0 w-4 border-t border-dotted border-warn" />
              Αντίσταση
            </span>
            <span className="flex items-center gap-1.5">
              <span className="h-0 w-4 border-t border-dashed border-loss" />
              Ακύρωση
            </span>
            <span>Κάτω: όγκος συναλλαγών</span>
          </div>
        </Settling>
      ) : (
        <p className="text-sm text-ink-400">{data.reason ?? "Δεν υπάρχει γράφημα."}</p>
      )}
    </Card>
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
