"use client";

import Link from "next/link";
import { useState } from "react";
import { DataState } from "@/components/data-state";
import { Pct } from "@/components/learning";
import { Alert, Badge, Button, Card, PageHeader, Stat } from "@/components/ui";
import { athens, change, count, price } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Truth, TruthRow } from "@/lib/types";

const STATE: Record<TruthRow["state"], { label: string; tone: "default" | "gold" | "warn" }> = {
  waiting: { label: "Μετριέται", tone: "default" },
  open: { label: "Ανοιχτό", tone: "gold" },
  closed: { label: "Τέλος", tone: "default" },
  unknown: { label: "Άγνωστο", tone: "warn" },
};
type Show = "all" | "lost" | "won" | "open" | "unknown";
const SHOW: Record<Show, { label: string; keep: (r: TruthRow) => boolean }> = {
  all: { label: "Όλα", keep: () => true },
  lost: { label: "Έχασαν", keep: (r) => r.state === "closed" && (r.return_pct ?? 0) <= 0 },
  won: { label: "Κέρδισαν", keep: (r) => r.state === "closed" && (r.return_pct ?? 0) > 0 },
  open: { label: "Ανοιχτά", keep: (r) => r.state === "open" || r.state === "waiting" },
  unknown: { label: "Άγνωστα", keep: (r) => r.state === "unknown" },
};

function Rows({ all }: { all: TruthRow[] }) {
  const [show, setShow] = useState<Show>("all");
  const [worst, setWorst] = useState(true);
  const rows = all.filter(SHOW[show].keep);
  // The worst first, unless the newest are asked for; what has no result yet goes last.
  if (worst) rows.sort((a, b) => (a.return_pct ?? Infinity) - (b.return_pct ?? Infinity));
  return (
    <>
      <div className="mb-4 flex flex-wrap gap-2">
        {(Object.keys(SHOW) as Show[]).map((k) => (
          <Button key={k} variant={k === show ? "primary" : "ghost"} onClick={() => setShow(k)}>
            {SHOW[k].label} <span className="text-xs opacity-70">({all.filter(SHOW[k].keep).length})</span>
          </Button>
        ))}
        <Button variant="ghost" onClick={() => setWorst(!worst)}>{worst ? "Σειρά: πρώτα τα χειρότερα" : "Σειρά: πρώτα τα πιο νέα"}</Button>
      </div>
      {rows.length === 0 ? <p className="text-sm text-ink-300">Κανένα εδώ.</p> : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr>
                <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                <th className="py-1 pr-3 text-right font-medium">Αποτέλεσμα</th>
                <th className="py-1 pr-3 text-right font-medium">Bitcoin</th>
                <th className="py-1 pr-3 font-medium">Πώς τελείωσε</th>
                <th className="py-1 pr-3 text-right font-medium">Ημέρες</th>
                <th className="py-1 pr-3 text-right font-medium">Χειρότερο / καλύτερο</th>
                <th className="py-1 pr-3 text-right font-medium">Σκορ</th>
                <th className="py-1 pr-3 text-right font-medium">Τιμή</th>
                <th className="py-1 font-medium">Δημοσίευση</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-ink-800">
                  <td className="py-1.5 pr-3"><Link href={`/asset?id=${encodeURIComponent(r.coingecko_id)}`} className="font-medium hover:text-gold-300">{r.symbol}</Link></td>
                  <td className="py-1.5 pr-3 text-right font-semibold"><Pct v={r.return_pct} /></td>
                  <td className="py-1.5 pr-3 text-right"><Pct v={r.btc_pct} /></td>
                  <td className="py-1.5 pr-3">{r.state === "closed" ? r.why : <><Badge tone={STATE[r.state].tone}>{STATE[r.state].label}</Badge>{r.why && <span className="ml-2 text-xs text-ink-400">{r.why}</span>}</>}</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">{r.days === null ? "—" : Math.round(r.days)}</td>
                  <td className="whitespace-nowrap py-1.5 pr-3 text-right text-ink-300">{change(r.worst_pct)} / {change(r.best_pct)}</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">{r.score ?? "—"}</td>
                  <td className="py-1.5 pr-3 text-right tabular-nums">{price(r.price_eur)}</td>
                  <td className="whitespace-nowrap py-1.5 text-ink-300">{athens(r.at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function Past({ past }: { past: Truth["past"] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-left text-xs text-ink-400">
          <tr>
            <th className="py-1 pr-3 font-medium">Έτος</th>
            <th className="py-1 pr-3 text-right font-medium">Κινήσεις</th>
            <th className="py-1 pr-3 text-right font-medium">Κέρδισαν</th>
            <th className="py-1 pr-3 text-right font-medium">Μέσο κέρδος</th>
            <th className="py-1 pr-3 text-right font-medium">Μέση ζημιά</th>
            <th className="py-1 pr-3 text-right font-medium">Μέση κίνηση</th>
            <th className="py-1 text-right font-medium">Χειρότερη</th>
          </tr>
        </thead>
        <tbody>
          {past.map((p) => (
            <tr key={p.year} className="border-t border-ink-800 tabular-nums">
              <td className="py-1.5 pr-3">{p.year}</td>
              <td className="py-1.5 pr-3 text-right">{p.trades}</td>
              <td className="py-1.5 pr-3 text-right">{p.won} ({Math.round((p.won / p.trades) * 100)}%)</td>
              <td className="py-1.5 pr-3 text-right"><Pct v={p.avg_win_pct} /></td>
              <td className="py-1.5 pr-3 text-right"><Pct v={p.avg_loss_pct} /></td>
              <td className="py-1.5 pr-3 text-right"><Pct v={p.avg_pct} /></td>
              <td className="py-1.5 text-right"><Pct v={p.worst_pct} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function TruthPage() {
  const page = useApi<Truth>("/api/learning/truth");
  return (
    <>
      <PageHeader
        title="Πίνακας Αλήθειας"
        subtitle="Κάθε σήμα που δημοσίευσε η εφαρμογή και τι θα έβγαζες αν το ακολουθούσες με τον κανόνα. Μαζί και οι ζημιές: τίποτα δεν κρύβεται και τίποτα δεν σβήνεται."
      />
      <DataState of={page}>
        {({ totals: t, ...d }) => (
          <div className="space-y-6">
            <p className="text-base font-medium text-ink-100">{d.verdict}</p>
            {d.failed && <Alert tone="warning">Η τελευταία μέτρηση δεν ολοκληρώθηκε, επειδή η Binance δεν απάντησε. Ξαναγίνεται μόνη της.</Alert>}
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <Stat label="Κέρδισαν / έχασαν" value={`${t.won} / ${t.lost}`} hint={`${t.open} ανοιχτά, ${t.unknown} άγνωστα`} tone="gold" />
              <Stat label="Μέση κίνηση" value={<Pct v={t.avg_pct} />} hint="Σε ευρώ, μετά τα έξοδα" />
              <Stat label="Μέσο κέρδος / ζημιά" value={<><Pct v={t.avg_win_pct} /> / <Pct v={t.avg_loss_pct} /></>} hint={`Χειρότερο ${change(t.worst_pct)}, καλύτερο ${change(t.best_pct)}`} />
              <Stat label="Πήγαν καλύτερα από το Bitcoin" value={t.with_btc ? `${t.beat_btc} από ${t.with_btc}` : "—"} hint={`Το Bitcoin τις ίδιες ώρες: ${change(t.avg_btc_pct)} κατά μέσο όρο`} />
            </div>
            <Card
              title="Όλα τα σήματα"
              subtitle={`${count(d.published, "δημοσίευση", "δημοσιεύσεις")} στο μητρώο${d.repeats ? `. Οι ${d.repeats} ήταν επαναλήψεις της ίδιας ιδέας μέσα σε 7 ημέρες και μετράνε μία φορά` : ""}${d.measured_at ? ` · μέτρηση ${athens(d.measured_at)}` : ""}`}
            >
              {d.rows.length ? <Rows all={d.rows} /> : (
                <p className="text-sm text-ink-300">
                  Κανένα σήμα ακόμα. Κάθε σήμα που θα βγει θα γραφτεί εδώ αυτόματα και θα μείνει, όπως κι αν πάει. Στο μεταξύ, οι <Link href="/race" className="text-gold-300 hover:underline">Δύο κανόνες</Link> τρέχουν με εικονικά χρήματα.
                </p>
              )}
            </Card>
            <Card title="Ο ίδιος κανόνας στο παρελθόν" subtitle="Από τη μελέτη, σε παλιές τιμές και σε δολάρια. Δεν είναι σήματα που δημοσιεύτηκαν: δείχνουν τι να περιμένεις.">
              <Past past={d.past} />
              <p className="mt-3 text-sm text-ink-200">Οι 7 στις 10 κινήσεις έχασαν. Το κέρδος, όποτε υπήρξε, ήρθε από λίγες μεγάλες κινήσεις.</p>
            </Card>
            <p className="text-xs text-ink-400">
              Αγορά στην πρώτη ώρα μετά τη δημοσίευση, stop που ανεβαίνει, έξοδος όταν το Bitcoin κλείσει κάτω από τον μέσο όρο των 200 ημερών ή μετά από 120 ημέρες, 0,19% έξοδα σε κάθε αγορά και πώληση. Για τις μετρήσεις σε 1 έως 180 ημέρες δες την <Link href="/learning" className="text-gold-300 hover:underline">Ακρίβεια Σημάτων</Link>.
            </p>
          </div>
        )}
      </DataState>
    </>
  );
}
