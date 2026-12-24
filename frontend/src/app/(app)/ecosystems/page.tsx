"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { LoadFailed, Stale } from "@/components/data-state";
import { Glossary } from "@/components/glossary";
import { changeTone } from "@/components/market";
import { Sparkline } from "@/components/price-chart";
import { Skeleton, Slider } from "@/components/motion";
import { Alert, Badge, Button, Card, cx, PageHeader, Stat } from "@/components/ui";
import { post } from "@/lib/api";
import { athens, change, compactDollars, compactMoney, count, number } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { Landscape, Network, Picture, Sector } from "@/lib/types";

const TREND = {
  growing: { label: "Μεγαλώνει", tone: "gain" },
  shrinking: { label: "Μικραίνει", tone: "loss" },
  steady: { label: "Σταθερό", tone: "default" },
  mixed: { label: "Ανάμεικτα", tone: "gold" },
} as const;
const SPAN = { week: "7 ημέρες", month: "30 ημέρες" } as const;

function Pct({ v }: { v: number | null }) {
  return <span className={cx("tabular-nums", changeTone(v))}>{change(v)}</span>;
}

/** When the figures were read; or why there are none. */
function State({ p, busy }: { p: Picture<unknown>; busy: boolean }) {
  if (!p.data) return <p className="text-sm text-ink-400">{busy ? "Μαζεύονται τα στοιχεία. Παίρνει λίγα λεπτά." : p.failed ? "Η πηγή δεν απάντησε. Θα ξαναδοκιμάσει μόνη της σε μία ώρα." : "Δεν υπάρχουν ακόμη στοιχεία."}</p>;
  return (
    <p className={cx("mt-3 text-xs", p.old ? "text-warn" : "text-ink-400")}>
      Ενημέρωση {athens(p.retrieved_at)}{p.failed ? ". Η τελευταία προσπάθεια απέτυχε, γι᾽ αυτό βλέπεις τα προηγούμενα" : ""}
    </p>
  );
}

function NetworkCard({ n, coin }: { n: Network; coin?: { symbol: string; change_7d_pct: number | null } }) {
  const trend = n.trend && TREND[n.trend];
  return (
    <li className="enter flex min-w-0 flex-col gap-3 rounded-xl border border-ink-700 bg-ink-900/80 p-4">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate font-semibold text-ink-100">{n.name}</div>
          <div className="text-xs text-ink-400">
            {coin && n.coin_id ? <>Χρεώσεις σε <Link href={`/asset?id=${n.coin_id}`} className="text-gold-400 hover:underline">{coin.symbol}</Link></> : "Κλειδωμένα χρήματα"}
          </div>
        </div>
        {trend ? <Badge tone={trend.tone}>{trend.label}</Badge> : <Badge>Λείπουν στοιχεία</Badge>}
      </div>
      <div className="flex items-end justify-between gap-3">
        <span className="text-xl font-semibold tabular-nums text-ink-100">{compactDollars(n.tvl_usd)}</span>
        <Sparkline points={n.history} width={110} height={32} />
      </div>
      <dl className="grid grid-cols-3 gap-2 text-xs">
        {([["Κλειδωμένα", n.tvl_30d_pct, null], ["Συναλλαγές", n.volume_30d_pct, n.volume_30d_usd], ["Έσοδα από χρεώσεις", n.fees_30d_pct, n.fees_30d_usd]] as const).map(([k, pct, usd]) => (
          <div key={k}>
            <dt className="text-ink-400">{k}</dt>
            <dd className="mt-0.5 text-sm"><Pct v={pct} /></dd>
            {usd != null && <dd className="tabular-nums text-ink-400">{compactDollars(usd)}</dd>}
          </div>
        ))}
      </dl>
    </li>
  );
}

function SectorRow({ s, name, span, scale, coins }: { s: Sector; name: string; span: keyof typeof SPAN; scale: number; coins: Landscape["coins"] }) {
  const v = span === "week" ? s.change_7d_pct : s.change_30d_pct;
  const width = v == null ? 0 : Math.min(50, (Math.abs(v) / scale) * 50);
  return (
    <li className="border-t border-ink-800 py-3 first:border-0 first:pt-0">
      <div className="flex items-baseline justify-between gap-3">
        <span className="min-w-0 truncate text-sm font-medium text-ink-100">{name}</span>
        <span className="shrink-0 text-sm"><Pct v={v} /></span>
      </div>
      <div className="relative mt-1.5 h-2 rounded-full bg-ink-800" aria-hidden>
        <span className="absolute inset-y-0 left-1/2 w-px bg-ink-600" />
        <span className={cx("absolute inset-y-0 rounded-full transition-[width,left] duration-500", (v ?? 0) >= 0 ? "bg-gain" : "bg-loss")} style={{ left: (v ?? 0) >= 0 ? "50%" : `${50 - width}%`, width: `${width}%` }} />
      </div>
      <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-ink-400">
        <span>Ανέβηκαν {s.rising_7d} από {s.counted_7d} σε 7 ημέρες</span>
        <span>Αξία {compactMoney(s.cap_eur)}</span>
        {s.best.length > 0 && <span>
          Μεγαλύτερη άνοδος μήνα:{" "}
          {s.best.map((b, i) => (
            <span key={b.id}>{i > 0 && ", "}{coins[b.id] ? <Link href={`/asset?id=${b.id}`} className="text-gold-400 hover:underline">{b.symbol}</Link> : b.symbol} {change(b.change_30d_pct)}</span>
          ))}
        </span>}
      </div>
    </li>
  );
}

export default function EcosystemsPage() {
  const page = useApi<Landscape>("/api/market/landscape");
  const { data, loading, reload, setData } = page;
  const act = useAction();
  const [span, setSpan] = useState<keyof typeof SPAN>("week");
  const busy = data?.refreshing ?? false;
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(() => void reload(), 10_000);
    return () => clearInterval(t);
  }, [busy, reload]);
  if (loading && !data) return <Skeleton />;
  if (!data) return <LoadFailed of={page} />;

  const eth = data.eth_btc.data;
  const of = (s: Sector) => (span === "week" ? s.change_7d_pct : s.change_30d_pct);
  const sectors = [...(data.sectors.data ?? [])].sort((a, b) => (of(b) ?? -1e9) - (of(a) ?? -1e9));
  const scale = Math.max(5, ...sectors.map((s) => Math.abs(of(s) ?? 0)));
  const missing = Object.keys(data.sector_names).length - sectors.length;
  const place = eth ? Math.round(((eth.ratio - eth.low_1y) / (eth.high_1y - eth.low_1y || 1)) * 100) : 0;

  async function refresh() {
    const r = await act.run(() => post<Landscape>("/api/market/landscape/refresh"));
    if (r) setData(r);
  }

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Οικοσυστήματα & κλάδοι"
        subtitle="Πού πηγαίνουν τα χρήματα: ποια δίκτυα μεγαλώνουν, ποιοι κλάδοι ανεβαίνουν και πώς στέκεται το Ethereum απέναντι στο Bitcoin."
        actions={<Button variant="ghost" onClick={refresh} disabled={busy || act.busy}>{busy ? "Ανανεώνεται…" : "Ανανέωση τώρα"}</Button>}
      />
      {act.error && <div className="mb-4"><Alert tone="critical">{act.error}</Alert></div>}
      <div className="space-y-6">
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Ethereum απέναντι στο Bitcoin" subtitle="Πόσο Bitcoin αξίζει ένα Ethereum. Όταν ανεβαίνει, συνήθως τα πάνε καλύτερα και τα μικρότερα νομίσματα.">
            {eth && (
              <>
                <div className="flex flex-wrap items-end justify-between gap-3">
                  <span className="text-2xl font-semibold tabular-nums text-ink-100">{number(eth.ratio, 5)}</span>
                  <Sparkline points={eth.history} width={180} height={44} />
                </div>
                <dl className="mt-3 grid grid-cols-3 gap-2 text-sm">
                  {([["7 ημέρες", eth.change_7d_pct], ["30 ημέρες", eth.change_30d_pct], ["90 ημέρες", eth.change_90d_pct]] as const).map(([k, v]) => (
                    <div key={k}><dt className="text-xs text-ink-400">{k}</dt><dd><Pct v={v} /></dd></div>
                  ))}
                </dl>
                <p className="mt-3 text-sm text-ink-300">
                  {eth.above_ema200 == null ? "" : eth.above_ema200 ? "Πάνω από τον μέσο όρο των 200 ημερών. " : "Κάτω από τον μέσο όρο των 200 ημερών. "}
                  Στον τελευταίο χρόνο βρίσκεται στο {place}% της απόστασης από το χαμηλότερο ως το υψηλότερο.
                </p>
              </>
            )}
            <State p={data.eth_btc} busy={busy} />
          </Card>
          <Card title="Πόσα κερδίζουν το Bitcoin" subtitle="Από τα νομίσματα που ανέλυσε η τελευταία σάρωση, σε 30 ημέρες.">
            {data.breadth ? (
              <>
                <Stat label="Τα πήγαν καλύτερα" value={`${data.breadth.beat_btc} από ${data.breadth.coins}`} hint={`Bitcoin ${change(data.breadth.btc_30d_pct)}`} />
                <p className="mt-3 text-sm text-ink-300">
                  {data.breadth.beat_btc * 2 >= data.breadth.coins
                    ? data.breadth.btc_30d_pct < 0
                      ? "Τα περισσότερα τα πήγαν καλύτερα από το Bitcoin. Εκείνο όμως έπεσε: μπορεί κι αυτά να έπεσαν, απλώς λιγότερο."
                      : "Η κίνηση είναι πλατιά: τα περισσότερα ξεπερνούν το Bitcoin."
                    : "Τα περισσότερα μένουν πίσω από το Bitcoin."}
                </p>
                <p className="mt-3 text-xs text-ink-400">Σάρωση {athens(data.breadth.scanned_at)}</p>
              </>
            ) : <p className="text-sm text-ink-400">Θα εμφανιστεί μετά την επόμενη σάρωση.</p>}
          </Card>
        </div>

        <section aria-label="Δίκτυα">
          <h2 className="text-lg font-semibold">Δίκτυα</h2>
          <p className="mb-3 mt-1 text-sm text-ink-400">
            Τα μεγαλύτερα σε κλειδωμένα χρήματα. Τα ποσοστά συγκρίνουν τις τελευταίες 30 ημέρες με τις προηγούμενες. «Μεγαλώνει» γράφει μόνο όταν ανεβαίνουν και τα τρία πάνω από 5%.
          </p>
          {data.networks.data && (
            <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {data.networks.data.map((n) => <NetworkCard key={n.name} n={n} coin={n.coin_id ? data.coins[n.coin_id] : undefined} />)}
            </ul>
          )}
          <State p={data.networks} busy={busy} />
          {data.networks.data && <p className="mt-1 text-xs text-ink-400">Τα κλειδωμένα μετρώνται σε δολάρια: όταν ανεβαίνουν οι τιμές, ανεβαίνουν κι αυτά χωρίς να μπουν νέα χρήματα.</p>}
        </section>

        <Card
          title="Κλάδοι"
          subtitle="Η αλλαγή ολόκληρου του κλάδου, με βάρος στα μεγάλα νομίσματα. Χωρίς το Bitcoin, που θα σκέπαζε τα υπόλοιπα."
          actions={
            <div className="relative flex rounded-lg border border-ink-700 p-0.5 text-xs" role="group" aria-label="Διάστημα">
              <Slider at={span} />
              {(Object.keys(SPAN) as (keyof typeof SPAN)[]).map((k) => (
                <button key={k} type="button" aria-pressed={span === k} data-on={span === k || undefined} onClick={() => setSpan(k)} className={cx("rounded-md px-2.5 py-1", span === k ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}>{SPAN[k]}</button>
              ))}
            </div>
          }
        >
          {sectors.length > 0 && <ul>{sectors.map((s) => <SectorRow key={s.key} s={s} name={data.sector_names[s.key] ?? s.key} span={span} scale={scale} coins={data.coins} />)}</ul>}
          <State p={data.sectors} busy={busy} />
          {sectors.length > 0 && missing > 0 && <p className="mt-1 text-xs text-ink-400">{count(missing, "κλάδος λείπει", "κλάδοι λείπουν")}: η πηγή δεν έδωσε αρκετά στοιχεία.</p>}
          {sectors.length > 0 && <p className="mt-1 text-xs text-ink-400">Η μεγάλη άνοδος ενός νομίσματος δεν είναι πρόταση για αγορά: συχνά ακολουθεί εξίσου μεγάλη πτώση.</p>}
        </Card>
      </div>
      <Glossary terms={["tvl", "ema200", "defi"]} />
    </>
  );
}
