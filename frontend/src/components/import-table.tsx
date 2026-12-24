"use client";

import { Badge, cx } from "@/components/ui";
import { athens, money, price, quantity } from "@/lib/format";
import type { ImportPreview, ImportRow } from "@/lib/types";

const STATUS: Record<ImportRow["status"], { label: string; tone: "gain" | "gold" | "default" | "loss" }> = {
  new: { label: "Νέα", tone: "gain" },
  possible_duplicate: { label: "Ίσως υπάρχει", tone: "gold" },
  duplicate: { label: "Υπάρχει ήδη", tone: "default" },
  skipped: { label: "Δεν αφορά", tone: "default" },
  error: { label: "Θέλει προσοχή", tone: "loss" },
};
const ORDER: ImportRow["status"][] = ["new", "possible_duplicate", "error", "duplicate", "skipped"];
const selectable = (r: ImportRow) => r.status === "new" || r.status === "possible_duplicate";

export const newLines = (p: ImportPreview) => new Set(p.rows.filter((x) => x.status === "new").map((x) => x.line));

/** One line of each trade is enough: its other movements follow. A long file must still fit in the address. */
export function linesOf(preview: ImportPreview | null, chosen: Set<number>): number[] {
  const sent = new Set<number>();
  return (preview?.rows ?? [])
    .filter((r) => {
      if (!chosen.has(r.line)) return false;
      if (r.group === null || r.status !== "new") return true;
      return sent.has(r.group) ? false : Boolean(sent.add(r.group));
    })
    .map((r) => r.line);
}

/** What was found in a file or at the exchange, with a box in front of whatever can go in. */
export function ImportTable({ preview, chosen, setChosen, onIgnore, empty }: { preview: ImportPreview; chosen: Set<number>; setChosen: (f: (s: Set<number>) => Set<number>) => void; onIgnore?: (ref: string) => Promise<void>; empty: string }) {
  // The movements of one trade go in or stay out together.
  const toggle = (row: ImportRow) =>
    setChosen((s) => {
      const n = new Set(s);
      const on = !s.has(row.line);
      for (const r of preview.rows) {
        if (r.line === row.line || (row.group !== null && r.group === row.group && r.status === "new")) {
          if (on) n.add(r.line);
          else n.delete(r.line);
        }
      }
      return n;
    });
  const rows = [...preview.rows].sort((a, b) => ORDER.indexOf(a.status) - ORDER.indexOf(b.status) || a.line - b.line);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {ORDER.filter((s) => preview.counts[s]).map((s) => (
          <Badge key={s} tone={STATUS[s].tone}>{STATUS[s].label}: {preview.counts[s]}</Badge>
        ))}
        {preview.source && <Badge>{preview.source}</Badge>}
      </div>
      {rows.some((r) => r.exchanged) && (
        <p className="text-sm text-ink-300">Όταν πλήρωσες με άλλο νόμισμα (π.χ. USDT), η συναλλαγή γράφεται ως δύο κινήσεις: το ένα έφυγε, το άλλο ήρθε. Οι τιμές σε ευρώ είναι με την ισοτιμία εκείνης της ώρας.</p>
      )}
      {rows.length === 0 && <p className="text-sm text-ink-400">{empty}</p>}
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
                    {onIgnore && r.ref && r.status !== "new" && r.status !== "duplicate" && (
                      <button type="button" onClick={() => void onIgnore(r.ref ?? "")} className="mt-0.5 block text-xs text-gold-300 hover:underline pointer-coarse:py-1.5">Άφησέ την έξω</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
