"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useEffect, useState } from "react";
import { DataState, Trouble } from "@/components/data-state";
import { changeTone, StatusBadge } from "@/components/market";
import { ScanPulse } from "@/components/scan-live";
import {
  Alert,
  Badge,
  Button,
  Card,
  PageHeader,
  Spinner,
  Stat,
  cx,
} from "@/components/ui";
import { post } from "@/lib/api";
import { athens, change, number1, percent, price } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import {
  COMPONENT_LABEL,
  CYCLE_STATUS,
  REGIME_LABEL,
  warningLabel,
} from "@/lib/labels";
import type {
  AssetRow,
  CycleDetail,
  LedgerRow,
  ResearchCycle,
  ResearchSchedule,
} from "@/lib/types";

export default function ResearchPage() {
  const latest = useApi<CycleDetail | null>("/api/research/cycles/latest");
  const schedule = useApi<ResearchSchedule>("/api/research/schedule");
  const cycles = useApi<ResearchCycle[]>("/api/research/cycles?limit=10");
  const ledger = useApi<LedgerRow[]>("/api/research/ledger?limit=30");
  const act = useAction();
  const [showFiltered, setShowFiltered] = useState(false);

  const running = schedule.data?.running_cycle_id ?? null;
  const reloadSchedule = schedule.reload;
  const reloadLatest = latest.reload;
  const reloadCycles = cycles.reload;
  const reloadLedger = ledger.reload;

  // While a cycle runs, poll until it finishes, then refresh everything.
  useEffect(() => {
    if (!running) return;
    const t = setInterval(async () => {
      await reloadSchedule();
    }, 2500);
    return () => clearInterval(t);
  }, [running, reloadSchedule]);

  const [lastRunning, setLastRunning] = useState<number | null>(null);
  if (running !== lastRunning) {
    setLastRunning(running);
    if (lastRunning && !running) {
      void reloadLatest();
      void reloadCycles();
      void reloadLedger();
    }
  }

  async function runNow() {
    const r = await act.run(() =>
      post<{ cycle_id: number }>("/api/research/run"),
    );
    if (r) {
      await reloadSchedule();
      await reloadCycles();
    }
  }

  if (latest.loading && !latest.data && !latest.error) {
    return (
      <div className="flex justify-center py-20">
        <Spinner />
      </div>
    );
  }

  const c = latest.data;
  const lastAttempt = cycles.data?.[0];

  return (
    <>
      <PageHeader
        title="Κέντρο Έρευνας AI"
        subtitle="Σάρωση όλης της αγοράς σε στάδια: φίλτρα ασφάλειας, τεχνική ανάλυση, έλεγχος ρευστότητας. Δεν είναι πρόταση αγοράς."
        actions={
          <Button onClick={runNow} disabled={act.busy || !!running}>
            {running ? (
              <>
                <Spinner /> Σάρωση σε εξέλιξη…
              </>
            ) : (
              "Νέα σάρωση τώρα"
            )}
          </Button>
        }
      />
      {act.error && (
        <div className="mb-4">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}

      <div className="mb-6 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-400">
        <span>
          Αυτόματος κύκλος:{" "}
          {schedule.data?.enabled ? (
            <>
              κάθε {schedule.data.interval_hours} ώρες · επόμενος{" "}
              {athens(schedule.data.next_run_at)}
            </>
          ) : schedule.data ? (
            "ανενεργός"
          ) : (
            "—"
          )}
        </span>
        <span>
          Σχόλιο AI:{" "}
          {schedule.data?.ai_narrative
            ? "τοπικό μοντέλο (δωρεάν)"
            : schedule.data
              ? "ανενεργό (μόνο υπολογισμένα στοιχεία)"
              : "—"}
        </span>
      </div>

      {lastAttempt?.status === "failed" && (
        <div className="mb-4">
          <Alert tone="critical">
            Η τελευταία σάρωση ({athens(lastAttempt.started_at)}) απέτυχε:{" "}
            {lastAttempt.error}. Δεν εμφανίζουμε μαντεψιές· τα στοιχεία παρακάτω
            είναι από την τελευταία επιτυχημένη σάρωση.
          </Alert>
        </div>
      )}

      {running && (
        <Card title="Η σάρωση τρέχει τώρα" className="mb-6">
          <ScanPulse progress={schedule.data?.progress ?? null} />
        </Card>
      )}

      <Trouble of={latest} />
      {!c && latest.error ? null : !c ? (
        <Card title="Δεν υπάρχει ακόμη σάρωση">
          <p className="text-sm text-ink-300">
            Πάτησε «Νέα σάρωση τώρα» ή περίμενε τον αυτόματο κύκλο. Η σάρωση
            χρησιμοποιεί μόνο δωρεάν δημόσιες πηγές (CoinGecko, Binance) και
            διαρκεί μερικά λεπτά λόγω των ορίων τους.
          </p>
        </Card>
      ) : (
        <CycleView
          c={c}
          showFiltered={showFiltered}
          setShowFiltered={setShowFiltered}
        />
      )}

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card title="Ιστορικό σαρώσεων">
          <DataState
            of={cycles}
            isEmpty={(rows) => rows.length === 0}
            empty={<p className="text-sm text-ink-400">Καμία σάρωση ακόμη.</p>}
          >
            {(rows) => (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[420px] text-sm">
                  <thead className="text-left text-xs text-ink-400">
                    <tr>
                      <th className="py-1.5">Έναρξη</th>
                      <th>Τρόπος</th>
                      <th>Κατάσταση</th>
                      <th className="text-right">Υποψήφια</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.id} className="border-t border-ink-800">
                        <td className="py-1.5 tabular-nums">
                          {athens(r.started_at)}
                        </td>
                        <td className="text-ink-300">
                          {r.trigger === "scheduled" ? "αυτόματα" : "χειροκίνητα"}
                        </td>
                        <td>
                          <Badge tone={CYCLE_STATUS[r.status]?.tone}>
                            {CYCLE_STATUS[r.status]?.label ?? r.status}
                          </Badge>
                        </td>
                        <td className="text-right tabular-nums">
                          {r.status === "running" ? "…" : r.status === "failed" ? "—" : r.candidates}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </DataState>
        </Card>

        <Card
          title="Αμετάβλητο ιστορικό σημάτων"
          subtitle="Κάθε υποψήφιο καταγράφεται με την τιμή της στιγμής. Δεν αλλάζει ποτέ: έτσι μετράμε αν το σύστημα είχε δίκιο, στην Ακρίβεια Σημάτων."
        >
          <DataState
            of={ledger}
            isEmpty={(rows) => rows.length === 0}
            empty={<p className="text-sm text-ink-400">Κανένα σήμα ακόμη.</p>}
          >
            {(rows) => (
              <div className="max-h-80 overflow-auto">
                <table className="w-full min-w-[460px] text-sm">
                  <thead className="sticky top-0 bg-ink-900 text-left text-xs text-ink-400">
                    <tr>
                      <th className="py-1.5">Ημ/νία</th>
                      <th>Νόμισμα</th>
                      <th className="text-right">Τιμή τότε</th>
                      <th className="text-right">Σκορ</th>
                      <th className="text-right">Κάτω όριο</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.id} className="border-t border-ink-800">
                        <td className="py-1.5 tabular-nums">
                          {athens(r.created_at)}
                        </td>
                        <td className="font-medium">{r.symbol}</td>
                        <td className="text-right tabular-nums">
                          {price(r.price_eur_at_publication)}
                        </td>
                        <td className="text-right tabular-nums">
                          {r.technical_score}
                        </td>
                        <td className="text-right tabular-nums text-ink-300">
                          {price(r.invalidation)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </DataState>
        </Card>
      </div>
      <Glossary terms={["ema200", "veto", "riskoff", "high", "low", "rsi"]} />
    </>
  );
}

function CycleView({
  c,
  showFiltered,
  setShowFiltered,
}: {
  c: CycleDetail;
  showFiltered: boolean;
  setShowFiltered: (v: boolean) => void;
}) {
  const regime = REGIME_LABEL[c.market.regime ?? "unknown"];
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-400">
        <Badge tone={CYCLE_STATUS[c.status]?.tone}>
          {CYCLE_STATUS[c.status]?.label}
        </Badge>
        <Badge tone={regime.tone}>{regime.label}</Badge>
        <span>
          Σάρωση {athens(c.started_at)} · πλατφόρμα {c.venue_key ?? "—"} ·
          μηχανή v{c.engine_version}
        </span>
      </div>

      {c.market.btc_trend?.state === "below" && (
        <Alert tone="warning">
          Το Bitcoin έκλεισε {percent(Math.abs(c.market.btc_trend.gap_pct ?? 0))} κάτω από τον μέσο όρο των
          200 ημερών: η εφαρμογή δεν βγάζει νέα υποψήφια μέχρι να ξανακλείσει
          πάνω του. Τα μετρητά είναι κι αυτά θέση.
        </Alert>
      )}
      {c.market.btc_trend?.state === "unknown" && (
        <Alert tone="warning">
          Η τάση του Bitcoin είναι άγνωστη σε αυτή τη σάρωση, οπότε δεν βγήκαν
          νέα υποψήφια.
        </Alert>
      )}
      {!c.market.btc_trend && (c.market.candidate_rules?.min_score ?? 0) > 0 && (
        <Alert tone="warning">
          Η αγορά είναι πτωτική: τα κριτήρια έγιναν αυστηρότερα (τεχνικό σκορ
          τουλάχιστον {c.market.candidate_rules?.min_score}, έως{" "}
          {c.market.candidate_rules?.max_candidates} υποψήφια). Σε τέτοιες
          περιόδους τα μετρητά είναι συχνά η καλύτερη θέση.
        </Alert>
      )}

      {c.data_warnings.length > 0 && (
        <div className="space-y-2">
          {c.data_warnings.map((w) => (
            <Alert key={w} tone="warning">
              {warningLabel(w)}
            </Alert>
          ))}
        </div>
      )}

      <div className="grid gap-4 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Σαρώθηκαν"
          value={c.universe_size}
          hint="κορυφαία νομίσματα κατά κεφαλαιοποίηση"
        />
        <Stat
          label="Πέρασαν τα φίλτρα"
          value={c.passed_filters}
          hint="ασφάλεια, ρευστότητα, διαθεσιμότητα"
        />
        <Stat
          label="Τεχνική ανάλυση"
          value={c.analysed}
          hint="ημερήσια + 4ωρα κεριά"
        />
        <Stat
          label="Υποψήφια"
          value={c.candidates}
          tone={c.candidates ? "gold" : "default"}
          hint="για βαθύτερη έρευνα"
        />
      </div>

      {c.summary_text && (
        <Card
          title="Σύνοψη"
          subtitle={
            c.summary_source?.includes("+")
              ? "Υπολογισμένα στοιχεία + σχόλιο τοπικού AI"
              : "Μόνο υπολογισμένα στοιχεία"
          }
        >
          <p className="whitespace-pre-line text-sm leading-relaxed text-ink-200">
            {c.summary_text}
          </p>
        </Card>
      )}

      <Card
        title="Υποψήφια για βαθύτερη έρευνα"
        subtitle="Τεχνικά υγιή, χωρίς κόκκινες σημαίες, με στενό spread. Η τελική απόφαση θέλει θεμελιώδη, ρίσκο και μέγεθος θέσης με τα όριά σου: δες τις Κορυφαίες Ευκαιρίες."
      >
        {c.candidates_list.length === 0 && c.analysed === 0 ? (
          <Alert tone="warning">
            Η τεχνική ανάλυση δεν μπόρεσε να γίνει σε αυτόν τον κύκλο (π.χ. δεν
            ήρθαν δεδομένα από τις πηγές). Αυτό δεν σημαίνει ότι η αγορά δεν
            έχει ευκαιρίες: δες τις προειδοποιήσεις και περίμενε τον επόμενο
            κύκλο.
          </Alert>
        ) : c.candidates_list.length === 0 && c.market.btc_trend && c.market.btc_trend.state !== "above" ? (
          <Alert tone="info">
            Κανένα υποψήφιο, λόγω της τάσης του Bitcoin (δες πιο πάνω). Η
            ανάλυση κάθε νομίσματος είναι κανονικά στον πίνακα.
          </Alert>
        ) : c.candidates_list.length === 0 ? (
          <Alert tone="info">
            Κανένα νόμισμα δεν πέρασε όλους τους ελέγχους. Αυτό είναι αποδεκτό
            αποτέλεσμα: τα μετρητά είναι θέση.
          </Alert>
        ) : (
          <div className="space-y-3">
            {c.candidates_list.map((a) => (
              <CandidateCard key={a.coingecko_id} a={a} />
            ))}
          </div>
        )}
      </Card>

      <Card
        title="Όλα όσα αναλύθηκαν"
        subtitle="Ταξινόμηση κατά τεχνικό σκορ (0-100)."
      >
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr>
                <th className="py-1.5">Νόμισμα</th>
                <th className="text-right">Τιμή</th>
                <th className="text-right">7ημ.</th>
                <th className="text-right">RSI</th>
                <th className="text-right">Σκορ</th>
                <th className="pl-4">Κατάσταση</th>
                <th>Σημαίες</th>
              </tr>
            </thead>
            <tbody>
              {[...c.candidates_list, ...c.analysed_list].map((a) => (
                <tr key={a.coingecko_id} className="border-t border-ink-800">
                  <td className="py-1.5">
                    <Link href={`/asset?id=${a.coingecko_id}`} className="group">
                      <span className="font-medium group-hover:text-gold-300">{a.symbol}</span>{" "}
                      <span className="text-xs text-ink-400">{a.name}</span>
                    </Link>
                  </td>
                  <td className="text-right tabular-nums">
                    {price(a.price_eur)}
                  </td>
                  <td
                    className={cx(
                      "text-right tabular-nums",
                      changeTone(a.change_7d_pct),
                    )}
                  >
                    {change(a.change_7d_pct)}
                  </td>
                  <td className="text-right tabular-nums">
                    {number1(a.technical?.rsi_14)}
                  </td>
                  <td className="text-right font-semibold tabular-nums">
                    {a.technical?.sufficient_data ? a.technical_score : "—"}
                  </td>
                  <td className="pl-4">
                    <StatusBadge s={a.status} reasons={a.reasons} />
                  </td>
                  <td className="text-xs text-ink-400">
                    {a.reasons_el.join(", ") || "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <Card
        title="Γιατί απορρίφθηκαν τα υπόλοιπα"
        actions={
          <Button
            variant="ghost"
            onClick={() => setShowFiltered(!showFiltered)}
            className="text-xs"
          >
            {showFiltered ? "Απόκρυψη λίστας" : "Δες ένα-ένα"}
          </Button>
        }
      >
        <ul className="grid gap-1.5 text-sm sm:grid-cols-2">
          {c.rejections.map((r) => (
            <li
              key={r.reason}
              className="flex justify-between gap-4 border-b border-ink-800 py-1"
            >
              <span className="text-ink-300">{r.label}</span>
              <span className="tabular-nums">{r.count}</span>
            </li>
          ))}
        </ul>
        {showFiltered && (
          <div className="mt-4 max-h-96 overflow-y-auto">
            <table className="w-full text-sm">
              <tbody>
                {c.filtered_list.map((f) => (
                  <tr
                    key={`${f.symbol}-${f.rank}`}
                    className="border-t border-ink-800"
                  >
                    <td className="w-12 py-1 text-xs text-ink-400 tabular-nums">
                      #{f.rank ?? "—"}
                    </td>
                    <td className="py-1 font-medium">{f.symbol}</td>
                    <td className="py-1 text-xs text-ink-400">
                      {f.reasons_el.join(" · ")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

function CandidateCard({ a }: { a: AssetRow }) {
  const t = a.technical;
  return (
    <div className="rounded-lg border border-gold-600/40 bg-ink-850 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-ink-400">#{a.rank_in_cycle}</span>
            <Link href={`/asset?id=${a.coingecko_id}`} className="text-lg font-semibold hover:text-gold-300">
              {a.symbol}
            </Link>
            <span className="text-sm text-ink-400">{a.name}</span>
            <StatusBadge s={a.status} reasons={a.reasons} />
            {a.venue_available === null && (
              <Badge tone="warn">Διαθεσιμότητα στην πλατφόρμα: άγνωστη</Badge>
            )}
            {a.venue_available === true && (
              <Badge tone="gain">Διαθέσιμο στην πλατφόρμα σου</Badge>
            )}
          </div>
          <div className="mt-1 text-xs text-ink-400">
            Τιμή {price(a.price_eur)} ({athens(a.price_retrieved_at)}) · 24ω{" "}
            <span className={changeTone(a.change_24h_pct)}>
              {change(a.change_24h_pct)}
            </span>{" "}
            · 7ημ.{" "}
            <span className={changeTone(a.change_7d_pct)}>
              {change(a.change_7d_pct)}
            </span>
          </div>
        </div>
        <div className="text-right">
          <div className="text-2xl font-semibold tabular-nums text-gold-400">
            {a.technical_score}
          </div>
          <div className="text-[11px] text-ink-400">
            τεχνικό σκορ · ποιότητα δεδομένων {a.data_quality ?? "—"}%
          </div>
        </div>
      </div>

      {t && (
        <div className="mt-4 grid gap-4 md:grid-cols-3">
          <div className="space-y-1.5">
            {!t.sufficient_data && <p className="text-xs text-warn">Λίγο ιστορικό τιμών: δεν βαθμολογείται ακόμα.</p>}
            {Object.entries(COMPONENT_LABEL).map(([k, { label, max }]) => (
              <div key={k} className="flex items-center gap-2 text-xs">
                <span className="w-12 text-ink-400">{label}</span>
                <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-ink-700">
                  <div
                    className="h-full origin-left animate-grow rounded-full bg-gold-500"
                    style={{
                      width: `${((t.components[k] ?? 0) / max) * 100}%`,
                    }}
                  />
                </div>
                <span className="w-10 text-right tabular-nums text-ink-300">
                  {t.sufficient_data ? `${t.components[k] ?? 0}/${max}` : "—"}
                </span>
              </div>
            ))}
          </div>
          <dl className="space-y-1 text-xs">
            <Row k="Στήριξη" v={price(t.support_eur)} />
            <Row k="Πάνω όριο (αντίσταση)" v={price(t.resistance_eur)} />
            <Row k="Κάτω όριο (ακύρωση)" v={price(t.invalidation_eur)} strong />
          </dl>
          <dl className="space-y-1 text-xs">
            <Row k="RSI 14" v={number1(t.rsi_14)} />
            <Row
              k="Μεταβλητότητα (ετήσια)"
              v={
                t.volatility_annual_pct != null
                  ? `${number1(t.volatility_annual_pct)}%`
                  : "—"
              }
            />
            <Row
              k="Μέγ. πτώση 90 ημ."
              v={
                t.max_drawdown_90d_pct != null
                  ? `${number1(t.max_drawdown_90d_pct)}%`
                  : "—"
              }
            />
            <Row
              k="Spread (Binance)"
              v={
                t.spread_pct != null
                  ? `${t.spread_pct.toFixed(3).replace(".", ",")}%`
                  : "—"
              }
            />
          </dl>
        </div>
      )}
      <p className="mt-3 text-[11px] text-ink-400">
        Τα επίπεδα υπολογίζονται από τα κεριά {a.candle_pair} της Binance και
        μετατρέπονται σε ευρώ με ισοτιμία{" "}
        {t?.eur_per_quote != null
          ? `1 ${t.quote} = ${t.eur_per_quote.toFixed(4).replace(".", ",")} €`
          : "άγνωστη"}
        · η τιμή σε ευρώ από το CoinGecko. Το spread μετρήθηκε στη Binance· στην
        πλατφόρμα σου μπορεί να διαφέρει. Η «ακύρωση» είναι το σημείο όπου το
        τεχνικό σενάριο παύει να ισχύει, όχι έτοιμο stop-loss.
      </p>
      <Link
        href={`/asset?id=${a.coingecko_id}`}
        className="mt-3 inline-block rounded-lg border border-gold-600/50 px-3 py-1.5 text-xs text-gold-300 hover:bg-gold-500/10"
      >
        Γράφημα, θεμελιώδη και ειδήσεις →
      </Link>
    </div>
  );
}

function Row({ k, v, strong }: { k: string; v: string; strong?: boolean }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-ink-400">{k}</dt>
      <dd
        className={cx("tabular-nums", strong && "font-semibold text-ink-100")}
      >
        {v}
      </dd>
    </div>
  );
}
