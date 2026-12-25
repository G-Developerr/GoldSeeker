"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { BenchmarkCard } from "@/components/benchmark";
import { DataState, LoadFailed, Stale } from "@/components/data-state";
import { JournalNudge } from "@/components/journal";
import { LineChart, Pct, signTone } from "@/components/learning";
import { Flash, Skeleton } from "@/components/motion";
import { Alert, Button, Card, Field, Input, PageHeader, Select, Stat, Switch, cx } from "@/components/ui";
import { post, put } from "@/lib/api";
import { athens, count, money, percent, price, quantity, shortDay } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { readAmount, toAmountText, twoReadings } from "@/lib/numbers";
import type { AssetRow, CycleDetail, PaperPosition, PaperState } from "@/lib/types";

export default function Page() {
  return (
    <Suspense fallback={<Skeleton />}>
      <PaperPage />
    </Suspense>
  );
}

const CLOSE_LABEL: Record<string, string> = { stop: "stop", target: "στόχος", trail: "κινούμενο stop", regime: "το Bitcoin έπεσε κάτω από τον μέσο όρο 200 ημερών" };

/** Both boxes of a stop / target pair, or a message. A typed level that is not a number never counts as "none". */
function readLevels(stop: string, target: string, rule: boolean): { stop_eur: string | null; target_eur: string | null } | string {
  if (twoReadings(stop) || (!rule && twoReadings(target))) return "Το 1.234 διαβάζεται με δύο τρόπους: γράψε 1,234 ή 1234.";
  const s = readAmount(stop);
  const t = rule ? null : readAmount(target);
  if (s === undefined) return "Το stop δεν είναι σωστός αριθμός (π.χ. 0,5). Άφησέ το κενό μόνο αν δεν θέλεις stop.";
  if (t === undefined) return "Ο στόχος δεν είναι σωστός αριθμός (π.χ. 0,5). Άφησέ τον κενό αν δεν θέλεις στόχο.";
  return { stop_eur: s, target_eur: t };
}

function OpenAccount({ onDone, reset }: { onDone: (s: PaperState) => void; reset?: boolean }) {
  const [start, setStart] = useState("1000");
  const act = useAction();
  return (
    <div className="space-y-3">
      <Field label="Αρχικό εικονικό ποσό (€)" hint="Ψεύτικα χρήματα: κανένα αληθινό ευρώ δεν μετακινείται ποτέ.">
        <Input inputMode="decimal" value={start} onChange={(e) => setStart(e.target.value)} className="w-48" />
      </Field>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      <Button
        variant={reset ? "danger" : "primary"}
        disabled={act.busy}
        onClick={() => {
          const amount = readAmount(start);
          if (!amount) return act.setError("Γράψε ένα ποσό, π.χ. 1000");
          void act.run(async () => {
            if (reset && !window.confirm("Να κλείσει ο τωρινός εικονικός λογαριασμός και να ανοίξει νέος; Το ιστορικό κρατιέται.")) return;
            onDone(await post<PaperState>("/api/learning/paper/account", { start_eur: amount }));
          });
        }}
      >
        {reset ? "Νέος λογαριασμός από την αρχή" : "Άνοιξε εικονικό λογαριασμό"}
      </Button>
    </div>
  );
}

function BuyForm({ assets, initial, onDone }: { assets: AssetRow[]; initial: string; onDone: (s: PaperState) => void }) {
  // A coin from the link that the latest research does not have is never swapped silently for another one.
  const unknown = initial !== "" && !assets.some((a) => a.coingecko_id === initial);
  const [cg, setCg] = useState(unknown ? "" : initial || assets[0]?.coingecko_id || "");
  const asset = assets.find((a) => a.coingecko_id === cg);
  const [amount, setAmount] = useState("50");
  const [stop, setStop] = useState(toAmountText(asset?.technical?.invalidation_eur));
  const [target, setTarget] = useState(toAmountText(asset?.technical?.resistance_eur));
  const [rule, setRule] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const waits = useApi<{ state: "above" | "below" | "unknown" }>(rule ? "/api/learning/paper/rule" : null).data?.state === "below" && rule;
  const act = useAction();
  const pick = (id: string) => {
    setCg(id);
    const a = assets.find((x) => x.coingecko_id === id);
    setStop(toAmountText(a?.technical?.invalidation_eur));
    setTarget(toAmountText(a?.technical?.resistance_eur));
  };
  const buy = () => {
    setDone(null);
    const euros = readAmount(amount);
    if (!euros) return act.setError("Γράψε ένα ποσό, π.χ. 50 ή 50,5");
    const levels = readLevels(stop, target, rule);
    if (typeof levels === "string") return act.setError(levels);
    void act.run(async () => {
      onDone(await post<PaperState>("/api/learning/paper/buy", { coingecko_id: cg, amount_eur: euros, ...levels, follow_rule: rule }));
      setDone(`Έγινε εικονική αγορά ${asset?.symbol ?? ""} με ${money(euros)}. Είναι στις ανοιχτές θέσεις, πιο κάτω.`);
      setAmount("");
    });
  };
  if (assets.length === 0) return <p className="text-sm text-ink-400">Δεν υπάρχουν αναλυμένα νομίσματα: τρέξε πρώτα μια <Link href="/research" className="underline">έρευνα</Link>.</p>;
  return (
    <div className="space-y-3">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Νόμισμα" hint={asset ? `Τελευταία σάρωση: ${price(asset.price_eur)}` : unknown ? "Το νόμισμα που άνοιξες δεν είναι στην τελευταία έρευνα: διάλεξε άλλο" : undefined}>
          <Select value={cg} onChange={(e) => pick(e.target.value)}>
            {!cg && <option value="">Διάλεξε νόμισμα</option>}
            {assets.map((a) => (
              <option key={a.coingecko_id} value={a.coingecko_id}>
                {a.symbol} · {a.name}{a.stage === "candidate" ? " ★" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Ποσό (€)" hint="Η χρέωση της πλατφόρμας προστίθεται">
          <Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
        </Field>
        <Field label="Stop (€)" hint="Πουλά μόνο του αν πέσει ως εδώ. Σου προτείνω το κάτω όριο.">
          <Input inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} placeholder="χωρίς" />
        </Field>
        <Field label="Στόχος (€)" hint={rule ? "Ο κανόνας δεν έχει στόχο" : "Πουλά μόνο του αν ανέβει ως εδώ. Σου προτείνω το πάνω όριο."}>
          <Input inputMode="decimal" disabled={rule} value={rule ? "" : target} onChange={(e) => setTarget(e.target.value)} placeholder="χωρίς" />
        </Field>
      </div>
      <label className="flex items-start gap-2 text-sm text-ink-300">
        <input type="checkbox" className="mt-1" checked={rule} onChange={(e) => { act.setError(null); setRule(e.target.checked); }} />
        <span>
          Ακολούθησε τον κανόνα της εφαρμογής: το stop ανεβαίνει μόνο του όσο ανεβαίνει η τιμή, και η θέση
          κλείνει αν το Bitcoin πέσει κάτω από τον μέσο όρο των 200 ημερών.
        </span>
      </label>
      {waits && (
        <Alert tone="info">
          Αυτή τη στιγμή ο κανόνας περιμένει. Το Bitcoin είναι κάτω από τον μέσο όρο των 200 ημερών, δηλαδή η μεγάλη τάση είναι πτωτική.
          Για δοκιμή μπορείς να αγοράσεις εικονικά χωρίς τον κανόνα, με το stop και τον στόχο που βλέπεις.
          <Button variant="ghost" className="mt-2 block" onClick={() => { act.setError(null); setRule(false); }}>Δοκιμή χωρίς τον κανόνα</Button>
        </Alert>
      )}
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      {done && <Alert tone="success">{done}</Alert>}
      <Button
        disabled={act.busy || !cg || waits}
        onClick={buy}
      >
        Εικονική αγορά στην τωρινή τιμή
      </Button>
    </div>
  );
}

/** Mounted with a key made of the current levels, so it always starts from the live stop, never an older one. */
function LevelsForm({ p, onDone }: { p: PaperPosition; onDone: (s: PaperState) => void }) {
  const [stop, setStop] = useState(toAmountText(p.trail_stop_eur ?? p.stop_eur));
  const [rule, setRule] = useState(p.follow_rule);
  const [target, setTarget] = useState(toAmountText(p.target_eur));
  const act = useAction();
  const save = () => {
    const levels = readLevels(stop, target, rule);
    if (typeof levels === "string") return act.setError(levels);
    void act.run(async () => onDone(await put<PaperState>(`/api/learning/paper/levels/${p.symbol}`, { ...levels, follow_rule: rule })));
  };
  return (
    <div className="space-y-2">
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      <div className="flex flex-wrap items-end gap-3">
        <Field label="Stop (€)"><Input inputMode="decimal" value={stop} onChange={(e) => setStop(e.target.value)} className="w-40" placeholder="χωρίς" /></Field>
        <Field label="Στόχος (€)"><Input inputMode="decimal" disabled={rule} value={rule ? "" : target} onChange={(e) => setTarget(e.target.value)} className="w-40" placeholder="χωρίς" /></Field>
        <label className="flex items-center gap-2 pb-2 text-sm text-ink-300">
          <input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} />
          Κανόνας της εφαρμογής
        </label>
        <Button disabled={act.busy} onClick={save}>Αποθήκευση</Button>
      </div>
    </div>
  );
}

function PositionRow({ p, onDone }: { p: PaperPosition; onDone: (s: PaperState) => void }) {
  const [edit, setEdit] = useState(false);
  const act = useAction();
  return (
    <>
      <tr className="border-t border-ink-800">
        <td className="py-1.5 pr-3 font-medium">{p.symbol}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums">{quantity(p.quantity)}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums">{price(p.avg_cost_eur)}</td>
        <td className="py-1.5 pr-3 text-right tabular-nums"><Flash value={p.price_eur}>{price(p.price_eur)}</Flash></td>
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
              onClick={() => window.confirm(`Εικονική πώληση όλης της θέσης ${p.symbol};`) && act.run(async () => onDone(await post<PaperState>("/api/learning/paper/sell", { symbol: p.symbol, percent: 100 })))}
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
              <LevelsForm
                key={[p.trail_stop_eur, p.stop_eur, p.target_eur, p.follow_rule].join("|")}
                p={p}
                onDone={(s) => {
                  onDone(s);
                  setEdit(false);
                }}
              />
            )}
          </td>
        </tr>
      )}
    </>
  );
}

/** New signals become virtual positions by themselves. Never real money. */
function Autopilot({ auto, onDone }: { auto: PaperState["auto"]; onDone: (s: PaperState) => void }) {
  const act = useAction();
  const last = auto.last;
  return (
    <Card
      className="mb-6"
      title="Αυτόματος πιλότος"
      subtitle="Κάθε νέο σήμα γίνεται μόνο του εικονική θέση, με stop και τον κανόνα της εφαρμογής. Έτσι βλέπεις τι θα έκανε χωρίς να το πειράξει κανείς."
      actions={<Switch on={auto.on} label="Αυτόματος πιλότος" busy={act.busy} onChange={(on) => void act.run(async () => onDone(await post<PaperState>("/api/learning/paper/auto", { on })))} />}
    >
      <p className="text-sm text-ink-300">
        {auto.on ? `Δουλεύει${auto.since ? ` (από ${athens(auto.since)})` : ""}: μετά από κάθε σάρωση βάζει σε κάθε νέο σήμα τόσο, ώστε στο stop να χαθεί έως ${percent(auto.risk_pct)} του λογαριασμού, με έως ${auto.most_open} θέσεις μαζί.`
          : "Κλειστός. Όταν τον ανοίξεις, ξεκινά από το επόμενο σήμα: τα παλιά δεν τα αγοράζει, η τιμή τους έχει φύγει."}
      </p>
      {auto.on && last && (
        <p className="mt-2 text-xs text-ink-400">
          Τελευταίο σήμα, {athens(last.at)}: {last.bought.length ? `αγόρασε ${last.bought.join(", ")}` : "δεν αγόρασε κάτι"}{last.why ? `. ${last.why}` : ""}.
        </p>
      )}
      <p className="mt-2 text-xs text-ink-400">Μόνο εικονικά χρήματα. Αληθινή αγορά δεν μπορεί να γίνει από εδώ, ούτε κατά λάθος.</p>
      {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
    </Card>
  );
}

function PaperPage() {
  const coin = useSearchParams().get("coin") ?? "";
  const page = useApi<PaperState>("/api/learning/paper");
  const { data, loading, setData } = page;
  const latest = useApi<CycleDetail | null>("/api/research/cycles/latest");

  if (loading && !data) return <Skeleton />;
  if (!data) return <LoadFailed of={page} />;
  const s = data.summary;

  return (
    <>
      <Stale of={page} />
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
          <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Αξία λογαριασμού" value={money(s.equity_eur)} tone="gold" hint={`Ξεκίνησες με ${money(s.start_eur)} ${s.account.days ? `πριν από ${count(s.account.days, "ημέρα", "ημέρες")}` : "σήμερα"}`} />
            <Stat label="Απόδοση" value={<Pct v={s.return_pct} />} hint={<>BTC στο ίδιο διάστημα: <Pct v={s.btc_return_pct} /> · μετρητά 0%</>} />
            <Stat label="Μετρητά" value={money(s.cash_eur)} hint={`Χρεώσεις που πλήρωσες: ${money(s.fees_paid_eur)}`} />
            <Stat
              label="Κλεισμένες θέσεις"
              value={s.closed_trades}
              hint={s.closed_trades ? `Κερδοφόρες ${percent(s.win_rate_pct)} · μέσο κέρδος ${money(s.avg_win_eur)} · μέση ζημιά ${money(s.avg_loss_eur)}` : "Καμία ακόμα"}
            />
          </div>
          <JournalNudge source="paper" refresh={s.trades.length} />
          {!s.prices_live && <div className="mb-4"><Alert tone="warning">Οι τιμές δεν ήταν διαθέσιμες: οι αξίες δεν υπολογίστηκαν.</Alert></div>}
          {s.equity_eur === null && s.positions.length > 0 && (
            <div className="mb-4"><Alert tone="warning">Η τιμή κάποιας θέσης δεν είναι διαθέσιμη τώρα, οπότε η συνολική αξία είναι άγνωστη.</Alert></div>
          )}

          <Autopilot auto={data.auto} onDone={setData} />

          <Card title="Νέα εικονική αγορά" subtitle={`Πλατφόρμα: ${s.account.venue_name ?? "—"} (οι χρεώσεις της, όπως στις Πλατφόρμες Αγοράς). ★ = υποψήφιος της τελευταίας έρευνας.`} className="mb-6">
            {s.account.active_venue_name && s.account.active_venue_name !== s.account.venue_name && (
              <p className="mb-3 text-xs text-ink-400">
                Ο λογαριασμός έχει ήδη κινήσεις με τις χρεώσεις {s.account.venue_name} και τις κρατά. Για {s.account.active_venue_name}, ξεκίνα νέο λογαριασμό στο κάτω μέρος της σελίδας.
              </p>
            )}
            <DataState of={latest} empty={<BuyForm assets={[]} initial="" onDone={setData} />}>
              {(c) => <BuyForm key={coin} assets={[...c.candidates_list, ...c.analysed_list].filter((a) => a.candle_pair)} initial={coin} onDone={setData} />}
            </DataState>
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
            <Card title="Εξέλιξη αξίας" subtitle={`Μία μέτρηση την ημέρα. Πτώση από το καλύτερο σημείο: τώρα ${percent(s.drawdown_pct)}, μέγιστο ${percent(s.max_drawdown_pct)}.`}>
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

          <BenchmarkCard key={`${s.account.id}:${s.trades.length}`} kind="paper" />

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
                        <td className="py-1 pr-3 text-right tabular-nums">{quantity(t.quantity)}</td>
                        <td className="py-1 pr-3 text-right tabular-nums">{price(t.price_eur)}</td>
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
      <Glossary terms={["stop", "atr", "ema200", "spread", "drawdown"]} />
    </>
  );
}
