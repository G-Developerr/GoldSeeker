"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useState } from "react";
import { DataState, LoadFailed, Settling, Stale } from "@/components/data-state";
import { CalibrationView, Pct } from "@/components/learning";
import { Skeleton } from "@/components/motion";
import { Alert, Badge, Button, Card, PageHeader, Stat, cx } from "@/components/ui";
import { athens, change, count, percent, price } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ASSET_STATUS } from "@/lib/labels";
import type { OutcomeStats, SignalOutcome, SignalRow } from "@/lib/types";

const HORIZON_LABEL: Record<number, string> = { 1: "1 ημέρα", 7: "7 ημέρες", 30: "30 ημέρες", 90: "90 ημέρες", 180: "180 ημέρες" };
const PAGE = 50;

function OutcomeCell({ o }: { o?: SignalOutcome }) {
  if (!o) return <span className="text-ink-500">αναμονή</span>;
  if (o.status !== "done") return <span className="text-ink-500" title={o.reason_label ?? undefined}>μ/δ</span>;
  const tip = [
    `Σε €: ${change(o.return_eur_pct)} (στο ζεύγος ${o.pair}: ${change(o.return_pct)})`,
    `Χειρότερο μέσα στο διάστημα (MAE): ${change(o.mae_pct)}`,
    `Καλύτερο μέσα στο διάστημα (MFE): ${change(o.mfe_pct)}`,
    `BTC: ${change(o.btc_return_eur_pct)} · ETH: ${change(o.eth_return_eur_pct)}`,
    o.first_touch ? `Πρώτο άγγιγμα: ${o.first_touch === "stop" ? "stop" : o.first_touch === "target" ? "στόχος" : "και τα δύο στο ίδιο κερί"}` : "Ούτε stop ούτε στόχος",
  ].join("\n");
  return (
    <span title={tip} className="cursor-help">
      <Pct v={o.return_eur_pct ?? o.return_pct} />
      {o.first_touch === "stop" && <span className="ml-1 text-[10px] text-loss">stop</span>}
      {o.first_touch === "target" && <span className="ml-1 text-[10px] text-gain">στόχος</span>}
    </span>
  );
}

export default function LearningPage() {
  const [scope, setScope] = useState<"episodes" | "all">("episodes");
  const [days, setDays] = useState(7);
  const [offset, setOffset] = useState(0);
  const page = useApi<OutcomeStats>(`/api/learning/outcomes?scope=${scope}`);
  const { data, loading } = page;
  const sigs = useApi<{ total: number; items: SignalRow[] }>(`/api/learning/signals?limit=${PAGE}&offset=${offset}&episodes=${scope === "episodes"}`);

  if (loading && !data) return <Skeleton />;
  if (!data) return <LoadFailed of={page} />;
  const h = data.horizons.find((x) => x.days === days) ?? data.horizons[0];

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Ακρίβεια Σημάτων"
        subtitle="Τι έγινε πραγματικά μετά από κάθε σήμα: 1, 7, 30, 90 και 180 ημέρες μετά, σε ευρώ, με τις χειρότερες/καλύτερες στιγμές και σύγκριση με BTC, ETH και μετρητά."
        actions={
          <div className="flex gap-2">
            <Button variant={scope === "episodes" ? "primary" : "ghost"} onClick={() => { setScope("episodes"); setOffset(0); }}>Επεισόδια</Button>
            <Button variant={scope === "all" ? "primary" : "ghost"} onClick={() => { setScope("all"); setOffset(0); }}>Όλα τα σήματα</Button>
          </div>
        }
      />

      <Settling of={page}>
      <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-3">
        <Stat label="Σήματα στο μητρώο" value={data.signals} hint="Αμετάβλητα: η αρχική πρόβλεψη δεν αλλάζει ποτέ" />
        <Stat label="Επεισόδια" value={data.episodes} hint="Πρώτη εμφάνιση ενός νομίσματος μετά από 7+ ημέρες" />
        <Stat label="Μετρήσεις σε αναμονή" value={data.pending} hint="Γίνονται αυτόματα όταν περάσει ο χρόνος" />
      </div>

      {scope === "episodes" ? (
        <Alert tone="info">
          Η έρευνα τρέχει κάθε 3 ώρες, οπότε το ίδιο νόμισμα μπορεί να βγει πολλές φορές στη σειρά. Εδώ μετράμε μόνο την πρώτη φορά (επεισόδιο),
          για να μη φαίνεται μία επιτυχία σαν δέκα.
        </Alert>
      ) : (
        <Alert tone="warning">Όλα τα σήματα, μαζί με τις επαναλήψεις: τα ποσοστά βαραίνουν υπέρ των νομισμάτων που βγήκαν πολλές φορές.</Alert>
      )}

      <div className="my-6 flex flex-wrap gap-2">
        {data.horizons.map((x) => (
          <Button key={x.days} variant={x.days === days ? "primary" : "ghost"} onClick={() => setDays(x.days)}>
            {HORIZON_LABEL[x.days]} <span className="text-xs opacity-70">({x.n_eur})</span>
          </Button>
        ))}
      </div>

      {h.n === 0 ? (
        <Card className="mb-6">
          <p className="text-sm text-ink-400">
            {data.pending > 0
              ? `${count(data.pending, "μέτρηση περιμένει", "μετρήσεις περιμένουν")} να έρθουν τιμές από τη Binance. Γίνονται μόνες τους, συνήθως μέσα σε ένα τέταρτο.`
              : `Δεν έχουν περάσει ακόμα ${HORIZON_LABEL[h.days]} από κανένα σήμα. Η μέτρηση γίνεται μόνη της.`}
            {data.signals === 0 && (
              <> Πρώτα χρειάζονται σήματα από την <Link href="/research" className="underline">έρευνα</Link>.</>
            )}
          </p>
        </Card>
      ) : (
        <>
          {h.small_sample && (
            <div className="mb-4">
              <Alert tone="warning">Λίγα δεδομένα ({count(h.n_eur, "μέτρηση", "μετρήσεις")}): τα ποσοστά αλλάζουν πολύ με κάθε νέο σήμα. Μην βγάζεις συμπεράσματα ακόμα.</Alert>
            </div>
          )}
          <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Έκλεισαν πάνω από την είσοδο" value={percent(h.hit_rate_pct)} hint={`σε ευρώ, ${HORIZON_LABEL[h.days]} μετά`} tone="gold" />
            <Stat label="Μέση απόδοση" value={<Pct v={h.avg_return_pct} />} hint={`Διάμεσος ${change(h.median_return_pct)} · από ${change(h.worst_pct)} έως ${change(h.best_pct)}`} />
            <Stat label="Νίκησαν το BTC" value={percent(h.beat_btc_pct)} hint={`Μέση διαφορά ${change(h.avg_excess_vs_btc_pct)} · BTC ${change(h.avg_btc_pct)} · ETH ${change(h.avg_eth_pct)} · μετρητά 0%`} />
            <Stat label="Χειρότερο / καλύτερο ενδιάμεσα" value={<><Pct v={h.avg_mae_pct} /> / <Pct v={h.avg_mfe_pct} /></>} hint="Μέσο MAE / MFE: πόσο έπεσε ή ανέβηκε στο μεταξύ" />
          </div>
          <div className="mb-6 grid gap-6 lg:grid-cols-2">
            <Card title="Stop και στόχος" subtitle="Αν η τιμή άγγιξε το επίπεδο ακύρωσης (stop) ή την αντίσταση (στόχο) μέσα στο διάστημα.">
              <ul className="space-y-2 text-sm">
                <li className="flex justify-between"><span>Άγγιξαν το stop</span><span className="tabular-nums">{percent(h.stop_hit_pct)}</span></li>
                <li className="flex justify-between"><span>Ο στόχος ήρθε πριν από το stop</span><span className="tabular-nums">{percent(h.target_first_pct)}</span></li>
                <li className="flex justify-between text-ink-400"><span>Μετρήσεις χωρίς δεδομένα (π.χ. το ζεύγος σταμάτησε)</span><span className="tabular-nums">{h.n_unavailable}</span></li>
              </ul>
            </Card>
            <Card title="Ανά ετικέτα σήματος">
              <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="text-xs text-ink-400">
                  <tr className="text-left">
                    <th className="py-1 font-medium">Ετικέτα</th>
                    <th className="py-1 text-right font-medium">Πλήθος</th>
                    <th className="py-1 text-right font-medium">Πάνω</th>
                    <th className="py-1 text-right font-medium">Μέση</th>
                    <th className="py-1 text-right font-medium">vs BTC</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(h.by_status).map(([k, v]) => (
                    <tr key={k} className="border-t border-ink-800">
                      <td className="py-1">{ASSET_STATUS[k]?.label ?? k}</td>
                      <td className="py-1 text-right tabular-nums">{v.n_eur}</td>
                      <td className="py-1 text-right tabular-nums">{percent(v.hit_rate_pct)}</td>
                      <td className="py-1 text-right"><Pct v={v.avg_return_pct} /></td>
                      <td className="py-1 text-right"><Pct v={v.avg_excess_vs_btc_pct} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            </Card>
          </div>
          <Card title={`Βαθμονόμηση · ${HORIZON_LABEL[h.days]}`} className="mb-6">
            <CalibrationView c={h.calibration} event={`το νόμισμα θα είναι πιο ψηλά σε ${HORIZON_LABEL[h.days]}`} />
          </Card>
        </>
      )}

      </Settling>

      <Card
        title="Κάθε σήμα και τι έγινε μετά"
        subtitle="Απόδοση σε ευρώ από την πρώτη τιμή μετά τη δημοσίευση. Πέρνα το ποντίκι ή πάτα πάνω σε έναν αριθμό για λεπτομέρειες."
      >
        <DataState of={sigs} isEmpty={(d) => d.items.length === 0} empty={<p className="text-sm text-ink-400">Δεν υπάρχουν σήματα ακόμα.</p>}>
          {(d) => (
            <>
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-xs text-ink-400">
                    <tr className="text-left">
                      <th className="py-1 pr-3 font-medium">Δημοσίευση</th>
                      <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                      <th className="py-1 pr-3 font-medium">Ετικέτα</th>
                      <th className="py-1 pr-3 text-right font-medium">Σκορ</th>
                      <th className="py-1 pr-3 text-right font-medium">Τιμή</th>
                      {[1, 7, 30, 90, 180].map((day) => (
                        <th key={day} className="py-1 pr-3 text-right font-medium">{day}η</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {d.items.map((s) => (
                      <tr key={s.id} className="border-t border-ink-800">
                        <td className="py-1 pr-3 text-ink-300">{athens(s.created_at)}</td>
                        <td className="py-1 pr-3">
                          <Link href={`/asset?id=${s.coingecko_id}`} className="font-medium hover:text-gold-300">{s.symbol}</Link>
                          {!s.episode && <span className="ml-1 text-[10px] text-ink-500">επανάληψη</span>}
                        </td>
                        <td className="py-1 pr-3"><Badge tone={ASSET_STATUS[s.status]?.tone ?? "default"}>{ASSET_STATUS[s.status]?.label ?? s.status}</Badge></td>
                        <td className="py-1 pr-3 text-right tabular-nums">{s.score ?? "—"}</td>
                        <td className="py-1 pr-3 text-right tabular-nums">{price(s.price_eur)}</td>
                        {[1, 7, 30, 90, 180].map((day) => (
                          <td key={day} className={cx("py-1 pr-3 text-right")}><OutcomeCell o={s.outcomes[String(day)]} /></td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="mt-3 flex items-center justify-between text-xs text-ink-400">
                <span>{offset + 1}–{Math.min(offset + PAGE, d.total)} από {d.total}</span>
                <div className="flex gap-2">
                  <Button variant="ghost" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Νεότερα</Button>
                  <Button variant="ghost" disabled={offset + PAGE >= d.total} onClick={() => setOffset(offset + PAGE)}>Παλαιότερα</Button>
                </div>
              </div>
            </>
          )}
        </DataState>
      </Card>
      <Glossary terms={["brier", "drawdown"]} />
    </>
  );
}
