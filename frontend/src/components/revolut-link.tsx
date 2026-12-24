"use client";

import { useEffect, useRef, useState } from "react";
import { Trouble } from "@/components/data-state";
import { ImportTable, linesOf, newLines } from "@/components/import-table";
import { Alert, Badge, Button, Card, Field, Input } from "@/components/ui";
import { del, post } from "@/lib/api";
import { athens, quantity } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { RevolutLink, RevolutRead } from "@/lib/types";

const PATH = "/api/revolut-x";

/** The read-only connection with the exchange: three steps to connect, one button to see what is new. */
export function RevolutLinkCard({ onSaved }: { onSaved: () => Promise<void> | void }) {
  const link = useApi<RevolutLink>(PATH);
  const act = useAction();
  const [read, setRead] = useState<RevolutRead | null>(null);
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [done, setDone] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const v = link.data;
  const ready = v !== null;
  useEffect(() => {
    // The page grows after it has opened, so the browser's own jump lands too early.
    if (ready && window.location.hash === "#revolut") box.current?.scrollIntoView({ block: "start" });
  }, [ready]);

  async function look(everything: boolean) {
    setDone(null);
    setRead(null);
    const r = await act.run(() => post<RevolutRead>(`${PATH}/read${everything ? "?everything=true" : ""}`));
    if (r) {
      setRead(r);
      setChosen(newLines(r));
    }
    await link.reload();
  }

  function refs() {
    const lines = new Set(linesOf(read, chosen));
    return (read?.rows ?? []).filter((r) => r.ref && lines.has(r.line)).map((r) => r.ref);
  }

  /** The one order, with all its movements, is not asked about again. */
  async function ignore(ref: string) {
    const order = ref.split(":")[0];
    const ok = await act.run(() => post(`${PATH}/ignore`, { refs: [ref] }));
    if (ok === undefined || !read) return;
    const gone = new Set(read.rows.filter((r) => r.ref?.startsWith(order)).map((r) => r.line));
    const rows = read.rows.filter((r) => !gone.has(r.line));
    const counts: RevolutRead["counts"] = {};
    for (const r of rows) counts[r.status] = (counts[r.status] ?? 0) + 1;
    setRead({ ...read, rows, counts });
    setChosen((s) => new Set([...s].filter((x) => !gone.has(x))));
    await link.reload();
  }

  async function save() {
    const r = await act.run(() => post<{ imported: number }>(`${PATH}/accept`, { refs: refs() }));
    if (!r) return;
    setRead(null);
    setDone(r.imported === 1 ? "Μπήκε 1 κίνηση στο χαρτοφυλάκιο." : `Μπήκαν ${r.imported} κινήσεις στο χαρτοφυλάκιο.`);
    await link.reload();
    await onSaved();
  }

  return (
    <div id="revolut" ref={box} className="scroll-mt-20">
      <Card
        title="Σύνδεση με Revolut X"
        subtitle="Μόνο για ανάγνωση: φέρνει όσα αγόρασες και πούλησες. Δεν μπορεί να αγοράσει, να πουλήσει ή να στείλει τίποτα."
        actions={v?.linked && <Badge tone={v.error ? "warn" : "gain"}>{v.error ? "Θέλει προσοχή" : "Συνδεδεμένο"}</Badge>}
      >
        {!v && <Trouble of={link} />}
        {v && !v.linked && <Connect v={v} onChanged={link.reload} />}
        {v?.linked && (
          <div className="space-y-4">
            {v.error && <Alert tone="warning">{v.error}</Alert>}
            <div className="flex flex-wrap items-center gap-3">
              <Button onClick={() => void look(false)} disabled={act.busy}>{act.busy ? "Διαβάζω…" : v.waiting ? `Δες τι νέο υπάρχει (${v.waiting})` : "Δες τι νέο υπάρχει"}</Button>
              <span className="text-xs text-ink-400">{v.last_ok_at ? `Διαβάστηκε ${athens(v.last_ok_at)}. Ελέγχεται κάθε ώρα.` : "Δεν έχει διαβαστεί ακόμα. Η πρώτη φορά μπορεί να πάρει ένα με δύο λεπτά."}</span>
            </div>
            {v.attention > 0 && !read && (
              <Alert tone="info">{v.attention === 1 ? "1 κίνηση δεν μπορεί να μπει όπως είναι." : `${v.attention} κινήσεις δεν μπορούν να μπουν όπως είναι.`} Πάτησε «Δες τι νέο υπάρχει» για να δεις γιατί.</Alert>
            )}
            <label className="flex items-start gap-2 text-sm text-ink-200">
              <input type="checkbox" className="mt-1" checked={v.auto} disabled={act.busy} onChange={(e) => { const auto = e.target.checked; void act.run(async () => { await post(`${PATH}/auto`, { auto }); await link.reload(); }); }} />
              <span>Οι σίγουρες κινήσεις να μπαίνουν μόνες τους. Όσες μοιάζουν με κάτι που έχεις ήδη γράψει περιμένουν πάντα το ναι σου.</span>
            </label>
          </div>
        )}
        {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
        {done && <div className="mt-3"><Alert tone="success">{done}</Alert></div>}
        {read && (
          <div className="enter mt-4 space-y-3">
            <ImportTable preview={read} chosen={chosen} setChosen={setChosen} onIgnore={act.busy ? undefined : ignore} empty="Καμία νέα κίνηση από το Revolut X." />
            {read.rows.length > 0 && <p className="text-xs text-ink-400">Με το «Άφησέ την έξω» μια κίνηση δεν ξαναεμφανίζεται. Τη βρίσκεις πάλι με το «Διάβασε τα πάντα από την αρχή».</p>}
            {read.differences.length > 0 && (
              <Alert tone="info">
                {`Το υπόλοιπο δεν είναι ίδιο με όσα έχεις γράψει${read.waiting ? ", ίσως επειδή κάποιες κινήσεις περιμένουν" : ""}:\n`}
                {read.differences.map((d) => `${d.symbol}: ${quantity(d.there)} στο Revolut X, ${quantity(d.here)} εδώ`).join("\n")}
                {"\nΜια μεταφορά ή ανταμοιβή αλλάζει το υπόλοιπο χωρίς να είναι αγορά."}
              </Alert>
            )}
            <div className="flex flex-wrap items-center gap-3">
              {read.rows.length > 0 && <Button onClick={() => void save()} disabled={act.busy || chosen.size === 0}>Εισαγωγή ({chosen.size})</Button>}
              <Button variant="ghost" onClick={() => setRead(null)} disabled={act.busy}>Κλείσιμο</Button>
            </div>
          </div>
        )}
        {v?.linked && (
          <div className="mt-4 flex flex-wrap gap-x-5 gap-y-2 border-t border-ink-800 pt-3 text-sm">
            <button type="button" disabled={act.busy} onClick={() => void look(true)} className="text-gold-300 hover:underline pointer-coarse:py-1.5">Διάβασε τα πάντα από την αρχή</button>
            <button
              type="button"
              disabled={act.busy}
              onClick={() => {
                if (window.confirm("Να αποσυνδεθεί το Revolut X; Το κλειδί σβήνεται από εδώ. Όσες κινήσεις μπήκαν μένουν. Σβήσε το κλειδί και στο Revolut X."))
                  void act.run(async () => { await del(PATH); setRead(null); await link.reload(); });
              }}
              className="text-ink-300 hover:text-loss pointer-coarse:py-1.5"
            >
              Αποσύνδεση
            </button>
          </div>
        )}
      </Card>
    </div>
  );
}

function Connect({ v, onChanged }: { v: RevolutLink; onChanged: () => Promise<void> }) {
  const act = useAction();
  const [key, setKey] = useState("");
  const [copied, setCopied] = useState(false);
  const area = useRef<HTMLTextAreaElement>(null);
  async function copy() {
    try {
      await navigator.clipboard.writeText(v.public_key ?? "");
      setCopied(true);
    } catch {
      area.current?.select(); // the browser did not allow it: it is marked, ready for Ctrl+C
    }
  }
  if (!v.public_key)
    return (
      <>
        <p className="text-sm text-ink-300">Χρειάζεται λογαριασμός Revolut X από υπολογιστή (όχι τα κρυπτονομίσματα της απλής εφαρμογής Revolut). Το κλειδί φτιάχνεται εδώ, στον υπολογιστή σου, και το ιδιωτικό του μέρος δεν φεύγει ποτέ.</p>
        <Button className="mt-3" disabled={act.busy} onClick={() => void act.run(async () => { await post(`${PATH}/start`); await onChanged(); })}>Ξεκίνα τη σύνδεση</Button>
        {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
      </>
    );
  return (
    <ol className="space-y-5 text-sm text-ink-200">
      <li>
        <p><b className="text-gold-300">1.</b> Αντίγραψε το δημόσιο κλειδί. Δεν είναι μυστικό.</p>
        <textarea ref={area} readOnly rows={3} value={v.public_key} aria-label="Δημόσιο κλειδί" onFocus={(e) => e.target.select()} className="mt-2 w-full resize-none break-all rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 font-mono text-xs text-ink-200" />
        <Button variant="ghost" className="mt-1" onClick={() => void copy()}>{copied ? "Αντιγράφηκε" : "Αντιγραφή"}</Button>
      </li>
      <li>
        <p><b className="text-gold-300">2.</b> Στο Revolut X άνοιξε Profile → API Keys, φτιάξε νέο κλειδί και βάλε εκεί το δημόσιο κλειδί.</p>
        <p className="mt-1 text-warn">Διάλεξε μόνο δικαίωμα ανάγνωσης (read-only). Μη δώσεις δικαίωμα για εντολές.</p>
      </li>
      <li>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void act.run(async () => { await post(`${PATH}/key`, { api_key: key }); setKey(""); await onChanged(); });
          }}
          className="flex flex-wrap items-end gap-3"
        >
          <div className="min-w-0 flex-1 basis-64">
            <Field label="3. Το API key που σου έδωσε (64 χαρακτήρες)">
              <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
            </Field>
          </div>
          <Button type="submit" disabled={act.busy || !key.trim()}>{act.busy ? "Δοκιμάζω…" : "Σύνδεση"}</Button>
        </form>
        {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
        <button type="button" disabled={act.busy} onClick={() => void act.run(async () => { await del(PATH); await onChanged(); })} className="mt-3 text-xs text-ink-400 hover:text-ink-200">Άκυρο</button>
      </li>
    </ol>
  );
}
