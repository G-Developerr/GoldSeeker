"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useState } from "react";
import { signTone } from "@/components/learning";
import { LoadFailed, Settling, Stale } from "@/components/data-state";
import { SaveLink } from "@/components/save-link";
import { Alert, Button, Card, cx, PageHeader, Select, Spinner, Stat } from "@/components/ui";
import { athens, money, price, quantity } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { StatementHolding, YearStatement } from "@/lib/types";

const th = "py-1.5 pl-3 text-right font-medium first:pl-0 first:text-left";
const td = "py-1.5 pl-3 text-right tabular-nums first:pl-0 first:text-left";

function Holdings({ rows }: { rows: StatementHolding[] }) {
  if (rows.length === 0) return <p className="text-sm text-ink-400">Κανένα νόμισμα.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="text-xs text-ink-400">
          <tr>
            <th className={th}>Νόμισμα</th>
            <th className={th}>Ποσότητα</th>
            <th className={th}>Κόστος (μέσο)</th>
            <th className={th}>Κόστος (FIFO)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((h) => (
            <tr key={h.symbol} className="border-t border-ink-800">
              <td className={td}>{h.symbol}</td>
              <td className={td}>{quantity(h.quantity)}</td>
              <td className={td}>{money(h.cost_average_eur)}</td>
              <td className={td}>{money(h.cost_fifo_eur)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Signed({ v }: { v: string | null }) {
  return <span className={signTone(v)}>{money(v)}</span>;
}

export default function StatementPage() {
  const [year, setYear] = useState<number | null>(null);
  const page = useApi<YearStatement>(`/api/reports/statement${year ? `?year=${year}` : ""}`);
  const { data: s, loading } = page;
  if (loading && !s) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!s) return <LoadFailed of={page} />;
  const t = s.totals;
  return (
    <>
      <PageHeader
        title={`Ετήσια κατάσταση ${s.year}`}
        subtitle="Όσα αγόρασες και πούλησες μέσα στη χρονιά, έτοιμα για τον λογιστή σου. Μόνο αληθινές κινήσεις, ημερολόγιο και ώρα Ελλάδας."
        actions={
          <div className="no-print flex flex-wrap items-center gap-2">
            <Select className="w-28" value={s.year} onChange={(e) => setYear(Number(e.target.value))} aria-label="Έτος">
              {s.years.map((y) => <option key={y} value={y}>{y}</option>)}
            </Select>
            <SaveLink href={`/api/reports/statement.csv?year=${s.year}`} className="rounded-lg border border-ink-600 px-3.5 py-2 text-sm hover:border-gold-500 hover:text-gold-300">Λήψη CSV (Excel)</SaveLink>
            <Button variant="ghost" onClick={() => window.print()}>Εκτύπωση / PDF</Button>
          </div>
        }
      />
      <p className="mb-4 hidden text-sm print:block">GoldSeeker · Κινήσεις κρυπτονομισμάτων {s.year} · {athens(s.generated_at)}</p>
      <Stale of={page} />
      <Settling of={page}>
      {s.warnings.length > 0 && <div className="mb-6"><Alert tone="warning">{s.warnings.join("\n")}</Alert></div>}

      {s.rows.length === 0 ? (
        <Card title="Καμία κίνηση">
          <p className="text-sm text-ink-300">
            Δεν υπάρχει καταχωρισμένη αγορά ή πώληση για το {s.year}. Οι κινήσεις γράφονται στο <Link href="/portfolio" className="underline">Χαρτοφυλάκιο</Link>, με το χέρι ή από το αρχείο του Revolut X.
          </p>
        </Card>
      ) : (
        <>
          <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Αγορές" value={money(t.bought_eur)} hint={`${s.buys} ${s.buys === 1 ? "κίνηση" : "κινήσεις"}, με τις προμήθειες`} />
            <Stat label="Πωλήσεις" value={money(t.sold_eur)} hint={`${s.sells} ${s.sells === 1 ? "κίνηση" : "κινήσεις"}, μετά τις προμήθειες`} />
            <Stat label="Προμήθειες" value={money(t.fees_eur)} hint="Είναι ήδη μέσα στα ποσά" />
            <Stat label="Αποτέλεσμα πωλήσεων" value={<Signed v={t.result_average_eur} />} hint={`Με μέσο κόστος. Με FIFO: ${money(t.result_fifo_eur)}`} />
          </div>

          <Card className="mb-6" title="Αποτέλεσμα πωλήσεων με τους δύο τρόπους" subtitle="Ρώτα τον λογιστή σου ποιον θέλει. Η εφαρμογή δεν ξέρει τι φορολογείται και δεν το μαντεύει.">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-ink-400">
                  <tr>
                    <th className={th}>Τρόπος</th>
                    <th className={th}>Κόστος</th>
                    <th className={th}>Κέρδη</th>
                    <th className={th}>Ζημιές</th>
                    <th className={th}>Σύνολο</th>
                  </tr>
                </thead>
                <tbody>
                  {([["average", "Μέσο κόστος"], ["fifo", "FIFO: πρώτα πωλούνται οι παλιότερες μονάδες"]] as const).map(([k, label]) => (
                    <tr key={k} className="border-t border-ink-800">
                      <td className={td}>{label}</td>
                      <td className={td}>{money(t[`cost_${k}_eur`])}</td>
                      <td className={td}>{money(t[`gains_${k}_eur`])}</td>
                      <td className={td}>{money(t[`losses_${k}_eur`])}</td>
                      <td className={cx(td, "font-medium")}><Signed v={t[`result_${k}_eur`]} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card className="mb-6" title="Ανά νόμισμα">
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-ink-400">
                  <tr>
                    <th className={th}>Νόμισμα</th>
                    <th className={th}>Αγορές</th>
                    <th className={th}>Πωλήσεις</th>
                    <th className={th}>Προμήθειες</th>
                    <th className={th}>Αποτέλεσμα (μέσο)</th>
                    <th className={th}>Αποτέλεσμα (FIFO)</th>
                  </tr>
                </thead>
                <tbody>
                  {s.coins.map((c) => (
                    <tr key={c.symbol} className="border-t border-ink-800">
                      <td className={td}>{c.symbol}</td>
                      <td className={td}>{money(c.bought_eur)}</td>
                      <td className={td}>{money(c.sold_eur)}</td>
                      <td className={td}>{money(c.fees_eur)}</td>
                      <td className={td}><Signed v={Number(c.sold_eur) ? c.result_average_eur : null} /></td>
                      <td className={td}><Signed v={Number(c.sold_eur) ? c.result_fifo_eur : null} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card className="print-flow mb-6" title="Όλες οι κινήσεις">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[860px] text-sm">
                <thead className="text-xs text-ink-400">
                  <tr>
                    <th className={th}>Ημερομηνία</th>
                    <th className="py-1.5 pl-3 text-left font-medium">Κίνηση</th>
                    <th className={th}>Ποσότητα</th>
                    <th className={th}>Τιμή</th>
                    <th className={th}>Προμήθεια</th>
                    <th className={th}>Σύνολο</th>
                    <th className={th}>Αποτέλεσμα (μέσο)</th>
                    <th className={th}>Αποτέλεσμα (FIFO)</th>
                    <th className="py-1.5 pl-3 text-left font-medium">Πλατφόρμα</th>
                  </tr>
                </thead>
                <tbody>
                  {s.rows.map((r) => (
                    <tr key={r.id} className="border-t border-ink-800">
                      <td className={td}>{athens(r.at)}</td>
                      <td className="py-1.5 pl-3">{r.kind === "buy" ? "Αγορά" : "Πώληση"} {r.symbol}</td>
                      <td className={td}>{quantity(r.quantity)}</td>
                      <td className={td}>{price(r.price_eur)}</td>
                      <td className={td}>{money(r.fee_eur)}</td>
                      <td className={td}>{money(r.total_eur)}</td>
                      <td className={td}>{r.kind === "sell" && <Signed v={r.result_average_eur} />}</td>
                      <td className={td}>{r.kind === "sell" && <Signed v={r.result_fifo_eur} />}</td>
                      <td className="py-1.5 pl-3">{r.venue ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      <div className="mb-6 grid gap-6 lg:grid-cols-2">
        <Card title={`Στην αρχή του ${s.year}`}><Holdings rows={s.opening} /></Card>
        <Card title={s.in_progress ? "Μέχρι σήμερα" : `Στο τέλος του ${s.year}`}><Holdings rows={s.closing} /></Card>
      </div>
      <Card title="Τι δεν περιλαμβάνεται">
        <ul className="space-y-1 text-sm text-ink-300">{s.not_included.map((x) => <li key={x}>{x}</li>)}</ul>
        <p className="mt-3 text-xs text-ink-400">Βγαίνει από όσα έχεις καταχωρίσει εσύ. Δεν είναι φορολογική συμβουλή ούτε έγγραφο της πλατφόρμας. Κάθε σύνολο είναι το άθροισμα των γραμμών του, στρογγυλεμένων στο λεπτό.</p>
      </Card>
      <Glossary terms={["fifo"]} />
      </Settling>
    </>
  );
}
