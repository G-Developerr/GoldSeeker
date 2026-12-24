"use client";

import { useState } from "react";
import { ImportTable, linesOf, newLines } from "@/components/import-table";
import { Alert, Button, Card, Field, Input } from "@/components/ui";
import { api } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { ImportPreview } from "@/lib/types";

const PATH = "/api/portfolio/import/revolut-x";
const send = <T,>(path: string, file: File, extra: Record<string, string> = {}) =>
  api<T>(path, { method: "POST", body: file, headers: { "content-type": "application/octet-stream", ...extra } });

/** Two steps: the file is read and shown, then the chosen lines are imported. Nothing is kept in between. */
export function RevolutImport({ onSaved }: { onSaved: () => Promise<void> | void }) {
  const act = useAction();
  const [inputKey, setInputKey] = useState(0); // a new key empties the file input
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [keep, setKeep] = useState(true);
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
      setChosen(newLines(r));
    } else {
      reset(); // so the same file can be chosen again after fixing it
    }
  }

  async function save() {
    if (!file) return;
    const lines = linesOf(preview, chosen).join(",");
    const r = await act.run(() => send<{ imported: number; kept: boolean; not_kept: string | null }>(`${PATH}?lines=${lines}`, file, keep ? { "x-keep-name": encodeURIComponent(file.name) } : {}));
    if (r) {
      reset();
      setDone(
        (r.imported === 1 ? "Μπήκε 1 κίνηση στο χαρτοφυλάκιο." : `Μπήκαν ${r.imported} κινήσεις στο χαρτοφυλάκιο.`) +
          (r.kept ? " Το αρχείο φυλάχτηκε στα αποδεικτικά." : r.not_kept ? ` Το αρχείο δεν φυλάχτηκε: ${r.not_kept}` : ""),
      );
      await onSaved();
    }
  }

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
          Το αρχείο διαβάζεται μόνο στον υπολογιστή σου. Φυλάγεται μόνο αν το ζητήσεις, ως αποδεικτικό. Οι ώρες του Revolut X θεωρούνται ώρα Ελλάδας, των άλλων δύο UTC.
        </p>
      </details>
      <Field label="Αρχείο CSV">
        <Input key={inputKey} type="file" accept=".csv,.txt,text/csv" disabled={act.busy} onChange={(e) => void pick(e.target.files?.[0])} />
      </Field>
      {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
      {done && <div className="mt-3"><Alert tone="success">{done}</Alert></div>}
      {preview && (
        <div className="mt-4 space-y-3">
          <ImportTable preview={preview} chosen={chosen} setChosen={setChosen} empty="Το αρχείο δεν έχει κινήσεις." />
          <label className="flex items-start gap-2 text-sm text-ink-200">
            <input type="checkbox" className="mt-1" checked={keep} onChange={(e) => setKeep(e.target.checked)} />
            <span>Κράτα και το αρχείο, κρυπτογραφημένο, ως αποδεικτικό αυτών των αγορών για την εφορία.</span>
          </label>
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
