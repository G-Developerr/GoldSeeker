"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { LineChart, Pct, signTone } from "@/components/learning";
import { Alert, Button, Card, Field, Input, PageHeader, Select, Spinner, Stat, cx } from "@/components/ui";
import { post, put } from "@/lib/api";
import { athens, money, price, shortDay } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { AssetRow, CycleDetail, PaperPosition, PaperState } from "@/lib/types";

export default function Page() {
  return (
    <Suspense fallback={<div className="flex justify-center py-20"><Spinner /></div>}>
      <PaperPage />
    </Suspense>
  );
}

const CLOSE_LABEL: Record<string, string> = { stop: "stop", target: "στόχος", trail: "κινούμενο stop", regime: "BTC κάτω από EMA200" };

function OpenAccount({ onDone, reset }: { onDone: (s: PaperState) => void; reset?: boolean }) {
  const [start, setStart] = useState("1000");
  const act = useAction();
  return (
    <div className="space-y-3">
      <Field label="Αρχικό εικονικό ποσό (€)" hint="Ψεύτικα χρήματα: κανένα αληθινό ευρώ δεν μετακινείται ποτέ.">
        <Input type="number" min={10} step="1" value={start} onChange={(e) => setStart(e.target.value)} className="w-48" />
      </Field>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      <Button
        variant={reset ? "danger" : "primary"}
        disabled={act.busy}
        onClick={() =>
          act.run(async () => {
            if (reset && !window.confirm("Να κλείσει ο τωρινός εικονικός λογαριασμός και να ανοίξει νέος; Το ιστορικό κρατιέται.")) return;
            onDone(await post<PaperState>("/api/learning/paper/account", { start_eur: start }));
          })
        }
      >
        {reset ? "Νέος λογαριασμός από την αρχή" : "Άνοιξε εικονικό λογαριασμό"}
      </Button>
    </div>
  );
}

function BuyForm({ assets, initial, onDone }: { assets: AssetRow[]; initial: string; onDone: (s: PaperState) => void }) {
  const [cg, setCg] = useState(initial || assets[0]?.coingecko_id || "");
  const asset = assets.find((a) => a.coingecko_id === cg);
  const [amount, setAmount] = useState("50");
  const [stop, setStop] = useState(asset?.technical?.invalidation_eur ? String(asset.technical.invalidation_eur) : "");
  const [target, setTarget] = useState(asset?.technical?.resistance_eur ? String(asset.technical.resistance_eur) : "");
  const [rule, setRule] = useState(false);
  const act = useAction();
  const pick = (id: string) => {
    setCg(id);
    const a = assets.find((x) => x.coingecko_id === id);
    setStop(a?.technical?.invalidation_eur ? String(a.technical.invalidation_eur) : "");
    setTarget(a?.technical?.resistance_eur ? String(a.technical.resistance_eur) : "");
  };
  if (assets.length === 0) return <p className="text-sm text-ink-400">Δεν υπάρχουν αναλυμένα νομίσματα: τρέξε πρώτα μια <Link href="/research" className="underline">έρευνα</Link>.</p>;
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Νόμισμα" hint={asset ? `Τελευταία σάρωση: ${price(asset.price_eur)}` : undefined}>
          <Select value={cg} onChange={(e) => pick(e.target.value)}>
            {assets.map((a) => (
              <option key={a.coingecko_id} value={a.coingecko_id}>
                {a.symbol} · {a.name}{a.stage === "candidate" ? " ★" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Ποσό (€)" hint="Η χρέωση της πλατφόρμας προστίθεται">
          <Input type="number" min={1} step="1" value={amount} onChange={(e) => setAmount(e.target.value)} />
        </Field>
        <Field label="Stop (€)" hint="Προτείνεται το επίπεδο ακύρωσης">
          <Input type="number" min={0} step="any" value={stop} onChange={(e) => setStop(e.target.value)} placeholder="χωρίς" />
        </Field>
        <Field label="Στόχος (€)" hint={rule ? "Ο κανόνας δεν έχει στόχο" : "Προτείνεται η αντίσταση"}>
          <Input type="number" min={0} step="any" disabled={rule} value={rule ? "" : target} onChange={(e) => setTarget(e.target.value)} placeholder="χωρίς" />
        </Field>
      </div>
      <label className="flex items-start gap-2 text-sm text-ink-300">
        <input type="checkbox" className="mt-1" checked={rule} onChange={(e) => setRule(e.target.checked)} />
        <span>
          Ακολούθησε τον κανόνα της εφαρμογής: το stop ανεβαίνει μόνο του (3×ATR κάτω από το υψηλότερο σημείο) και η θέση
          κλείνει όταν το Bitcoin κλείσει κάτω από τον EMA200.
        </span>
      </label>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      <Button
        disabled={act.busy || !cg}
        onClick={() =>
          act.run(async () =>
            onDone(
              await post<PaperState>("/api/learning/paper/buy", {
                coingecko_id: cg,
                amount_eur: amount,
                stop_eur: stop || null,
                target_eur: rule ? null : target || null,
                follow_rule: rule,
              }),
            ),
          )
        }
      >
        Εικονική αγορά στην τωρινή τιμή
      </Button>
    </div>
  );
}

function PositionRow({ p, onDone }: { p: PaperPosition; onDone: (s: PaperState) => void }) {
  const [edit, setEdit] = useState(false);
  const [stop, setStop] = useState(p.trail_stop_eur ?? p.stop_eur ?? "");
  const [rule, setRule] = useState(p.follow_rule);
  const [target, setTarget] = useState(p.target_eur ?? "");
  const act = useAction();
  return (
    <>
      <tr className="border-t border-ink-800">
        <td className="py-1.5 pr-3 font-medium">{p.symbol}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums">{p.quantity}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums">{money(p.avg_cost_eur)}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums">{price(p.price_eur)}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums">{money(p.value_eur)}</td>
        <td className={cx("py-1.5 pr-3 text-right tabular-nums", signTone(p.unrealized_eur))}>
          {money(p.unrealized_eur)} {p.unrealized_pct !== null && <span className="text-xs">(<Pct v={p.unrealized_pct} />)</span>}
        </td>
        <td className="py-1.5 pr-3 text-right text-xs text-ink-300">
          {p.stop_eur ? <>{p.follow_rule ? "κινούμενο stop" : "stop"} {price(Number(p.trail_stop_eur ?? p.stop_eur))}</> : "χωρίς stop"}
          {p.target_eur && <> · στόχος {price(Number(p.target_eur))}</>}
          {p.loss_at_stop_eur && (
            Number(p.loss_at_stop_eur) > 0
              ? <div className="text-loss">ζημιά στο stop {money(p.loss_at_stop_eur)}</div>
              : <div className="text-gain">κέρδος στο stop {money(-Number(p.loss_at_stop_eur))}</div>
          )}
        </td>
        <td className="py-1.5 text-right">
          <div className="flex justify-end gap-2">
            <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => setEdit(!edit)}>Όρια</Button>
            <Button
              variant="ghost"
              className="px-2 py-1 text-xs"
              disabled={act.busy}
              onClick={() => act.run(async () => onDone(await post<PaperState>("/api/learning/paper/sell", { symbol: p.symbol, percent: 50 })))}
            >
              Πούλα 50%
            </Button>
            <Button
              variant="danger"
              className="px-2 py-1 text-xs"
              disabled={act.busy}
              onClick={() => act.run(async () => onDone(await post<PaperState>("/api/learning/paper/sell", { symbol: p.symbol, percent: 100 })))}
            >
              Πούλα όλα
            </Button>
          </div>
        </td>
      </tr>
      {(edit || act.error) && (
        <tr>
          <td colSpan={8} className="pb-3">
            {act.error && <div className="mb-2"><Alert tone="critical">{act.error}</Alert></div>}
            {edit && (
              <div className="flex flex-wrap items-end gap-3">
                <Field label="Stop (€)"><Input type="number" step="any" value={stop} onChange={(e) => setStop(e.target.value)} className="w-40" placeholder="χωρίς" /></Field>
                <Field label="Στόχος (€)"><Input type="number" step="any" disabled={rule} value={rule ? "" : target} onChange={(e) => setTarget(e.target.value)} className="w-40" placeholder="χωρίς" /></Field>
                <label className="flex items-center gap-2 pb-2 text-sm text-ink-300">
                  <input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} />
                  Κανόνας της εφαρμογής
                </label>
                <Button
                  disabled={act.busy}
                  onClick={() =>
                    act.run(async () => {
                      onDone(await put<PaperState>(`/api/learning/paper/levels/${p.symbol}`, { stop_eur: stop || null, target_eur: rule ? null : target || null, follow_rule: rule }));
                      setEdit(false);
                    })
                  }
                >
                  Αποθήκευση
                </Button>
              </div>
            )}
          </td>
        </tr>
      )}
    </>
  );
}

function PaperPage() {
  const coin = useSearchParams().get("coin") ?? "";
  const { data, loading, error, setData } = useApi<PaperState>("/api/learning/paper");
  const latest = useApi<CycleDetail | null>("/api/research/cycles/latest");

  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (error || !data) return <Alert tone="critical">{error}</Alert>;
  const s = data.summary;
  const assets = [...(latest.data?.candidates_list ?? []), ...(latest.data?.analysed_list ?? [])].filter((a) => a.candle_pair);

  return (
    <>
      <PageHeader
        title="Paper Trading"
        subtitle="Εικονικές αγορές με αληθινές τιμές (Binance) και τις αληθινές χρεώσεις της πλατφόρμας σου. Οι πρώτοι 2 μήνες του πλάνου σου είναι μόνο εδώ."
      />
      {!s ? (
        <Card title="Ξεκίνα">
          <p className="mb-4 text-sm text-ink-300">
            Άνοιξε έναν εικονικό λογαριασμό και δοκίμασε τα σήματα χωρίς ρίσκο: κάθε αγορά πληρώνει την πραγματική χρέωση και το spread,
            τα stop κλείνουν τη θέση μόνα τους, και στο τέλος βλέπεις αν θα κέρδιζες ή θα έχανες. Τίποτα από αυτά δεν αγγίζει αληθινά χρήματα.
          </p>
          <OpenAccount onDone={setData} />
        </Card>
      ) : (
        <>
          <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Αξία λογαριασμού" value={money(s.equity_eur)} tone="gold" hint={`Ξεκίνησες με ${money(s.start_eur)} πριν από ${s.account.days} ημέρες`} />
            <Stat label="Απόδοση" value={<Pct v={s.return_pct} />} hint={<>BTC στο ίδιο διάστημα: <Pct v={s.btc_return_pct} /> · μετρητά 0%</>} />
            <Stat label="Μετρητά" value={money(s.cash_eur)} hint={`Χρεώσεις που πλήρωσες: ${money(s.fees_paid_eur)}`} />
            <Stat
              label="Κλεισμένες θέσεις"
              value={s.closed_trades}
              hint={s.closed_trades ? `Κερδοφόρες ${s.win_rate_pct}% · μέσο κέρδος ${money(s.avg_win_eur)} · μέση ζημιά ${money(s.avg_loss_eur)}` : "Καμία ακόμα"}
            />
          </div>
          {!s.prices_live && <div className="mb-4"><Alert tone="warning">Οι τιμές δεν ήταν διαθέσιμες: οι αξίες δεν υπολογίστηκαν.</Alert></div>}
          {s.equity_eur === null && s.positions.length > 0 && (
            <div className="mb-4"><Alert tone="warning">Η τιμή κάποιας θέσης δεν είναι διαθέσιμη τώρα, οπότε η συνολική αξία είναι άγνωστη.</Alert></div>
          )}

          <Card title="Νέα εικονική αγορά" subtitle={`Πλατφόρμα: ${s.account.venue_name ?? "—"} (οι χρεώσεις της, όπως στις Πλατφόρμες Αγοράς). ★ = υποψήφιος της τελευταίας έρευνας.`} className="mb-6">
            {latest.loading && !latest.data ? <Spinner /> : <BuyForm key={coin} assets={assets} initial={coin} onDone={setData} />}
          </Card>

          <Card title="Ανοιχτές εικονικές θέσεις" subtitle="Αξία αν πουλούσες τώρα, μετά το spread και τη χρέωση. Τα stop / στόχοι ελέγχονται αυτόματα κάθε 5 λεπτά." className="mb-6">
            {s.positions.length === 0 ? (
              <p className="text-sm text-ink-400">Καμία ανοιχτή θέση.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-xs text-ink-400">
                    <tr className="text-left">
                      <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                      <th className="py-1 pr-3 text-right font-medium">Ποσότητα</th>
                      <th className="py-1 pr-3 text-right font-medium">Μέσο κόστος</th>
                      <th className="py-1 pr-3 text-right font-medium">Τιμή τώρα</th>
                      <th className="py-1 pr-3 text-right font-medium">Αξία</th>
                      <th className="py-1 pr-3 text-right font-medium">Αποτέλεσμα</th>
                      <th className="py-1 pr-3 text-right font-medium">Όρια</th>
                      <th className="py-1 font-medium" />
                    </tr>
                  </thead>
                  <tbody>
                    {s.positions.map((p) => <PositionRow key={p.symbol} p={p} onDone={setData} />)}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <div className="mb-6 grid gap-6 lg:grid-cols-2">
            <Card title="Εξέλιξη αξίας" subtitle={`Μία μέτρηση την ημέρα. Drawdown τώρα ${s.drawdown_pct ?? "—"}%, μέγιστο ${s.max_drawdown_pct ?? "—"}%.`}>
              <LineChart
                labels={s.equity_curve.map((e) => shortDay(e.day))}
                series={[{ name: "Λογαριασμός", color: "#e9c25a", values: s.equity_curve.map((e) => (Number(e.equity) / Number(s.start_eur) - 1) * 100) }]}
                height={180}
              />
            </Card>
            <Card title="Κλεισμένες θέσεις">
              {s.realized.length === 0 ? (
                <p className="text-sm text-ink-400">Τίποτα ακόμα.</p>
              ) : (
                <ul className="max-h-64 space-y-1 overflow-y-auto text-sm">
                  {s.realized.map((r) => (
                    <li key={r.tx_id} className="flex justify-between border-t border-ink-800 py-1">
                      <span>
                        {r.symbol} <span className="text-xs text-ink-400">{athens(r.at)}{r.reason && r.reason !== "manual" ? ` · ${CLOSE_LABEL[r.reason] ?? r.reason}` : ""}</span>
                      </span>
                      <span className={cx("tabular-nums", signTone(r.pnl_eur))}>{money(r.pnl_eur)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <Card title="Όλες οι εικονικές κινήσεις" className="mb-6">
            {s.trades.length === 0 ? (
              <p className="text-sm text-ink-400">Καμία κίνηση ακόμα.</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-xs text-ink-400">
                    <tr className="text-left">
                      <th className="py-1 pr-3 font-medium">Ημερομηνία</th>
                      <th className="py-1 pr-3 font-medium">Κίνηση</th>
                      <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                      <th className="py-1 pr-3 text-right font-medium">Ποσότητα</th>
                      <th className="py-1 pr-3 text-right font-medium">Τιμή εκτέλεσης</th>
                      <th className="py-1 pr-3 text-right font-medium">Χρέωση</th>
                      <th className="py-1 text-right font-medium">Σύνολο</th>
                    </tr>
                  </thead>
                  <tbody>
                    {s.trades.map((t) => (
                      <tr key={t.id} className="border-t border-ink-800">
                        <td className="py-1 pr-3 text-ink-300">{athens(t.executed_at)}</td>
                        <td className="py-1 pr-3">{t.kind === "buy" ? "Αγορά" : "Πώληση"} <span className="text-xs text-ink-400">{t.reason_label}</span></td>
                        <td className="py-1 pr-3 font-medium">{t.symbol}</td>
                        <td className="py-1 pr-3 text-right tabular-nums">{t.quantity}</td>
                        <td className="py-1 pr-3 text-right tabular-nums">{money(t.price_eur)}</td>
                        <td className="py-1 pr-3 text-right tabular-nums">{money(t.fee_eur)}</td>
                        <td className="py-1 text-right tabular-nums">{money(t.total_eur)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Card title="Νέα αρχή">
            <p className="mb-3 text-sm text-ink-400">
              Κλείνει τον τωρινό εικονικό λογαριασμό (το ιστορικό του μένει) και ανοίγει νέο. Λογαριασμοί μέχρι τώρα: {data.accounts.length}.
            </p>
            <OpenAccount onDone={setData} reset />
          </Card>
        </>
      )}
    </>
  );
}
