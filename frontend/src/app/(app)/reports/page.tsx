"use client";

import { useState } from "react";
import { BarChart, Pct, signTone } from "@/components/learning";
import { LoadFailed, Settling, Stale } from "@/components/data-state";
import { SaveLink } from "@/components/save-link";
import { Button, Card, cx, PageHeader, Select, Spinner, Stat } from "@/components/ui";
import { athens, change, count, money, number, percent, spent } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { MonthlyReport, MonthRow, OutcomeBlock } from "@/lib/types";
import { PHONE } from "@/lib/where";

const n = (v: number | null | undefined) => (v === null || v === undefined ? "—" : String(v));
const short = (m: MonthRow) => m.label.split(" ")[0];

function Money({ v }: { v: string | null | undefined }) {
  return <span className={cx("tabular-nums", signTone(v))}>{money(v)}</span>;
}

function OutcomeCells({ o }: { o: OutcomeBlock | undefined }) {
  if (!o || o.n === 0)
    return (
      <>
        <td className="pl-3 text-right text-ink-400">—</td>
        <td className="text-right text-ink-400">—</td>
      </>
    );
  return (
    <>
      <td className="pl-3 text-right" title={`${count(o.n, "μέτρηση", "μετρήσεις")}, διάμεσος ${percent(o.median_return_eur_pct)}`}>
        <Pct v={o.avg_return_eur_pct} />
        <span className="text-xs text-ink-400"> ({o.n})</span>
      </td>
      <td className="text-right tabular-nums">{percent(o.win_rate_pct)}</td>
    </>
  );
}

export default function ReportsPage() {
  const [year, setYear] = useState<number | null>(null);
  const page = useApi<MonthlyReport>(`/api/reports/monthly${year ? `?year=${year}` : ""}`);
  const { data, loading } = page;

  if (loading && !data)
    return (
      <div className="flex items-center gap-3 text-sm text-ink-400">
        <Spinner /> Υπολογισμός αναφοράς…
      </div>
    );
  if (!data) return <LoadFailed of={page} />;
  const t = data.totals;
  const o30 = t.outcomes["30"];
  const o7 = t.outcomes["7"];
  const months = data.months;
  const anyPortfolio = months.some((m) => m.portfolio);
  const anyPaper = months.some((m) => m.paper);

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Ιστορικές Αναφορές"
        subtitle="Μήνα-μήνα: τι έκανε το σύστημα, πόσο αξιόπιστα βγήκαν τα σήματα, τι έγινε στο paper trading και στο χαρτοφυλάκιό σου. Ημερολόγιο Ελλάδας."
        actions={
          <div className="no-print flex flex-wrap items-center gap-2">
            <Select className="w-28" value={data.year} onChange={(e) => setYear(Number(e.target.value))} aria-label="Έτος">
              {data.years.map((y) => (
                <option key={y} value={y}>{y}</option>
              ))}
            </Select>
            <SaveLink
              href={`/api/reports/monthly.csv?year=${data.year}`}
              className="rounded-lg border border-ink-600 px-3.5 py-2 text-sm hover:border-gold-500 hover:text-gold-300"
            >
              Λήψη CSV (Excel)
            </SaveLink>
            <Button variant="ghost" onClick={() => window.print()}>Εκτύπωση / PDF</Button>
          </div>
        }
      />
      <p className="mb-4 hidden text-sm print:block">GoldSeeker · Αναφορά {data.year} · {athens(data.generated_at)}</p>

      <Settling of={page}>
      <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label={`Κύκλοι έρευνας ${data.year}`} value={t.cycles} hint={t.cycles_failed ? count(t.cycles_failed, "απέτυχε", "απέτυχαν") : "Κανένας δεν απέτυχε"} />
        <Stat label="Σήματα / επεισόδια" value={`${t.signals} / ${t.episodes}`} hint="Επεισόδιο: πρώτη εμφάνιση νομίσματος μετά από 7+ ημέρες" />
        <Stat
          label="30 ημέρες μετά (μέσος όρος)"
          value={<Pct v={o30?.avg_return_eur_pct} />}
          tone="gold"
          hint={o30?.n ? `${count(o30.n, "μέτρηση", "μετρήσεις")} · κερδοφόρα ${percent(o30.win_rate_pct)} · vs BTC ${percent(o30.avg_vs_btc_pct)}` : "Δεν υπάρχουν ακόμα μετρήσεις"}
        />
        <Stat
          label="Brier 30 ημερών"
          value={number(o30?.brier, 3, 3)}
          hint={o30?.brier_skill === null || o30?.brier_skill === undefined ? "0 = τέλειο" : `δεξιότητα ${change(o30.brier_skill * 100)} (πάνω από 0 = βοηθά)`}
        />
        <Stat label="7 ημέρες μετά (μέσος όρος)" value={<Pct v={o7?.avg_return_eur_pct} />} hint={o7?.n ? `${count(o7.n, "μέτρηση", "μετρήσεις")} · κερδοφόρα ${percent(o7.win_rate_pct)}` : "—"} />
        <Stat label="Πραγματοποιημένο (χαρτοφυλάκιο)" value={<Money v={t.portfolio_realized_eur} />} hint={t.portfolio_invested_eur ? `επενδύθηκαν ${money(t.portfolio_invested_eur)}` : "Καμία κίνηση"} />
        <Stat label="Πραγματοποιημένο (paper)" value={<Money v={t.paper_realized_eur} />} hint="Εικονικά χρήματα" />
        <Stat label="Έξοδα Κανόνα #1" value={spent(t.spend_eur)} tone={Number(t.spend_eur) > 0 ? "warn" : "gain"} hint="Μόνο με δική σου έγκριση" />
      </div>

      <div className="mb-6 grid gap-6 lg:grid-cols-2">
        <Card title="Απόδοση σημάτων 30 ημέρες μετά" subtitle="Μέσος όρος σε ευρώ των επεισοδίων κάθε μήνα (ανά μήνα δημοσίευσης).">
          <BarChart labels={months.map(short)} values={months.map((m) => m.outcomes["30"]?.avg_return_eur_pct ?? null)} />
        </Card>
        {anyPortfolio ? (
          <Card title="Πραγματοποιημένο κέρδος / ζημιά" subtitle="Από τις πωλήσεις σου, με μέσο κόστος και χρεώσεις.">
            <BarChart labels={months.map(short)} values={months.map((m) => (m.portfolio?.realized_eur ? Number(m.portfolio.realized_eur) : null))} unit=" €" />
          </Card>
        ) : (
          <Card title="Paper trading ανά μήνα" subtitle="Μεταβολή της αξίας του εικονικού λογαριασμού.">
            <BarChart labels={months.map(short)} values={months.map((m) => m.paper?.return_pct ?? null)} />
          </Card>
        )}
      </div>

      <Card title={`Μήνας προς μήνα · ${data.year}`} subtitle="Οι μετρήσεις σημάτων αφορούν τα επεισόδια που δημοσιεύτηκαν τον μήνα (σε παρένθεση πόσα μετρήθηκαν). Κενό = δεν υπάρχει στοιχείο, όχι μηδέν.">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[980px] text-sm">
            <thead className="text-xs text-ink-400">
              <tr className="text-left">
                <th className="py-1.5 font-medium">Μήνας</th>
                <th className="text-right font-medium">Κύκλοι</th>
                <th className="text-right font-medium">Σήματα</th>
                <th className="pl-3 text-right font-medium">7ημ. μέση</th>
                <th className="text-right font-medium">κερδοφ.</th>
                <th className="pl-3 text-right font-medium">30ημ. μέση</th>
                <th className="text-right font-medium">κερδοφ.</th>
                <th className="text-right font-medium">vs BTC</th>
                {anyPaper && <th className="pl-3 text-right font-medium">Paper</th>}
                {anyPortfolio && <th className="pl-3 text-right font-medium">Αγορές / πωλ.</th>}
                {anyPortfolio && <th className="text-right font-medium">Πραγματοπ.</th>}
                <th className="pl-3 text-right font-medium">Έξοδα #1</th>
              </tr>
            </thead>
            <tbody>
              {months.map((m) => (
                <tr key={m.month} className="border-t border-ink-800">
                  <td className="py-1.5">
                    {m.label}
                    {m.partial && <span className="text-xs text-ink-400"> (σε εξέλιξη)</span>}
                  </td>
                  <td className="text-right tabular-nums">
                    {m.cycles.total}
                    {m.cycles.failed > 0 && <span className="text-xs text-loss"> ({m.cycles.failed} αποτ.)</span>}
                  </td>
                  <td className="text-right tabular-nums">
                    {m.signals.total}
                    {m.signals.total > 0 && <span className="text-xs text-ink-400"> / {m.signals.episodes}</span>}
                  </td>
                  <OutcomeCells o={m.outcomes["7"]} />
                  <OutcomeCells o={m.outcomes["30"]} />
                  <td className="text-right">{m.outcomes["30"]?.n ? <Pct v={m.outcomes["30"].avg_vs_btc_pct} /> : <span className="text-ink-400">—</span>}</td>
                  {anyPaper && <td className="pl-3 text-right">{m.paper ? <Pct v={m.paper.return_pct} /> : <span className="text-ink-400">—</span>}</td>}
                  {anyPortfolio && (
                    <td className="pl-3 text-right tabular-nums">{m.portfolio ? `${m.portfolio.buys} / ${m.portfolio.sells}` : "—"}</td>
                  )}
                  {anyPortfolio && <td className="text-right">{m.portfolio ? <Money v={m.portfolio.realized_eur} /> : <span className="text-ink-400">—</span>}</td>}
                  <td className="pl-3 text-right tabular-nums">{spent(m.spend_eur)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {months.length === 0 && <p className="text-sm text-ink-400">Καμία καταγραφή για το {data.year}.</p>}
      </Card>
      <p className="mt-4 text-xs text-ink-400">
        Οι αριθμοί υπολογίζονται κάθε φορά από αρχεία που δεν αλλάζουν (κύκλοι, μητρώο σημάτων, μετρήσεις, κινήσεις). Τα ποσά σου αποκρυπτογραφούνται
        μόνο για σένα και δεν αποθηκεύονται στην αναφορά. Σύνολο ειδοποιήσεων το {data.year}: {n(months.reduce((a, m) => a + m.notifications, 0))}.
        {PHONE && " Στο κινητό έρχονται οι τελευταίες 200 ειδοποιήσεις και οι τελευταίες 400 σαρώσεις, οπότε οι παλιότεροι μήνες εδώ δείχνουν λιγότερες από τον υπολογιστή."}
      </p>
      </Settling>
    </>
  );
}
