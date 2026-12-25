"use client";

import { DataState } from "@/components/data-state";
import { LineChart, Pct } from "@/components/learning";
import { Alert, Badge, Card, PageHeader, Stat } from "@/components/ui";
import { count, number1, percent, shortDay } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Race, RaceMove } from "@/lib/types";

function Moves({ title, rows }: { title: string; rows: RaceMove[] }) {
  if (rows.length === 0) return null;
  return (
        <Card title={title} subtitle="Εικονικές, με τις ζημιές μαζί.">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-ink-400">
                <tr>
                  <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                  <th className="py-1 pr-3 text-right font-medium">Αποτέλεσμα</th>
                  <th className="py-1 pr-3 font-medium">Αγορά</th>
                  <th className="py-1 pr-3 font-medium">Πώληση</th>
                  <th className="py-1 font-medium">Γιατί</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((t) => (
                  <tr key={`${t.symbol}${t.entry}`} className="border-t border-ink-800">
                    <td className="py-1.5 pr-3 font-medium">{t.symbol}</td>
                    <td className="py-1.5 pr-3 text-right"><Pct v={t.return_pct} /></td>
                    <td className="py-1.5 pr-3 tabular-nums">{shortDay(t.entry)}</td>
                    <td className="py-1.5 pr-3 tabular-nums">{t.exit ? shortDay(t.exit) : <Badge tone="gold">Ανοιχτή</Badge>}</td>
                    <td className="py-1.5 text-ink-300">{t.reason ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
  );
}

function Now({ d }: { d: NonNullable<Race["data"]> }) {
  const held = Object.entries(d.slow.held);
  const down = (v: number) => `Μέγιστη πτώση ${percent(v)}`;
  return (
    <>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Stat label="Αργή τάση" value={<Pct v={d.slow.return_pct} />} hint={`${down(d.slow.drawdown_pct)}. ${held.length ? `Έχει τώρα ${held.map(([c, w]) => `${number1(w)}% ${c}`).join(", ")}` : "Τώρα όλα σε μετρητά"}`} />
        <Stat label="Ο κανόνας μας" value={<Pct v={d.rule.return_pct} />} hint={`${down(d.rule.drawdown_pct)}. ${d.rule.open ? count(d.rule.open, "ανοιχτή θέση", "ανοιχτές θέσεις") : "Τώρα όλα σε μετρητά"}${d.rule.btc_above === false ? ": περιμένει το Bitcoin πάνω από τον μέσο όρο των 200 ημερών" : ""}`} />
        <Stat label="Χωρίς να περιμένει το Bitcoin" value={<Pct v={d.open.return_pct} />} hint={`${down(d.open.drawdown_pct)}. ${d.open.open ? count(d.open.open, "ανοιχτή θέση", "ανοιχτές θέσεις") : "Τώρα όλα σε μετρητά"}. Κατά τα άλλα ο κανόνας μας`} />
        <Stat label="Μόνο Bitcoin" value={<Pct v={d.btc.return_pct} />} hint={`${down(d.btc.drawdown_pct)}. Αγορά την πρώτη ημέρα και κράτηση`} />
      </div>
      <Card title="Η πορεία" subtitle={`Από ${shortDay(d.start)} έως ${shortDay(d.end)}, σε ευρώ, με έξοδα.`}>
        {d.points.length < 2 ? <p className="text-sm text-ink-300">Το γράφημα χρειάζεται τουλάχιστον δύο ημέρες.</p> : (
          <LineChart
            labels={d.points.map((p) => shortDay(p.day))}
            series={[
              { name: "Αργή τάση", color: "#e9c25a", values: d.points.map((p) => p.slow) },
              { name: "Ο κανόνας μας", color: "#5b9cf0", values: d.points.map((p) => p.rule) },
              { name: "Χωρίς να περιμένει", color: "#d977c8", values: d.points.map((p) => p.open) },
              { name: "Μόνο Bitcoin", color: "#8f96a3", values: d.points.map((p) => p.btc), dashed: true },
            ]}
          />
        )}
      </Card>
      <Moves title="Οι κινήσεις του κανόνα μας" rows={d.rule_trades} />
      <Moves title="Οι κινήσεις χωρίς να περιμένει το Bitcoin" rows={d.open_trades} />
      {!!d.stopped?.length && <p className="text-xs text-ink-400">Σταμάτησαν να έχουν τιμές, οπότε μετράνε με την τελευταία τους: {d.stopped.join(", ")}.</p>}
      {d.missing.length > 0 && <p className="text-xs text-ink-400">Χωρίς τιμές από τη Binance, άρα έξω από τον κανόνα μας: {d.missing.join(", ")}.</p>}
    </>
  );
}

export default function RacePage() {
  const page = useApi<Race>("/api/learning/race");
  return (
    <>
      <PageHeader
        title="Τρεις κανόνες"
        subtitle="Ο κανόνας μας, ο ίδιος χωρίς να περιμένει το Bitcoin, και ένας πιο αργός μόνο με Bitcoin και Ethereum. Μόνο εικονικά χρήματα, για να φανεί ποιος πάει καλύτερα από εδώ και πέρα."
      />
      <DataState of={page}>
        {(r) => (
          <div className="space-y-6">
            <p className="text-base font-medium text-ink-100">{r.verdict}</p>
            {(r.failed || r.old) && <Alert tone="warning">Οι τελευταίες τιμές δεν ήρθαν. {r.data ? "Βλέπεις το προηγούμενο αποτέλεσμα." : ""} Ξαναδοκιμάζει μόνο του.</Alert>}
            {r.data && <Now d={r.data} />}
            <Card title="Τι έδειξαν οι παλιές τιμές" subtitle="Από τη μελέτη πριν ξεκινήσει η σύγκριση, σε δολάρια. Το παρελθόν δεν υπόσχεται τίποτα.">
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-left text-xs text-ink-400">
                    <tr>
                      <th className="py-1 pr-3 font-medium">Περίοδος</th>
                      <th className="py-1 pr-3 text-right font-medium">Αργή τάση</th>
                      <th className="py-1 pr-3 text-right font-medium">Ο κανόνας μας</th>
                      <th className="py-1 pr-3 text-right font-medium">Χωρίς να περιμένει το Bitcoin</th>
                      <th className="py-1 text-right font-medium">Μόνο Bitcoin</th>
                    </tr>
                  </thead>
                  <tbody>
                    {r.study.map((s) => (
                      <tr key={s.period} className="border-t border-ink-800">
                        <td className="py-2 pr-3">{s.period}</td>
                        {[s.slow, s.rule, s.open, s.btc].map((x, i) => (
                          <td key={i} className="py-2 pr-3 text-right last:pr-0">{x ? <><Pct v={x.return_pct} /><span className="block text-xs text-ink-400">πτώση {percent(x.drawdown_pct)}</span></> : <span className="text-xs text-ink-400">δες πιο κάτω</span>}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="mt-3 text-sm text-ink-300">
                Για το {r.recheck.period} το μέτρησα αργότερα, με {r.recheck.coins} νομίσματα. Στα ίδια νομίσματα: ο κανόνας μας <Pct v={r.recheck.rule.return_pct} />, χωρίς να περιμένει το Bitcoin <Pct v={r.recheck.open.return_pct} />. Σχεδόν ίδια: το Bitcoin δεν ήταν αυτό που έκρυβε τα κέρδη.
              </p>
            </Card>
            <Card title="Πώς δουλεύει ο αργός κανόνας">
              <ul className="list-disc space-y-1.5 pl-5 text-sm text-ink-200">
                <li>Μισά Bitcoin, μισά Ethereum. Κοιτάζει εννέα περιόδους, από 5 έως 360 ημέρες.</li>
                <li>Σε κάθε περίοδο μπαίνει όταν η τιμή κάνει νέο υψηλό και βγαίνει όταν πέσει κάτω από τη μέση του καναλιού.</li>
                <li>Όσο πιο απότομα κινείται η αγορά, τόσο λιγότερα βάζει. Στις παλιές τιμές ήταν κατά μέσο όρο μόνο 14–18% επενδυμένος: γι’ αυτό χάνει λίγα, και γι’ αυτό κερδίζει λίγα.</li>
              </ul>
              <p className="mt-3 text-xs text-ink-400">Από εδώ δεν βγαίνει κανένα σήμα, ποσό ή όριο, και κανένας από τους τρεις κανόνες δεν αλλάζει με βάση το αποτέλεσμα.</p>
            </Card>
          </div>
        )}
      </DataState>
    </>
  );
}
