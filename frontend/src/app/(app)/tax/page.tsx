"use client";

import Link from "next/link";
import { useState } from "react";
import { DataState, LoadFailed, Settling, Stale } from "@/components/data-state";
import { Skeleton } from "@/components/motion";
import { SaveLink } from "@/components/save-link";
import { Alert, Badge, Button, Card, cx, Field, Input, PageHeader, ProgressBar, Select, Stat } from "@/components/ui";
import { api, del, put } from "@/lib/api";
import { athens, count, money, number, quantity, sign } from "@/lib/format";
import { REFRESH, useAction, useApi } from "@/lib/hooks";
import type { Papers, TaxYear } from "@/lib/types";

const MB = 1024 * 1024;
const signed = (v: string) => `${sign(v) > 0 ? "+" : ""}${money(v)}`;
const ghost = "rounded-lg border border-ink-600 px-3.5 py-2 text-sm hover:border-gold-500 hover:text-gold-300";

export default function TaxPage() {
  const [year, setYear] = useState<number | null>(null);
  const page = useApi<TaxYear>(`/api/tax${year ? `?year=${year}` : ""}`);
  const v = page.data;
  if (page.loading && !v) return <Skeleton />;
  if (!v) return <LoadFailed of={page} />;
  return (
    <>
      <PageHeader
        title="Φόρος & αποδεικτικά"
        subtitle="Πόσο απέχει το κέρδος σου από το όριο της χρονιάς, και ένας φάκελος με τα χαρτιά των αγορών σου."
        actions={v.years.length > 1 && (
          <Select className="w-28" value={v.year} onChange={(e) => setYear(Number(e.target.value))} aria-label="Έτος">
            {v.years.map((y) => <option key={y} value={y}>{y}</option>)}
          </Select>
        )}
      />
      <Stale of={page} />
      <Settling of={page}>
        <div className="space-y-6">
          <Counter v={v} />
          {v.sales.length > 0 && <Sales v={v} />}
        </div>
      </Settling>
      <div className="mt-6"><Folder /></div>
      <div className="mt-6"><Rule v={v} /></div>
    </>
  );
}

function Counter({ v }: { v: TaxYear }) {
  const free = Number(v.rule.free_eur);
  if (!v.started)
    return (
      <Card title={`Ξεκινά 1/1/${v.rule.start_year}`}>
        <p className="text-sm text-ink-200">Μέχρι τότε δεν υπάρχει κάτι να μετρήσω. Από την πρώτη πώληση του {v.rule.start_year} θα βλέπεις εδώ πόσο απέχεις από τα {money(v.rule.free_eur)}.</p>
        <p className="mt-2 text-sm text-ink-300">Αυτό που αξίζει να κάνεις από τώρα είναι ο φάκελος πιο κάτω: μετράει και για όσα αγόρασες πριν από το {v.rule.start_year}.</p>
      </Card>
    );
  return (
    <>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label={`Κέρδος ${v.year}`} value={signed(v.gain_eur)} tone={sign(v.gain_eur) > 0 ? "gain" : sign(v.gain_eur) < 0 ? "loss" : "default"} hint="Από πωλήσεις, με μέσο κόστος και χρεώσεις" />
        <Stat label="Ως το όριο" value={v.state === "over" ? "Πέρασε" : money(v.room_eur)} tone={v.state === "under" ? "default" : "warn"} hint={`Το όριο είναι ${money(v.rule.free_eur)} τον χρόνο`} />
        <Stat label="Εκτίμηση φόρου" value={money(v.tax_eur)} tone="gold" hint={v.in_progress ? "Με όσα έχεις πουλήσει ως τώρα" : "Για όλη τη χρονιά"} />
        <Stat label="Φόρος μόνο με χαρτιά" value={money(v.without_papers.tax_eur)} tone={v.without_papers.differs ? "warn" : "default"} hint={v.without_papers.differs ? "Αγορά χωρίς αποδεικτικό μετράει σαν δωρεάν" : "Ίδιος φόρος"} />
      </div>
      <Card title="Πόσο κοντά είσαι">
        <ProgressBar value={Math.max(0, Number(v.counts_eur))} max={free} label="Κέρδος της χρονιάς ως προς το όριο" />
        <div className="mt-1.5 flex justify-between text-xs tabular-nums text-ink-400"><span>{money(0)}</span><span>{money(v.rule.free_eur)}</span></div>
        <p className="mt-3 text-sm text-ink-200">
          {v.state === "over"
            ? `Το κέρδος πέρασε το όριο, άρα φορολογείται ολόκληρο με ${v.rule.rate_pct}%.`
            : `Έως εδώ δεν πληρώνεις φόρο. Αν το κέρδος περάσει τα ${money(v.rule.free_eur)}, φορολογείται ολόκληρο και όχι μόνο το παραπάνω.`}
        </p>
        <p className="mt-1 text-xs text-ink-400">Με κέρδος λίγο πάνω από το όριο, έως {money(v.rule.worse_until_eur)}, σου μένουν λιγότερα από όσα με {money(v.rule.free_eur)} ακριβώς.</p>
        {Number(v.used_losses_eur) > 0 && <p className="mt-2 text-sm text-ink-200">Αφαιρέθηκαν {money(v.used_losses_eur)} ζημιές προηγούμενων ετών. Για τον φόρο μετράνε {money(v.counts_eur)}.</p>}
        {Number(v.carry_eur) > 0 && <p className="mt-2 text-sm text-ink-200">Η ζημιά της χρονιάς, {money(v.carry_eur)}, μπορεί να μειώσει τα κέρδη των επόμενων {v.rule.carry_years} ετών.</p>}
      </Card>
    </>
  );
}

function Sales({ v }: { v: TaxYear }) {
  const th = "py-1.5 pl-3 text-right font-medium first:pl-0 first:text-left";
  const td = "py-1.5 pl-3 text-right tabular-nums first:pl-0 first:text-left";
  return (
    <Card title={`Πωλήσεις ${v.year}`} subtitle="Το κόστος είναι ο μέσος όρος όσων είχες πληρώσει ως τότε, με τις χρεώσεις μέσα.">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-ink-400"><tr><th className={th}>Ημερομηνία</th><th className={th}>Ποσότητα</th><th className={th}>Πήρες</th><th className={th}>Κόστος</th><th className={th}>Κέρδος</th></tr></thead>
          <tbody>
            {v.sales.map((s) => (
              <tr key={s.id} className="border-t border-ink-800">
                <td className={cx(td, "whitespace-nowrap")}>{athens(s.at)}</td>
                <td className={td}>{quantity(s.quantity)} {s.symbol}</td>
                <td className={td}>{money(s.received_eur)}</td>
                <td className={td}>{money(s.cost_eur)}</td>
                <td className={td}>{s.gain_eur === null ? <Badge>Ανταλλαγή</Badge> : <span className={sign(s.gain_eur) < 0 ? "text-loss" : "text-gain"}>{signed(s.gain_eur)}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

function Folder() {
  const own = useApi<Papers>("/api/tax/documents");
  const act = useAction();
  const [inputKey, setInputKey] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const changed = () => window.dispatchEvent(new Event(REFRESH)); // the estimate above counts the papers too

  async function add(files: FileList | null) {
    if (!files?.length) return;
    let last: number | null = null;
    await act.run(async () => {
      for (const f of files) {
        const r = await api<{ id: number }>("/api/tax/documents", { method: "POST", body: f, headers: { "content-type": "application/octet-stream", "x-file-name": encodeURIComponent(f.name) } });
        last = r.id;
      }
    });
    setInputKey((k) => k + 1);
    if (last !== null) setOpen(last);
    changed();
  }

  return (
    <Card
      title="Ο φάκελος με τα αποδεικτικά"
      subtitle="Statements και αποδείξεις, κρυπτογραφημένα στον υπολογιστή σου και μέσα σε κάθε backup."
      actions={own.data && own.data.documents.length > 0 && <SaveLink href="/api/tax/folder.zip" className={ghost}>Λήψη όλων για τον λογιστή</SaveLink>}
    >
      <DataState of={own}>
        {(v) => {
          const missing = v.buys.filter((b) => !b.covered);
          return (
            <div className="space-y-5">
              {v.buys.length > 0 && (
                <div>
                  <p className="mb-1.5 text-sm text-ink-200">{missing.length === 0 ? "Όλες οι αγορές σου έχουν αποδεικτικό." : `${count(missing.length, "αγορά δεν έχει", "αγορές δεν έχουν")} αποδεικτικό, από ${v.buys.length}.`}</p>
                  <ProgressBar value={v.buys.length - missing.length} max={v.buys.length} label="Αγορές με αποδεικτικό" />
                </div>
              )}
              <Field label="Πρόσθεσε αρχεία" hint={`PDF, εικόνα, Excel ή CSV, έως ${v.file_bytes / MB} MB το καθένα. Χρησιμοποιείς ${number(v.used_bytes / MB, 1)} από ${v.all_bytes / MB} MB.`}>
                <Input key={inputKey} type="file" multiple accept=".pdf,.png,.jpg,.jpeg,.xlsx,.csv,.txt" disabled={act.busy} onChange={(e) => void add(e.target.files)} />
              </Field>
              {act.error && <Alert tone="critical">{act.error}</Alert>}
              {v.documents.length > 0 && (
                <ul className="divide-y divide-ink-800">
                  {v.documents.map((d) => (
                    <li key={d.id} className="py-3 text-sm">
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
                        <span className="min-w-0 max-w-full break-words font-medium [overflow-wrap:anywhere]">{d.name}</span>
                        <span className="text-xs text-ink-400">{number(d.size / 1024, 0)} KB · {athens(d.created_at)}</span>
                        <Badge tone={d.tx_ids.length ? "gain" : "warn"}>{d.tx_ids.length ? count(d.tx_ids.length, "αγορά", "αγορές") : "Διάλεξε αγορές"}</Badge>
                        <span className="flex gap-4 sm:ml-auto">
                          {v.buys.length > 0 && <button type="button" aria-expanded={open === d.id} onClick={() => setOpen(open === d.id ? null : d.id)} className="text-gold-300 hover:underline pointer-coarse:py-2">Ποιες αγορές δείχνει</button>}
                          <SaveLink href={`/api/tax/documents/${d.id}/file`} className="text-gold-300 hover:underline pointer-coarse:py-2">Λήψη</SaveLink>
                          <button type="button" disabled={act.busy} onClick={() => window.confirm(`Να σβηστεί το «${d.name}»; Δεν γυρίζει πίσω.`) && void act.run(async () => { await del(`/api/tax/documents/${d.id}`); changed(); })} className="text-ink-400 hover:text-loss pointer-coarse:py-2">Διαγραφή</button>
                        </span>
                      </div>
                      {open === d.id && <Covers key={d.tx_ids.join()} doc={d} buys={v.buys} onSaved={() => { setOpen(null); changed(); }} />}
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-xs text-ink-400">Δεν διαβάζω τα αρχεία και δεν κρίνω αν αρκούν: αυτό το λέει ο λογιστής σου. Κράτα και τα πρωτότυπα.</p>
            </div>
          );
        }}
      </DataState>
    </Card>
  );
}

/** Which purchases one paper proves. */
function Covers({ doc, buys, onSaved }: { doc: Papers["documents"][number]; buys: Papers["buys"]; onSaved: () => void }) {
  const act = useAction();
  const [chosen, setChosen] = useState(() => new Set(doc.tx_ids));
  const flip = (id: number) =>
    setChosen((s) => {
      const n = new Set(s);
      if (!n.delete(id)) n.add(id);
      return n;
    });
  return (
    <div className="enter mt-3 rounded-xl border border-ink-700 p-3">
      <div className="mb-2 flex flex-wrap gap-4 text-xs">
        <button type="button" className="text-gold-300 hover:underline pointer-coarse:py-1.5" onClick={() => setChosen(new Set([...doc.tx_ids, ...buys.filter((b) => !b.covered).map((b) => b.id)]))}>Όσες δεν έχουν χαρτί</button>
        <button type="button" className="text-ink-300 hover:underline pointer-coarse:py-1.5" onClick={() => setChosen(new Set())}>Καμία</button>
      </div>
      <ul className="max-h-64 space-y-1 overflow-auto">
        {buys.map((b) => (
          <li key={b.id}>
            <label className="flex items-center gap-2 py-1 pointer-coarse:py-2">
              <input type="checkbox" checked={chosen.has(b.id)} onChange={() => flip(b.id)} />
              <span className="min-w-0 flex-1">{athens(b.at)} · {quantity(b.quantity)} {b.symbol} · <span className="tabular-nums">{money(b.cost_eur)}</span></span>
              {!b.covered && <Badge tone="warn">Χωρίς χαρτί</Badge>}
            </label>
          </li>
        ))}
      </ul>
      <Button className="mt-3" disabled={act.busy} onClick={() => void act.run(async () => { await put(`/api/tax/documents/${doc.id}/covers`, { tx_ids: [...chosen] }); onSaved(); })}>Αποθήκευση ({chosen.size})</Button>
      {act.error && <div className="mt-2"><Alert tone="critical">{act.error}</Alert></div>}
    </div>
  );
}

function Rule({ v }: { v: TaxYear }) {
  const r = v.rule;
  const lines = [
    `Από 1/1/${r.start_year}: ${r.rate_pct}% στο καθαρό κέρδος από πωλήσεις. Έως ${money(r.free_eur)} τον χρόνο, τίποτα.`,
    "Μετράει η ημέρα που πουλάς, όχι η ημέρα που αγόρασες.",
    "Κόστος είναι η μέση τιμή όσων αγόρασες, μαζί με τις χρεώσεις.",
    r.swaps_taxed ? "Η ανταλλαγή ενός νομίσματος με άλλο μετράει σαν πώληση." : "Η ανταλλαγή ενός νομίσματος με άλλο δεν φορολογείται εκείνη τη στιγμή: το νέο παίρνει το κόστος του παλιού.",
    "Μετράει και όταν πληρώνεις αγαθά ή υπηρεσίες με κρυπτονομίσματα.",
    "Αγορά που δεν αποδεικνύεται μετράει σαν να κόστισε μηδέν.",
    `Ζημιά πάνω από ${money(r.free_eur)} μειώνει τα κέρδη των επόμενων ${r.carry_years} ετών. Το όριο των ${money(r.free_eur)} ελέγχεται αφού αφαιρεθεί.`,
    "Όσα δίνεις για να αγοράσεις κρυπτονομίσματα μετράνε στα τεκμήρια της χρονιάς: τα εισοδήματα που δηλώνεις πρέπει να τα καλύπτουν.",
  ];
  return (
    <Card title="Ο κανόνας με απλά λόγια" subtitle={r.law}>
      <ul className="list-disc space-y-1.5 pl-5 text-sm text-ink-200">{lines.map((x) => <li key={x}>{x}</li>)}</ul>
      <p className="mt-3 text-xs text-ink-400">
        Είναι εκτίμηση από τις κινήσεις που έχεις γράψει, όχι φορολογική συμβουλή. Το staking φορολογείται σαν τόκος, και τα airdrops, οι δωρεές και οι κληρονομιές έχουν άλλους κανόνες: δεν υπολογίζονται εδώ. Για κέρδη από πωλήσεις πριν από το {r.start_year} υπάρχει δήλωση χωρίς πρόστιμα έως {r.amnesty}: ρώτα τον λογιστή σου.{" "}
        <Link href="/statement" className="text-gold-300 hover:underline">Ετήσια κατάσταση →</Link>
      </p>
    </Card>
  );
}
