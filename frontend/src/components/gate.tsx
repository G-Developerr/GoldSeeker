"use client";

import Link from "next/link";
import { BetweenChart } from "./between-chart";
import { Criteria } from "./criteria";
import { DataState } from "./data-state";
import { Card } from "./ui";
import { change, count, number1, shortDay } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { BtcGate, WaitingRow } from "@/lib/types";

const dollars = (v: number | null) => (v === null ? "—" : `${v.toLocaleString("el-GR", { maximumFractionDigits: 0 })} $`);

/** Where Bitcoin stands from the line that opens and closes the rule. */
function Distance({ gap }: { gap: number }) {
  const reach = Math.max(25, Math.ceil((Math.abs(gap) * 1.25) / 5) * 5);
  const at = Math.max(-1, Math.min(1, gap / reach)) * 50;
  return (
    <div className="my-5 px-1" role="img" aria-label={`Το Bitcoin είναι ${number1(Math.abs(gap))}% ${gap < 0 ? "κάτω" : "πάνω"} από τον μέσο όρο των 200 ημερών`}>
      <div className="relative h-2.5 rounded-full" style={{ background: "linear-gradient(90deg, color-mix(in srgb, var(--color-loss) 55%, transparent), var(--color-ink-700) 50%, color-mix(in srgb, var(--color-gain) 55%, transparent))" }}>
        <span className="absolute -inset-y-2 left-1/2 w-0.5 -translate-x-1/2 rounded bg-ink-200" />
        <span className="gate-walk absolute inset-0" style={{ transform: `translateX(${at}%)` }}>
          <span className="absolute left-1/2 top-1/2 h-5 w-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-ink-950 bg-gold-400 shadow-[0_0_14px_rgb(233_194_90/0.55)]" />
        </span>
      </div>
      <div className="mt-3 flex justify-between text-xs text-ink-400">
        <span>−{reach}%</span>
        <span>Μέσος όρος</span>
        <span>+{reach}%</span>
      </div>
    </div>
  );
}

function Before({ g }: { g: BtcGate }) {
  const b = g.before;
  const year = b.from.slice(0, 4);
  if (!b.long || b.median === null || b.longest === null) return null;
  return (
    <p className="text-sm text-ink-300">
      Από το {year} το Bitcoin έμεινε κάτω από τον μέσο όρο των 200 ημερών για {b.long_days} ημέρες ή περισσότερο {count(b.long, "φορά", "φορές")}. Οι μισές κράτησαν ως {b.median} ημέρες, η μεγαλύτερη {b.longest}.
      {" "}Είναι λίγες φορές: δείχνουν τι έχει γίνει, όχι πότε θα τελειώσει τώρα.
    </p>
  );
}

/** What the rule waits for, instead of an empty page. */
export function GateCard({ waiting }: { waiting: WaitingRow[] }) {
  const api = useApi<BtcGate | null>("/api/opportunities/gate");
  if (!api.loading && !api.error && !api.data) return null;
  return (
    <Card title="Η πόρτα του κανόνα: Bitcoin και μέσος όρος 200 ημερών" subtitle="Νέα σήματα βγαίνουν μόνο όσο το Bitcoin κλείνει την ημέρα πάνω από τον μέσο όρο 200 ημερών (EMA200)." className="mb-6">
      <DataState of={api}>
        {(g) => (
          <>
            <p className="text-sm text-ink-200">
              {g.state === "below" ? (
                <>
                  <b className="text-loss">Κλειστή</b> από τις {shortDay(g.since)} ({count(g.days, "ημέρα", "ημέρες")}). Με τον σημερινό μέσο όρο το Bitcoin θέλει <b className="tabular-nums text-ink-100">{change(g.need_pct)}</b>. Ο μέσος όρος όμως κατεβαίνει κι αυτός όσο περνούν οι μέρες.
                </>
              ) : (
                <>
                  <b className="text-gain">Ανοιχτή</b> από τις {shortDay(g.since)} ({count(g.days, "ημέρα", "ημέρες")}). Το Bitcoin έκλεισε <b className="tabular-nums text-ink-100">{number1(Math.abs(g.gap_pct))}%</b> πάνω από τον μέσο όρο.
                </>
              )}
            </p>
            <Distance gap={g.gap_pct} />
            <BetweenChart points={g.points.map((p) => ({ day: p.day, value: p.close, base: p.ema, more: (p.close / p.ema - 1) * 100 }))} names={["Bitcoin", "Μέσος όρος 200 ημερών", "Απόσταση"]} label="Κλείσιμο του Bitcoin και μέσος όρος 200 ημερών, τον τελευταίο χρόνο" show={dollars} showMore={change} unit=" $" />
            <div className="mt-4 space-y-3">
              <Before g={g} />
              {waiting.length > 0 && (
                <div className="text-sm">
                  <p className="text-ink-300">{waiting.length === 1 ? "Ένα νόμισμα έχει καλή τεχνική εικόνα και περιμένει" : `${waiting.length} νομίσματα έχουν καλή τεχνική εικόνα και περιμένουν`} το Bitcoin. Τα 10 καλύτερα περνούν και τους υπόλοιπους ελέγχους μετά από κάθε σάρωση. Δεν είναι πρόταση για αγορά:</p>
                  <ul className="mt-2 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                    {waiting.slice(0, 12).map((a) => (
                      <li key={a.coingecko_id}>
                        <Link href={`/asset?id=${encodeURIComponent(a.coingecko_id)}`} className="lit block h-full rounded-lg border border-ink-700 p-3 hover:border-gold-600">
                          <span className="flex items-baseline justify-between gap-2"><span className="font-medium">{a.symbol}</span>{a.passes && <span className="text-xs text-gold-300">όλα εκτός από το Bitcoin</span>}</span>
                          <Criteria checks={a.checks} />
                        </Link>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
              <p className="text-xs text-ink-400">Τιμές κλεισίματος του Binance σε δολάρια (USDT), όπως τις διαβάζει ο κανόνας, ως τις {shortDay(g.day)}. Όταν αλλάξει κατάσταση έρχεται ειδοποίηση.</p>
            </div>
          </>
        )}
      </DataState>
    </Card>
  );
}
