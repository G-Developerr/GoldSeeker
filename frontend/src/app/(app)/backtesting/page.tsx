"use client";

import { Glossary } from "@/components/glossary";
import { useEffect, useRef, useState } from "react";
import { CalibrationView, LineChart, Pct } from "@/components/learning";
import { LoadFailed, Stale } from "@/components/data-state";
import { LivePulse } from "@/components/live-pulse";
import { Skeleton } from "@/components/motion";
import { OnComputer } from "@/components/on-computer";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Spinner, Stat, cx } from "@/components/ui";
import { post } from "@/lib/api";
import { scrollStyle } from "@/lib/device";
import { athens, change, count, number, percent, shortDay } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { ASSET_STATUS } from "@/lib/labels";
import { readAmount, toAmountText } from "@/lib/numbers";
import type { BacktestList, BacktestRun, StrategyParams } from "@/lib/types";

const STAGE_EL = (s: string | null) => {
  if (!s) return "";
  if (s.startsWith("candles:")) return `Κατεβάζω κεριά ${s.slice(8)} και τρέχω τη μηχανή μέρα-μέρα…`;
  return { queued: "Στην ουρά…", pairs: "Βρίσκω ζεύγη Binance…", walk_forward: "Walk-forward και στατιστικά…", done: "Έτοιμο" }[s] ?? s;
};

const paramsText = (p: StrategyParams) =>
  p.trail_atr
    ? `σκορ ≥ ${p.min_score} · κινούμενο stop ${p.trail_atr}×ATR${p.btc_regime ? " · μόνο με Bitcoin πάνω από τον μέσο όρο 200 ημερών" : ""}`
    : `σκορ ≥ ${p.min_score} · έως ${p.max_hold} ημ. · ${p.use_target ? "με στόχο" : "χωρίς στόχο"}`;

const EXIT_LABEL: Record<string, string> = {
  stop: "stop",
  trail: "κινούμενο stop",
  target: "στόχος",
  regime: "Bitcoin κάτω από τον μέσο όρο 200 ημερών",
  time: "λήξη χρόνου",
  end: "τέλος παραθύρου",
};

// Fixed results of the study behind the rule (docs/SIGNAL_STUDY.md), not live figures.
const STUDY = [
  { name: "Νέος κανόνας", dev: "+252,9%", devDd: "28,3%", hold: "−0,8%", holdDd: "33,1%" },
  { name: "Παλιός κανόνας", dev: "+116,0%", devDd: "26,4%", hold: "−32,0%", holdDd: "39,5%" },
  { name: "BTC αγορά & κράτηση", dev: "+464,9%", devDd: "76,6%", hold: "+9,8%", holdDd: "65,4%" },
  { name: "Ίσα μερίδια αγορά & κράτηση", dev: "+271,7%", devDd: "84,3%", hold: "−61,1%", holdDd: "82,4%" },
];

function StudyCard() {
  return (
    <Card
      title="Γιατί άλλαξε ο κανόνας της εφαρμογής"
      subtitle="Μελέτη σε 45 νομίσματα (και όσα κατέρρευσαν), με χρέωση 0,09% και slippage 0,10% ανά κίνηση. Η επιλογή έγινε στα έτη 2018–2023 και ελέγχθηκε μία φορά στα 2024–2026."
      className="mb-6"
    >
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-ink-400">
            <tr className="text-left">
              <th className="py-1 pr-3 font-medium" />
              <th className="py-1 pr-3 text-right font-medium">2018–2023</th>
              <th className="py-1 pr-3 text-right font-medium">Μέγ. πτώση</th>
              <th className="py-1 pr-3 text-right font-medium">2024–2026</th>
              <th className="py-1 text-right font-medium">Μέγ. πτώση</th>
            </tr>
          </thead>
          <tbody>
            {STUDY.map((s) => (
              <tr key={s.name} className="border-t border-ink-800 tabular-nums">
                <td className="py-1 pr-3">{s.name}</td>
                <td className="py-1 pr-3 text-right">{s.dev}</td>
                <td className="py-1 pr-3 text-right text-ink-400">{s.devDd}</td>
                <td className="py-1 pr-3 text-right">{s.hold}</td>
                <td className="py-1 text-right text-ink-400">{s.holdDd}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-sm text-ink-300">
        Ο νέος κανόνας πήγε καλύτερα από τον παλιό και στις δύο περιόδους, αλλά στα 2024–2026 δεν έβγαλε κέρδος. Από το BTC
        έμεινε πίσω και τις δύο φορές, με πολύ μικρότερη πτώση. Περίπου 3 στις 10 κινήσεις κερδίζουν: λίγες μεγάλες πληρώνουν τις πολλές μικρές ζημιές. Η διαφορά από τον παλιό είναι πιθανή, όχι
        αποδεδειγμένη. Δεν είναι υπόσχεση κέρδους.
      </p>
    </Card>
  );
}

function NewRun({ meta, onStarted }: { meta: BacktestList; onStarted: (r: BacktestRun) => void }) {
  const [symbols, setSymbols] = useState<string[]>(meta.suggestions.slice(0, 6));
  const [extra, setExtra] = useState("");
  const [historyDays, setHistoryDays] = useState("1000");
  const [trainDays, setTrainDays] = useState("365");
  const [testDays, setTestDays] = useState("90");
  const [fee, setFee] = useState(toAmountText(meta.default_fee_pct));
  const [slip, setSlip] = useState("0,1");
  const act = useAction();
  const toggle = (s: string) => setSymbols((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : cur.length >= meta.max_symbols ? cur : [...cur, s]));
  const add = () => {
    const s = extra.trim();
    if (!s) return;
    if (symbols.includes(s)) return act.setError(`Το ${s} υπάρχει ήδη`);
    if (symbols.length >= meta.max_symbols) return act.setError(`Έως ${meta.max_symbols} νομίσματα: βγάλε πρώτα κάποιο`);
    act.setError(null);
    setSymbols([...symbols, s]);
    setExtra("");
  };
  const start = () => {
    const feePct = readAmount(fee, true);
    const slipPct = readAmount(slip, true);
    if (!feePct) return act.setError("Συμπλήρωσε τη χρέωση ανά κίνηση (%), π.χ. 0,09");
    if (!slipPct) return act.setError("Συμπλήρωσε το slippage (%), π.χ. 0,1 (ή 0)");
    void act.run(async () =>
      onStarted(
        await post<BacktestRun>("/api/learning/backtests", {
          symbols,
          history_days: Number(historyDays),
          train_days: Number(trainDays),
          test_days: Number(testDays),
          fee_pct: Number(feePct),
          slippage_pct: Number(slipPct),
        }),
      ),
    );
  };
  return (
    <div className="space-y-4">
      <div>
        <div className="mb-1 text-xs font-medium text-ink-300">Νομίσματα ({symbols.length}/{meta.max_symbols})</div>
        <div className="flex flex-wrap gap-1.5">
          {Array.from(new Set([...meta.suggestions, ...symbols])).map((s) => (
            <button
              key={s}
              type="button"
              aria-pressed={symbols.includes(s)}
              onClick={() => toggle(s)}
              className={cx("rounded-full border px-2.5 py-0.5 text-xs", symbols.includes(s) ? "border-gold-500 bg-gold-500/10 text-gold-300" : "border-ink-600 text-ink-300 hover:border-ink-400")}
            >
              {s}
            </button>
          ))}
        </div>
        <div className="mt-2 flex gap-2">
          <Input value={extra} onChange={(e) => setExtra(e.target.value.toUpperCase())} placeholder="Άλλο σύμβολο, π.χ. ADA" aria-label="Άλλο σύμβολο" className="min-w-0 max-w-48 flex-1" />
          <Button variant="ghost" disabled={!extra.trim()} onClick={add}>Πρόσθεσε</Button>
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <Field label="Ιστορικό (ημέρες)" hint="365–1000"><Input type="number" value={historyDays} onChange={(e) => setHistoryDays(e.target.value)} /></Field>
        <Field label="Εκπαίδευση (ημέρες)" hint="Εδώ διαλέγονται οι ρυθμίσεις"><Input type="number" value={trainDays} onChange={(e) => setTrainDays(e.target.value)} /></Field>
        <Field label="Δοκιμή (ημέρες)" hint="Εδώ μετράει το αποτέλεσμα"><Input type="number" value={testDays} onChange={(e) => setTestDays(e.target.value)} /></Field>
        <Field label="Χρέωση ανά κίνηση (%)" hint={meta.default_fee_pct === null ? "Άγνωστη για την πλατφόρμα σου: συμπλήρωσέ τη" : "Της πλατφόρμας σου (taker)"}>
          <Input inputMode="decimal" value={fee} onChange={(e) => setFee(e.target.value)} placeholder="π.χ. 0,09" />
        </Field>
        <Field label="Slippage (%)" hint="Χειρότερη τιμή από το άνοιγμα"><Input inputMode="decimal" value={slip} onChange={(e) => setSlip(e.target.value)} /></Field>
      </div>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      <Button
        disabled={act.busy || symbols.length === 0}
        onClick={start}
      >
        Ξεκίνα backtest
      </Button>
      <p className="text-xs text-ink-400">
        Δωρεάν: χρησιμοποιεί τα δημόσια ιστορικά κεριά της Binance. Παίρνει περίπου 1–2 δευτερόλεπτα ανά νόμισμα.
      </p>
    </div>
  );
}

function Result({ run }: { run: BacktestRun }) {
  const r = run.result;
  if (!r) return null;
  const wf = r.walk_forward;
  const lr = r.live_rule;
  const b = r.benchmarks;
  const series = [
    { name: "Walk-forward", color: "#e9c25a", values: r.chart.walk_forward },
    { name: "Κανόνας της εφαρμογής", color: "#5b9cf0", values: r.chart.live_rule },
    ...(r.chart.previous_rule ? [{ name: "Παλιός κανόνας (πριν το 0.9)", color: "#e0705f", values: r.chart.previous_rule, dashed: true }] : []),
    ...(r.chart.btc ? [{ name: "BTC (αγορά & κράτηση)", color: "#b07cf0", values: r.chart.btc, dashed: true }] : []),
    { name: "Ίσα μερίδια (αγορά & κράτηση)", color: "#7b8499", values: r.chart.equal_weight, dashed: true },
  ];
  return (
    <div className="space-y-6">
      {r.missing_symbols.length > 0 && <Alert tone="warning">Χωρίς αρκετό ιστορικό στη Binance (εκτός δοκιμής): {r.missing_symbols.join(", ")}</Alert>}
      {r.fx_note && <Alert tone="warning">{r.fx_note}</Alert>}
      <div className="grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Walk-forward (εκτός δείγματος)" value={<Pct v={wf.return_pct} />} tone="gold" hint={`${count(wf.trades, "κίνηση", "κινήσεις")} · μέγ. πτώση ${percent(wf.max_drawdown_pct)}`} />
        <Stat label="Κανόνας της εφαρμογής" value={<Pct v={lr.return_pct} />} hint={`${paramsText(lr.params)} · ${count(lr.trades, "κίνηση", "κινήσεις")} · πτώση ${percent(lr.max_drawdown_pct)}${r.previous_rule ? ` · ο παλιός: ${change(r.previous_rule.return_pct)}` : ""}`} />
        <Stat label="BTC αγορά & κράτηση" value={<Pct v={b.btc?.return_pct} />} hint={b.btc ? `μέγ. πτώση ${percent(b.btc.max_drawdown_pct)}` : "Το BTC δεν ήταν στη δοκιμή"} />
        <Stat label="Ίσα μερίδια / μετρητά" value={<><Pct v={b.equal_weight.return_pct} /> / 0%</>} hint={`μέγ. πτώση ${percent(b.equal_weight.max_drawdown_pct)}`} />
      </div>
      <Card title="Απόδοση στις περιόδους δοκιμής" subtitle={`${shortDay(r.period.from)} έως ${shortDay(r.period.to)} (${r.period.days} ημέρες). Σε ευρώ, μετά από χρεώσεις ${number(run.params.fee_pct, 4)}% και slippage ${number(run.params.slippage_pct, 4)}% ανά κίνηση.`}>
        <LineChart labels={r.chart.days.map(shortDay)} series={series} height={280} />
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Υπερπροσαρμογή (overfitting)" subtitle="Οι ρυθμίσεις διαλέγονται στην εκπαίδευση· αν εκεί πάνε πολύ καλύτερα από τη δοκιμή, η «καλή» εικόνα ήταν τύχη.">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <div className="text-xs text-ink-400">Μέσο αποτέλεσμα στην εκπαίδευση</div>
              <div className="text-lg font-semibold"><Pct v={r.overfitting.avg_train_return_pct} /></div>
            </div>
            <div>
              <div className="text-xs text-ink-400">Μέσο αποτέλεσμα στη δοκιμή</div>
              <div className="text-lg font-semibold"><Pct v={r.overfitting.avg_test_return_pct} /></div>
            </div>
          </div>
        </Card>
        <Card title="Στατιστικά κινήσεων (walk-forward)">
          <ul className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm">
            <li className="flex justify-between"><span>Κερδοφόρες</span><span>{percent(wf.win_rate_pct)}</span></li>
            <li className="flex justify-between"><span>Μέση κίνηση</span><Pct v={wf.avg_trade_pct} /></li>
            <li className="flex justify-between"><span>Διάμεση κίνηση</span><Pct v={wf.median_trade_pct} /></li>
            <li className="flex justify-between"><span>Profit factor</span><span>{number(wf.profit_factor)}</span></li>
            <li className="flex justify-between"><span>Μέση διάρκεια</span><span>{number(wf.avg_hold_days, 1)} ημ.</span></li>
            <li className="flex justify-between"><span>Καλύτερη / χειρότερη</span><span><Pct v={wf.best_pct} /> / <Pct v={wf.worst_pct} /></span></li>
            {Object.entries(wf.by_exit).map(([k, v]) => (
              <li key={k} className="flex justify-between text-ink-400"><span>Έξοδος: {EXIT_LABEL[k] ?? k}</span><span>{v}</span></li>
            ))}
          </ul>
        </Card>
      </div>
      <Card title="Παράθυρα walk-forward" subtitle="Κάθε γραμμή: ρυθμίσεις που διάλεξε η εκπαίδευση και πώς πήγαν μετά, σε δεδομένα που δεν είχε δει.">
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-ink-400">
              <tr className="text-left">
                <th className="py-1 pr-3 font-medium">Εκπαίδευση</th>
                <th className="py-1 pr-3 font-medium">Δοκιμή</th>
                <th className="py-1 pr-3 font-medium">Ρυθμίσεις</th>
                <th className="py-1 pr-3 text-right font-medium">Εκπαίδευση</th>
                <th className="py-1 text-right font-medium">Δοκιμή</th>
              </tr>
            </thead>
            <tbody>
              {r.folds.map((f) => (
                <tr key={f.test_from} className="border-t border-ink-800">
                  <td className="py-1 pr-3 text-ink-300">{shortDay(f.train_from)} → {shortDay(f.train_to)}</td>
                  <td className="py-1 pr-3 text-ink-300">{shortDay(f.test_from)} → {shortDay(f.test_to)}</td>
                  <td className="py-1 pr-3">{paramsText(f.params)}{f.chosen_by !== "train" && <span className="ml-1 text-xs text-warn">(λίγες κινήσεις: προεπιλογή)</span>}</td>
                  <td className="py-1 pr-3 text-right"><Pct v={f.train_return_pct} /> <span className="text-xs text-ink-500">({f.train_trades})</span></td>
                  <td className="py-1 text-right"><Pct v={f.test_return_pct} /> <span className="text-xs text-ink-500">({f.test_trades})</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Βαθμονόμηση τεχνικού σκορ" subtitle={`Κάθε ${r.calibration.step_days} ημέρες, κάθε νόμισμα: ήταν πιο ψηλά ${r.calibration.forward_days} ημέρες μετά;`}>
          <CalibrationView c={r.calibration} event={`το νόμισμα θα είναι πιο ψηλά σε ${r.calibration.forward_days} ημέρες`} />
        </Card>
        <Card title={`Τι έγινε ${r.calibration.forward_days} ημέρες μετά, ανά ετικέτα`} subtitle="Αν οι ετικέτες έχουν νόημα, η «Αναμονή επιβεβαίωσης» πρέπει να πηγαίνει καλύτερα από την «Αποφυγή».">
          <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="text-xs text-ink-400">
              <tr className="text-left">
                <th className="py-1 font-medium">Ετικέτα</th>
                <th className="py-1 text-right font-medium">Μετρήσεις</th>
                <th className="py-1 text-right font-medium">Πιο ψηλά</th>
                <th className="py-1 text-right font-medium">Μέση</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(r.calibration.by_status).map(([k, v]) => (
                <tr key={k} className="border-t border-ink-800">
                  <td className="py-1"><Badge tone={ASSET_STATUS[k]?.tone ?? "default"}>{ASSET_STATUS[k]?.label ?? k}</Badge></td>
                  <td className="py-1 text-right tabular-nums">{v.n}</td>
                  <td className="py-1 text-right tabular-nums">{percent(v.up_pct)}</td>
                  <td className="py-1 text-right"><Pct v={v.avg_fwd_pct} /></td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </Card>
      </div>
      <Card title={`Κινήσεις (${r.trades_total})`} subtitle={r.trades_total > r.trades.length ? `Οι πιο πρόσφατες ${r.trades.length}.` : undefined}>
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-ink-900 text-xs text-ink-400">
              <tr className="text-left">
                <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                <th className="py-1 pr-3 font-medium">Είσοδος</th>
                <th className="py-1 pr-3 font-medium">Έξοδος</th>
                <th className="py-1 pr-3 text-right font-medium">Σκορ</th>
                <th className="py-1 pr-3 text-right font-medium">Αποτέλεσμα</th>
                <th className="py-1 pr-3 text-right font-medium">MAE / MFE</th>
                <th className="py-1 font-medium">Λόγος</th>
              </tr>
            </thead>
            <tbody>
              {r.trades.map((t, i) => (
                <tr key={i} className="border-t border-ink-800">
                  <td className="py-1 pr-3 font-medium">{t.symbol}</td>
                  <td className="py-1 pr-3 text-ink-300">{shortDay(t.entry_day)}</td>
                  <td className="py-1 pr-3 text-ink-300">{shortDay(t.exit_day)} <span className="text-xs text-ink-500">({t.hold_days} ημ.)</span></td>
                  <td className="py-1 pr-3 text-right tabular-nums">{t.score}</td>
                  <td className="py-1 pr-3 text-right"><Pct v={t.return_pct} /></td>
                  <td className="py-1 pr-3 text-right text-xs tabular-nums">{change(t.mae_pct)} / {change(t.mfe_pct)}</td>
                  <td className="py-1 text-ink-300">{t.reason_label}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Card title="Τι δεν δείχνει αυτή η δοκιμή">
        <ul className="list-disc space-y-1 pl-5 text-sm text-ink-300">
          {r.limits.map((l) => <li key={l}>{l}</li>)}
        </ul>
      </Card>
    </div>
  );
}

function RunView({ id, onFinished }: { id: number; onFinished: () => void }) {
  const page = useApi<BacktestRun>(`/api/learning/backtests/${id}`);
  const { data, reload } = page;
  const running = data?.status === "running";
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void reload(), 1500);
    return () => clearInterval(t);
  }, [running, reload]);
  const wasRunning = useRef(false);
  useEffect(() => {
    if (!data) return;
    if (data.status === "running") wasRunning.current = true;
    else if (wasRunning.current) {
      wasRunning.current = false;
      onFinished(); // refresh the list once, when this run finishes
    }
  }, [data, onFinished]);
  if (!data) return page.error ? <LoadFailed of={page} /> : <Spinner />;
  if (data.status === "running")
    return (
      <Card title="Τρέχει…">
        <Stale of={page} />
        <LivePulse stage={STAGE_EL(data.stage)} pct={data.progress} label="Πρόοδος δοκιμής" />
      </Card>
    );
  if (data.status === "failed") return <Alert tone="critical">{data.error ?? "Η δοκιμή απέτυχε"}</Alert>;
  return <Result run={data} />;
}

export default function BacktestingPage() {
  const page = useApi<BacktestList>("/api/learning/backtests");
  const { data, loading, reload } = page;
  const [selected, setSelected] = useState<number | null>(null);

  if (loading && !data) return <Skeleton />;
  if (!data) return <LoadFailed of={page} />;
  const current = selected ?? data.runs[0]?.id ?? null;
  const show = (id: number) => {
    setSelected(id);
    // On a phone the run is far below the button that chose it.
    window.setTimeout(() => document.getElementById("run")?.scrollIntoView({ block: "start", behavior: scrollStyle() }), 60);
  };

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Backtesting Lab"
        subtitle="Η πραγματική τεχνική μηχανή της εφαρμογής τρέχει μέρα-μέρα στο παρελθόν, μόνο με ό,τι ήξερε εκείνη τη μέρα, με χρεώσεις και slippage. Walk-forward: οι ρυθμίσεις διαλέγονται σε ένα κομμάτι και κρίνονται στο επόμενο."
      />
      <StudyCard />
      <Card title="Νέα δοκιμή" className="mb-6">
        <OnComputer what="Ξεκινά στον υπολογιστή: θέλει αρκετά λεπτά δουλειά. Τα αποτελέσματα τα βλέπεις και εδώ.">
          <NewRun meta={data} onStarted={(r) => { show(r.id); void reload(); }} />
        </OnComputer>
      </Card>
      {data.runs.length > 0 && (
        <Card title="Δοκιμές" className="mb-6">
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-ink-400">
                <tr className="text-left">
                  <th className="py-1 pr-3 font-medium">Πότε</th>
                  <th className="py-1 pr-3 font-medium">Νομίσματα</th>
                  <th className="py-1 pr-3 text-right font-medium">Walk-forward</th>
                  <th className="py-1 pr-3 text-right font-medium">Κανόνας εφαρμογής</th>
                  <th className="py-1 pr-3 text-right font-medium">BTC</th>
                  <th className="py-1 font-medium" />
                </tr>
              </thead>
              <tbody>
                {data.runs.map((r) => (
                  <tr key={r.id} className={cx("border-t border-ink-800", r.id === current && "bg-gold-500/5")}>
                    <td className="py-1 pr-3 text-ink-300">{athens(r.created_at)}</td>
                    <td className="py-1 pr-3">{r.params.symbols.join(", ")}</td>
                    <td className="py-1 pr-3 text-right">{r.status === "done" ? <Pct v={r.headline?.walk_forward_pct} /> : r.status === "running" ? `${r.progress}%` : <span className="text-loss">απέτυχε</span>}</td>
                    <td className="py-1 pr-3 text-right">{r.status === "done" ? <Pct v={r.headline?.live_rule_pct} /> : "—"}</td>
                    <td className="py-1 pr-3 text-right">{r.status === "done" ? <Pct v={r.headline?.btc_pct} /> : "—"}</td>
                    <td className="py-1 text-right">
                      <Button variant="ghost" className="px-2 py-1 text-xs" onClick={() => show(r.id)}>Δες</Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      <div id="run" className="scroll-mt-20">{current !== null && <RunView key={current} id={current} onFinished={() => void reload()} />}</div>
      <Glossary terms={["walk", "slippage", "maker", "drawdown"]} />
    </>
  );
}
