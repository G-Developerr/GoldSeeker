"use client";

import { useState } from "react";
import { Alert, Badge, Button, Card, Field, Input, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { athens, money, price, quantity } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import type { ImportPreview, ImportRow } from "@/lib/types";

const PATH = "/api/portfolio/import/revolut-x";
const STATUS: Record<ImportRow["status"], { label: string; tone: "gain" | "gold" | "default" | "loss" }> = {
  new: { label: "Νέα", tone: "gain" },
  possible_duplicate: { label: "Ίσως υπάρχει", tone: "gold" },
  duplicate: { label: "Υπάρχει ήδη", tone: "default" },
  skipped: { label: "Δεν αφορά", tone: "default" },
  error: { label: "Θέλει προσοχή", tone: "loss" },
};
const ORDER: ImportRow["status"][] = ["new", "possible_duplicate", "error", "duplicate", "skipped"];
const selectable = (r: ImportRow) => r.status === "new" || r.status === "possible_duplicate";

const send = <T,>(path: string, file: File) =>
  api<T>(path, { method: "POST", body: file, headers: { "content-type": "application/octet-stream" } });

/** Two steps: the file is read and shown, then the chosen lines are imported. Nothing is kept in between. */
export function RevolutImport({ onSaved }: { onSaved: () => Promise<void> | void }) {
  const act = useAction();
  const [inputKey, setInputKey] = useState(0); // a new key empties the file input
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [done, setDone] = useState<string | null>(null);

  function reset() {
    setFile(null);
    setPreview(null);
    setChosen(new Set());
    setInputKey((k) => k + 1);
  }

  async function pick(f: File | undefined) {
    setPreview(null);
    setDone(null);
    setFile(f ?? null);
    if (!f) return;
    const r = await act.run(() => send<ImportPreview>(`${PATH}/preview`, f));
    if (r) {
      setPreview(r);
      setChosen(new Set(r.rows.filter((x) => x.status === "new").map((x) => x.line)));
    } else {
      reset(); // so the same file can be chosen again after fixing it
    }
  }

  async function save() {
    if (!file) return;
    // One line of each trade is enough: its other movements follow. A long file must still fit in the address.
    const sent = new Set<number>();
    const lines = (preview?.rows ?? [])
      .filter((r) => {
        if (!chosen.has(r.line)) return false;
        if (r.group === null || r.status !== "new") return true;
        return sent.has(r.group) ? false : Boolean(sent.add(r.group));
      })
      .map((r) => r.line)
      .join(",");
    const r = await act.run(() => send<{ imported: number }>(`${PATH}?lines=${lines}`, file));
    if (r) {
      reset();
      setDone(r.imported === 1 ? "Μπήκε 1 κίνηση στο χαρτοφυλάκιο." : `Μπήκαν ${r.imported} κινήσεις στο χαρτοφυλάκιο.`);
      await onSaved();
    }
  }

  // The movements of one trade go in or stay out together.
  const toggle = (row: ImportRow) =>
    setChosen((s) => {
      const n = new Set(s);
      const on = !s.has(row.line);
      for (const r of preview?.rows ?? []) {
        if (r.line === row.line || (row.group !== null && r.group === row.group && r.status === "new")) {
          if (on) n.add(r.line);
          else n.delete(r.line);
        }
      }
      return n;
    });
  const rows = preview ? [...preview.rows].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || a.line - b.line) : [];

  return (
    <Card title="Εισαγωγή από αρχείο" subtitle="Revolut X, Binance ή Kraken: φέρνει τις αγορές και τις πωλήσεις σου, για να μην τις γράφεις μία μία.">
      <details className="mb-3 text-sm text-ink-300">
        <summary className="cursor-pointer text-gold-300">Πώς βγάζω το αρχείο;</summary>
        <p className="mt-2 font-medium text-ink-200">Revolut X</p>
        <ol className="mt-1 list-decimal space-y-1 pl-5">
          <li>Στο Revolut X άνοιξε τις ρυθμίσεις λογαριασμού και πήγαινε στα έγγραφα και αντίγραφα (Documents &amp; statements).</li>
          <li>Διάλεξε Account statement, το διάστημα που θέλεις, και μορφή Excel / CSV.</li>
          <li>Αν κατέβει αρχείο .xlsx, άνοιξέ το και αποθήκευσέ το ως CSV. Τα αγγλικά διαβάζονται πιο σίγουρα από άλλες γλώσσες.</li>
        </ol>
        <p className="mt-2 text-ink-400">
          <b className="font-medium text-ink-200">Binance:</b> στο Orders → Spot Order → Trade History πάτησε Export και κατέβασε το CSV. Όχι το «Transaction History».
        </p>
        <p className="mt-2 text-ink-400">
          <b className="font-medium text-ink-200">Kraken:</b> στο History → Export διάλεξε Trades (όχι Ledgers), μορφή CSV, και άνοιξε το αρχείο .zip που θα κατέβει.
        </p>
        <p className="mt-2 text-ink-400">
          Το αρχείο διαβάζεται μόνο στον υπολογιστή σου και δεν αποθηκεύεται. Οι ώρες του Revolut X θεωρούνται ώρα Ελλάδας, των άλλων δύο UTC.
        </p>
      </details>
      <Field label="Αρχείο CSV">
        <Input key={inputKey} type="file" accept=".csv,.txt,text/csv" disabled={act.busy} onChange={(e) => void pick(e.target.files?.[0])} />
      </Field>
      {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
      {done && <div className="mt-3"><Alert tone="success">{done}</Alert></div>}
      {preview && (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap gap-2">
            {ORDER.filter((s) => preview.counts[s]).map((s) => (
              <Badge key={s} tone={STATUS[s].tone}>{STATUS[s].label}: {preview.counts[s]}</Badge>
            ))}
            {preview.source && <Badge>{preview.source}</Badge>}
          </div>
          {rows.some((r) => r.exchanged) && (
            <p className="text-sm text-ink-300">Όταν πλήρωσες με άλλο νόμισμα (π.χ. USDT), η συναλλαγή γράφεται ως δύο κινήσεις: το ένα έφυγε, το άλλο ήρθε. Οι τιμές σε ευρώ είναι με την ισοτιμία εκείνης της ώρας.</p>
          )}
          {rows.length === 0 && <p className="text-sm text-ink-400">Το αρχείο δεν έχει κινήσεις.</p>}
          {rows.length > 0 && (
            <div className="max-h-96 overflow-auto">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-ink-900 text-xs text-ink-400">
                  <tr className="text-left">
                    <th className="py-1.5 pr-2" />
                    <th className="py-1.5 pr-3 font-medium">Ημερομηνία</th>
                    <th className="py-1.5 pr-3 font-medium">Κίνηση</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Ποσότητα</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Τιμή</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Χρέωση</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Σύνολο</th>
                    <th className="py-1.5 font-medium">Κατάσταση</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.line} className={cx("border-t border-ink-800", !selectable(r) && "text-ink-400")}>
                      <td className="py-1.5 pr-2">
                        {selectable(r) && (
                          <input type="checkbox" aria-label={`Γραμμή ${r.line % 1_000_000}: ${r.symbol}`} checked={chosen.has(r.line)} onChange={() => toggle(r)} />
                        )}
                      </td>
                      <td className="whitespace-nowrap py-1.5 pr-3">{r.executed_at ? athens(r.executed_at) : `γραμμή ${r.line % 1_000_000}`}</td>
                      <td className="py-1.5 pr-3">
                        {r.kind ? (r.kind === "buy" ? "Αγορά" : "Πώληση") : r.type} <span className="font-medium">{r.symbol}</span>
                        {r.name && <span className="ml-1 text-xs text-ink-400">{r.name}</span>}
                      </td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{quantity(r.quantity)}</td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{r.price_eur ? price(Number(r.price_eur)) : "—"}</td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{money(r.fee_eur)}</td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{money(r.total_eur)}</td>
                      <td className="py-1.5">
                        <Badge tone={STATUS[r.status].tone}>{STATUS[r.status].label}</Badge>
                        {r.reason && <div className="mt-0.5 text-xs text-ink-400">{r.reason}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={save} disabled={act.busy || chosen.size === 0}>Εισαγωγή ({chosen.size})</Button>
            <Button variant="ghost" onClick={reset} disabled={act.busy}>Άκυρο</Button>
            <span className="text-xs text-ink-400">Σύγκρινε πρώτα μία κίνηση με την απόδειξη στο {preview.source ?? "Revolut X"}: ποσότητα, τιμή και χρέωση.</span>
          </div>
        </div>
      )}
    </Card>
  );
}
