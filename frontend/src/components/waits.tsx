"use client";

import { useState } from "react";
import { Settling, Trouble } from "@/components/data-state";
import { Badge, Button, Card, cx } from "@/components/ui";
import { del, post } from "@/lib/api";
import { athens, count, number, percent } from "@/lib/format";
import { REFRESH, useAction, useApi } from "@/lib/hooks";
import type { Precheck, WaitRow, Waits, WaitStudy } from "@/lib/types";

/** What waiting a day did in the past. The numbers come from the study, once measured and never tuned. */
function Past({ s }: { s: WaitStudy }) {
  return (
    <p className="mt-3 text-xs text-ink-400">
      Σε {number(s.events, 0)} απότομες ανόδους {s.coins} νομισμάτων από το 2018, μία μέρα μετά η τιμή ήταν χαμηλότερη στο {s.cheaper_pct}% των περιπτώσεων (πιθανό εύρος {s.low_pct}% έως {s.high_pct}%).
      Η διάμεση διαφορά ήταν μόνο {percent(s.median_pct)}, και μία φορά χάθηκε άνοδος {percent(s.worst_missed_pct)}. Είναι φρένο στη βιασύνη, όχι τρόπος να βρεις καλύτερη τιμή.
    </p>
  );
}

/** Under the check before a purchase: a pause of a day, only when the coin has already run up. */
export function WaitCard({ r, onChanged }: { r: Precheck; onChanged: () => Promise<void> }) {
  const act = useAction();
  const w = r.wait.active;
  if (!w && !r.wait.suggest) return null;
  const go = (f: () => Promise<unknown>) =>
    act.run(async () => {
      await f();
      await onChanged();
      window.dispatchEvent(new Event(REFRESH));
    });
  return (
    <Card title={w ? "Περιμένεις πριν αποφασίσεις" : "Έχει ήδη ανέβει απότομα"} className="border-gold-600/60">
      <p className="text-sm text-ink-200">
        {w
          ? `Έως ${athens(w.until)}. Θα σου το θυμίσω, και μετά θα δεις τι έκανε η τιμή όσο περίμενες.`
          : `Το ${r.symbol} έτρεξε πολύ τις τελευταίες μέρες. Μπορείς να δώσεις στον εαυτό σου 24 ώρες πριν αποφασίσεις.`}
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        {w ? (
          <Button variant="ghost" disabled={act.busy} onClick={() => void go(() => post(`/api/waits/${w.id}/stop`))}>Σταματάω την αναμονή</Button>
        ) : (
          <Button disabled={act.busy} onClick={() => void go(() => post("/api/waits", { coingecko_id: r.coingecko_id, amount_eur: r.amount_eur }))}>Περιμένω 24 ώρες</Button>
        )}
        {act.error && <span role="alert" className="text-sm text-loss">{act.error}</span>}
      </div>
      <Past s={r.wait.study} />
    </Card>
  );
}

const SIDE = { cheaper: "Έγινε φθηνότερο", dearer: "Έγινε ακριβότερο", same: "Έμεινε ίδιο" };

function state(w: WaitRow) {
  if (w.status === "waiting") return <Badge tone="gold">Έως {athens(w.until)}</Badge>;
  if (w.status === "measuring") return <Badge>Μετριέται</Badge>;
  if (w.status === "stopped") return <Badge>Σταμάτησε</Badge>;
  if (w.side === null) return <Badge>Χωρίς στοιχεία τιμής</Badge>;
  return <Badge tone={w.side === "cheaper" ? "gain" : w.side === "dearer" ? "warn" : "default"}>{SIDE[w.side]}</Badge>;
}

/** The owner's own waits, with what the price did in each. Nothing is shown before the first one. */
export function WaitHistory() {
  const own = useApi<Waits>("/api/waits");
  const act = useAction();
  const [all, setAll] = useState(false);
  const v = own.data;
  if (!v) return own.error ? <div className="mt-6"><Trouble of={own} /></div> : null;
  if (v.items.length === 0) return null;
  const rows = all ? v.items : v.items.slice(0, 5);
  return (
    <Card
      className="mt-6"
      title="Οι αναμονές σου"
      subtitle={
        v.measured === 0
          ? "Μόλις περάσουν οι 24 ώρες, θα δεις εδώ αν ωφέλησε."
          : `Μετρημένες ${v.measured}: φθηνότερο μετά ${v.cheaper}, ακριβότερο ${v.dearer}. Μέση μεταβολή ${percent(v.mean_pct)}.${v.measured < 20 ? " Μικρό δείγμα για συμπέρασμα." : ""}`
      }
    >
      <Settling of={own}>
        <ul className="divide-y divide-ink-800 text-sm">
          {rows.map((w) => (
            <li key={w.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2">
              <span className="font-medium">{w.symbol}</span>
              <span className="text-xs text-ink-400">από {athens(w.started_at)}</span>
              {state(w)}
              {w.change_pct !== null && <span className={cx("tabular-nums", w.side === "cheaper" ? "text-gain" : "text-ink-200")}>{percent(w.change_pct)}</span>}
              <button type="button" disabled={act.busy} aria-label={`Διαγραφή αναμονής ${w.symbol}`} onClick={() => void act.run(async () => { await del(`/api/waits/${w.id}`); await own.reload(); })} className="ml-auto text-xs text-ink-400 hover:text-loss pointer-coarse:py-2">
                Διαγραφή
              </button>
            </li>
          ))}
        </ul>
      </Settling>
      {v.items.length > 5 && <button type="button" onClick={() => setAll(!all)} className="mt-2 text-sm text-gold-300 hover:underline">{all ? "Λιγότερες" : `Όλες (${count(v.items.length, "αναμονή", "αναμονές")})`}</button>}
      {act.error && <p role="alert" className="mt-2 text-sm text-loss">{act.error}</p>}
    </Card>
  );
}
