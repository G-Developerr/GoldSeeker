"use client";

import Link from "next/link";
import { useState } from "react";
import { LoadFailed, Stale } from "@/components/data-state";
import { flowText, Leaning, SplitBar } from "@/components/flows";
import { Glossary } from "@/components/glossary";
import { changeTone } from "@/components/market";
import { Badge, Card, cx, PageHeader, Spinner, Stat } from "@/components/ui";
import { athens, change, compactMoney, count, number, percent, price } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { FlowCoin, FlowsOverview } from "@/lib/types";

const SORTS = {
  volume: { label: "Όγκος", of: (c: FlowCoin) => c.volume_7d_eur ?? 0 },
  buyers: { label: "Αγοραστές", of: (c: FlowCoin) => c.pressure_rank },
  sellers: { label: "Πωλητές", of: (c: FlowCoin) => -c.pressure_rank },
  trades: { label: "Μεγάλες συναλλαγές", of: (c: FlowCoin) => c.trade_rank },
};

const STUDY_ROW = {
  buyers: "Ασυνήθιστα πολλοί βιαστικοί αγοραστές",
  sellers: "Ασυνήθιστα πολλοί βιαστικοί πωλητές",
  bigger: "Μεγαλύτερες συναλλαγές",
};

const signed = (v: number | null) => (v == null ? "—" : `${v > 0 ? "+" : ""}${compactMoney(v)}`);

export default function SmartMoneyPage() {
  const page = useApi<FlowsOverview>("/api/market/flows");
  const { data, loading } = page;
  const [sort, setSort] = useState<keyof typeof SORTS>("volume");
  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!data) return <LoadFailed of={page} />;

  const m = data.market;
  // Both at once first, then by volume, as they come.
  const both = (c: FlowCoin) => (c.pressure !== "usual" && c.trades === "bigger" ? 1 : 0);
  const unusual = data.coins.filter((c) => c.pressure !== "usual" || c.trades === "bigger").sort((a, b) => both(b) - both(a));
  const rows = [...data.coins].sort((a, b) => SORTS[sort].of(b) - SORTS[sort].of(a));
  const missing = data.analysed - data.coins.length;

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Smart Money"
        subtitle={`Ποιος πιέζει την τιμή, αγοραστές ή πωλητές, και αν μπαίνουν μεγαλύτερα ποσά από το συνηθισμένο.${data.scanned_at ? ` Σάρωση: ${athens(data.scanned_at)}` : ""}`}
      />

      {!m ? (
        <Card title="Δεν υπάρχουν ακόμη στοιχεία">
          <p className="text-sm text-ink-300">
            Θα εμφανιστούν μετά την επόμενη σάρωση. Μπορείς να την ξεκινήσεις από το{" "}
            <Link href="/research" className="text-gold-400 hover:underline">Κέντρο Έρευνας</Link>.
          </p>
        </Card>
      ) : (
        <div className="space-y-6">
          <Card title="Ποιος βιάστηκε αυτή την εβδομάδα" subtitle={`${count(m.coins, "νόμισμα", "νομίσματα")} μαζί, το καθένα με το βάρος του όγκου του.`}>
            <div className="mb-2 flex items-baseline justify-between text-sm">
              <span className="text-gain">Αγοραστές <b className="tabular-nums">{percent(m.buyers_pct)}</b></span>
              <span className="text-loss">Πωλητές <b className="tabular-nums">{percent(100 - m.buyers_pct)}</b></span>
            </div>
            <SplitBar buyers={m.buyers_pct} />
            <p className="mt-3 text-sm text-ink-300">
              Κάθε συναλλαγή έχει και αγοραστή και πωλητή. Εδώ μετράμε ποιος από τους δύο δεν περίμενε και πήρε την τιμή που βρήκε.
              Το ποσοστό μένει σχεδόν πάντα κοντά στο 50%, γι&apos; αυτό μετράει πόσο ξεφεύγει από το συνηθισμένο.
            </p>
          </Card>

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Stat label="Καθαρή πίεση 7 ημερών" value={<span className={changeTone(m.net_7d_eur)}>{signed(m.net_7d_eur)}</span>} hint={`σε όγκο ${compactMoney(m.volume_7d_eur)}`} />
            <Stat label="Πιέζουν αγοραστές" value={m.buyers} hint="νομίσματα έξω από το συνηθισμένο" />
            <Stat label="Πιέζουν πωλητές" value={m.sellers} hint="νομίσματα έξω από το συνηθισμένο" />
            <Stat label="Μεγάλες συναλλαγές" value={m.bigger} hint="νομίσματα με μεγαλύτερο μέσο ποσό" />
          </div>

          <section aria-label="Έξω από το συνηθισμένο">
            <h2 className="mb-3 text-lg font-semibold">Έξω από το συνηθισμένο</h2>
            {unusual.length === 0 ? (
              <p className="text-sm text-ink-400">Κανένα νόμισμα αυτή την εβδομάδα.</p>
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {unusual.slice(0, 9).map((c) => (
                  <Link key={c.coingecko_id} href={`/asset?id=${c.coingecko_id}`} className="enter flex min-w-0 flex-col gap-2 rounded-xl border border-ink-700 bg-ink-900/80 p-4 hover:border-gold-600">
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="min-w-0 truncate"><b>{c.symbol}</b> <span className="text-xs text-ink-400">{c.name}</span></span>
                      <span className={cx("shrink-0 text-sm tabular-nums", changeTone(c.change_7d_pct))}>{change(c.change_7d_pct)}</span>
                    </span>
                    <span className="flex flex-wrap gap-1.5">
                      {c.pressure !== "usual" && <Badge tone={c.pressure === "buyers" ? "gain" : "loss"}>{c.pressure === "buyers" ? "Αγοραστές" : "Πωλητές"} {percent(c.pressure === "buyers" ? c.buyers_pct : 100 - c.buyers_pct)}</Badge>}
                      {c.trades === "bigger" && <Badge tone="gold">Συναλλαγές ×{number(c.trade_ratio)}</Badge>}
                    </span>
                    <span className="hidden text-xs text-ink-300 sm:block">{flowText(c)}</span>
                  </Link>
                ))}
              </div>
            )}
            {unusual.length > 9 && <p className="mt-3 text-xs text-ink-400">Και {count(unusual.length - 9, "άλλο", "άλλα")}: {unusual.slice(9).map((c) => c.symbol).join(", ")}</p>}
          </section>

          <Card
            title="Όλα τα νομίσματα"
            subtitle="«Σε σχέση με το συνηθισμένο»: η εβδομάδα συγκρίνεται με το προηγούμενο εξάμηνο του ίδιου νομίσματος."
          >
            <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Ταξινόμηση">
              {(Object.keys(SORTS) as (keyof typeof SORTS)[]).map((k) => (
                <button key={k} type="button" aria-pressed={sort === k} onClick={() => setSort(k)} className={cx("rounded-full border px-3 py-1 text-xs", sort === k ? "border-gold-500 bg-gold-500/10 text-gold-300" : "border-ink-700 text-ink-300 hover:border-ink-500")}>
                  {SORTS[k].label}
                </button>
              ))}
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[720px] text-sm">
                <thead className="text-left text-xs text-ink-400">
                  <tr>
                    <th className="py-1.5">Νόμισμα</th>
                    <th className="text-right">Αγοραστές</th>
                    <th>Σε σχέση με το συνηθισμένο</th>
                    <th className="text-right">Καθαρή πίεση</th>
                    <th className="text-right">Μέγεθος συναλλαγής</th>
                    <th className="text-right">Τιμή</th>
                    <th className="text-right">7ημ.</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((c) => (
                    <tr key={c.coingecko_id} className="border-t border-ink-800">
                      <td className="py-1.5">
                        <Link href={`/asset?id=${c.coingecko_id}`} className="group">
                          <span className="font-medium group-hover:text-gold-300">{c.symbol}</span> <span className="hidden text-xs text-ink-400 sm:inline">{c.name}</span>
                        </Link>
                      </td>
                      <td className="text-right tabular-nums">{percent(c.buyers_pct)}</td>
                      <td><Leaning rank={c.pressure_rank} /></td>
                      <td className={cx("whitespace-nowrap text-right tabular-nums", changeTone(c.net_7d_eur))}>{signed(c.net_7d_eur)}</td>
                      <td className={cx("whitespace-nowrap text-right tabular-nums", c.trades === "bigger" && "text-gold-300")}>{compactMoney(c.trade_eur)} · ×{number(c.trade_ratio)}</td>
                      <td className="whitespace-nowrap text-right tabular-nums">{price(c.price_eur)}</td>
                      <td className={cx("text-right tabular-nums", changeTone(c.change_7d_pct))}>{change(c.change_7d_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {missing > 0 && <p className="mt-3 text-xs text-ink-400">{count(missing, "νόμισμα που αναλύθηκε λείπει", "νομίσματα που αναλύθηκαν λείπουν")}, γιατί έχει μικρό ιστορικό ή η πηγή δεν έδωσε όλα τα στοιχεία.</p>}
          </Card>
        </div>
      )}

      <Card className="mt-6" title="Προβλέπει την τιμή; Το μετρήσαμε: όχι" subtitle={`${data.study.coins} νομίσματα, ${number(data.study.readings)} μετρήσεις, μία την εβδομάδα. Πόσο καλύτερα ή χειρότερα από το μέσο νόμισμα πήγε η επόμενη εβδομάδα.`}>
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-ink-400">
              <tr className="text-left">
                <th className="py-1 font-medium" />
                <th className="py-1 text-right font-medium">2019–2023</th>
                <th className="py-1 text-right font-medium">2024–2026</th>
              </tr>
            </thead>
            <tbody>
              {data.study.rows.map((r) => (
                <tr key={r.key} className="border-t border-ink-800 tabular-nums">
                  <td className="py-1">{STUDY_ROW[r.key]}</td>
                  <td className="py-1 text-right">{change(r.before)}</td>
                  <td className="py-1 text-right">{change(r.after)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-sm text-ink-300">
          Οι διαφορές είναι τόσο μικρές που μπορεί να είναι τύχη. Γι&apos; αυτό η σελίδα δεν αλλάζει κανένα σκορ, σήμα ή όριο. Χρησιμεύει
          για να δεις τι γίνεται πίσω από μια κίνηση, και για να μη σε παρασύρει μια είδηση του τύπου «οι φάλαινες αγοράζουν».
        </p>
        <p className="mt-2 text-sm text-ink-400">
          Τα στοιχεία είναι μόνο από το Binance. Δεν δείχνουμε πορτοφόλια: χωρίς αξιόπιστη δωρεάν λίστα για το ποιος έχει ποια διεύθυνση, θα ήταν μαντεψιές.
        </p>
      </Card>
      <Glossary terms={["maker"]} />
    </>
  );
}
