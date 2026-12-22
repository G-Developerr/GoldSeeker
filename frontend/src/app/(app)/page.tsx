"use client";

import Link from "next/link";
import { DataState } from "@/components/data-state";
import { Alert, Badge, Card, PageHeader, ProgressBar, Spinner, Stat } from "@/components/ui";
import { athens, money, percent } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { CAP_REASON, CYCLE_STATUS, PHASE_LABEL, PROTECTION_LABEL, REGIME_LABEL } from "@/lib/labels";
import { Pct } from "@/components/learning";
import type { CycleDetail, FinanceSummary, HealthReport, OutcomeStats, PaperState, ResearchSchedule, SpendOverview, Venue } from "@/lib/types";

const HEALTH: Record<string, { label: string; tone: "gain" | "warn" | "loss" | "default"; dot: string }> = {
  ok: { label: "Όλα εντάξει", tone: "gain", dot: "bg-gain" },
  warning: { label: "Θέλει προσοχή", tone: "warn", dot: "bg-warn" },
  critical: { label: "Πρόβλημα", tone: "loss", dot: "bg-loss" },
  unknown: { label: "Λίγα στοιχεία ακόμα", tone: "default", dot: "bg-ink-500" },
};

export default function OverviewPage() {
  const summary = useApi<FinanceSummary | null>("/api/finance/summary");
  const venues = useApi<{ mode: string; venues: Venue[] }>("/api/venues");
  const spend = useApi<SpendOverview>("/api/spend/overview");
  const latest = useApi<CycleDetail | null>("/api/research/cycles/latest");
  const schedule = useApi<ResearchSchedule>("/api/research/schedule");
  const health = useApi<HealthReport>("/api/system/health-report");
  const paper = useApi<PaperState>("/api/learning/paper");
  const accuracy = useApi<OutcomeStats>("/api/learning/outcomes?scope=episodes");

  if (summary.loading) {
    return (
      <div className="flex justify-center py-20">
        <Spinner />
      </div>
    );
  }

  const s = summary.data;

  return (
    <>
      <PageHeader title="Επισκόπηση" subtitle="Η οικονομική σου εικόνα, τα όρια προστασίας και η κατάσταση του συστήματος, με μια ματιά." />

      {summary.error && !s ? (
        <Alert tone="critical">{summary.error}</Alert>
      ) : !s ? (
        <Card title="Ξεκίνα από το Οικονομικό Προφίλ">
          <p className="text-sm text-ink-300">
            Για να υπολογίσει το GoldSeeker πόσα μπορείς να επενδύεις με ασφάλεια, συμπλήρωσε εισόδημα, έξοδα και
            αποταμιεύσεις. Τα στοιχεία αποθηκεύονται κρυπτογραφημένα και ισχύουν μόνο αφού τα εγκρίνεις.
          </p>
          <Link href="/finance" className="mt-4 inline-block rounded-lg bg-gold-500 px-3.5 py-2 text-sm font-medium text-ink-950 hover:bg-gold-400">
            Συμπλήρωση προφίλ
          </Link>
        </Card>
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-center gap-2">
            <Badge tone={PHASE_LABEL[s.phase].tone}>{PHASE_LABEL[s.phase].label}</Badge>
            <Badge tone="gold">Προφίλ: {PROTECTION_LABEL[s.limits.key].label}</Badge>
          </div>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Περίσσευμα μήνα" value={money(s.disposable_income)} hint={`Εισόδημα ${money(s.monthly_income)} · Έξοδα ${money(s.monthly_expenses)}`} />
            <Stat
              label="Όριο κρυπτό / μήνα"
              value={money(s.crypto_monthly_cap)}
              tone="gold"
              hint={CAP_REASON[s.crypto_cap_reason] ?? s.crypto_cap_reason}
            />
            <Stat label="Μέγιστη ζημιά / μήνα" value={money(s.max_monthly_loss)} tone={Number(s.max_monthly_loss) > 0 ? "warn" : "default"} hint="Σκληρό όριο, δεν παρακάμπτεται" />
            <Stat label="Αποταμίευση / μήνα" value={money(s.savings_monthly)} tone="gain" hint="Μένει σε ευρώ, εκτός κρυπτό" />
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card title="Αποθεματικό έκτακτης ανάγκης" className="lg:col-span-2">
              <div className="flex items-baseline justify-between text-sm">
                <span className="text-2xl font-semibold tabular-nums">{money(s.emergency_savings)}</span>
                <span className="text-ink-400">στόχος {money(s.emergency_target)}</span>
              </div>
              <div className="mt-3">
                <ProgressBar value={Number(s.emergency_savings)} max={Number(s.emergency_target)} label="Αποθεματικό έκτακτης ανάγκης" />
              </div>
              <p className="mt-3 text-sm text-ink-300">
                {Number(s.emergency_gap) > 0 ? (
                  <>
                    Λείπουν <b className="text-ink-100">{money(s.emergency_gap)}</b>. Βάζεις{" "}
                    <b className="text-ink-100">{money(s.reserve_contribution_monthly)}</b> τον μήνα
                    {s.months_to_full_reserve ? <> και ολοκληρώνεται σε περίπου {s.months_to_full_reserve} μήνες</> : null}.
                    Μέχρι τότε τα πραγματικά χρήματα σε κρυπτό είναι €0 και δοκιμάζουμε μόνο με paper trading.
                  </>
                ) : (
                  <>Το αποθεματικό είναι πλήρες. Δεν το αγγίζουμε ποτέ για επενδύσεις.</>
                )}
              </p>
            </Card>

            <Card title="Όρια προστασίας">
              <dl className="space-y-2 text-sm">
                <Row k="Ρίσκο ανά θέση" v={percent(s.limits.max_risk_per_position_pct, true) + " του κεφαλαίου"} />
                <Row k="Πάγωμα νέων θέσεων" v={`αν πέσει ${percent(s.limits.drawdown_freeze_pct, true)}`} />
                <Row k="Μέγιστες ανοιχτές θέσεις" v={String(s.limits.max_open_positions)} />
                <Row k="Έκθεση σε κρυπτό" v={`${percent(s.crypto_exposure_pct)} / max ${percent(s.max_crypto_exposure_pct)}`} />
              </dl>
            </Card>
          </div>

          {s.warnings.length > 0 && (
            <div className="space-y-2">
              {s.warnings.map((w) => (
                <Alert key={w.code} tone={w.severity}>
                  {w.message_el}
                </Alert>
              ))}
            </div>
          )}
        </div>
      )}

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card title="Πλατφόρμα αγοράς" actions={<Link href="/venues" className="text-xs text-gold-400 hover:underline">Αλλαγή</Link>}>
          <DataState of={venues}>
            {(v) => (
              <>
                <div className="text-lg font-semibold">{v.venues.find((x) => x.is_active)?.name ?? "—"}</div>
                <p className="mt-1 text-xs text-ink-400">
                  {v.mode === "cheapest_enabled" ? "Λειτουργία: η φθηνότερη από τις ενεργές" : "Λειτουργία: μόνο η ενεργή"}
                </p>
              </>
            )}
          </DataState>
        </Card>

        <Card title="Κανόνας #1 · Έξοδα" actions={<Link href="/rule-1" className="text-xs text-gold-400 hover:underline">Λεπτομέρειες</Link>}>
          <DataState of={spend}>
            {(sp) => (
              <>
                <div className="text-lg font-semibold tabular-nums">{money(sp.total_spent_this_month_eur)}</div>
                <p className="mt-1 text-xs text-ink-400">ξοδεύτηκαν αυτόν τον μήνα · {sp.pending_requests.length} αιτήματα σε αναμονή</p>
              </>
            )}
          </DataState>
        </Card>

        <Card title="Κύκλος έρευνας" actions={<Link href="/research" className="text-xs text-gold-400 hover:underline">Άνοιγμα</Link>}>
          <DataState
            of={latest}
            empty={
              <>
                <div className="text-lg font-semibold">{schedule.data ? `Κάθε ${schedule.data.interval_hours} ώρες` : "—"}</div>
                <p className="mt-1 text-xs text-ink-400">Δεν έχει γίνει ακόμη σάρωση. Ξεκίνα μία από το Κέντρο Έρευνας.</p>
              </>
            }
          >
            {(c) => (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-lg font-semibold tabular-nums">{c.candidates} υποψήφια</span>
                  <Badge tone={CYCLE_STATUS[c.status]?.tone}>{CYCLE_STATUS[c.status]?.label}</Badge>
                </div>
                <p className="mt-1 text-xs text-ink-400">
                  {REGIME_LABEL[c.market.regime ?? "unknown"].label} · σάρωση {athens(c.started_at)}
                  {schedule.data?.enabled && <> · επόμενη {athens(schedule.data.next_run_at)}</>}
                </p>
              </>
            )}
          </DataState>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card title="Υγεία συστήματος" actions={<Link href="/health" className="text-xs text-gold-400 hover:underline">Άνοιγμα</Link>}>
          <DataState of={health}>
            {(h) => (
              <>
                <div className="flex items-center gap-2 text-lg font-semibold">
                  <span className={`h-2.5 w-2.5 rounded-full ${HEALTH[h.status].dot}`} />
                  {HEALTH[h.status].label}
                </div>
                <p className="mt-1 text-xs text-ink-400">
                  {h.checks.filter((c) => c.status === "warning" || c.status === "critical").map((c) => c.title).join(", ") ||
                    `${h.checks.length} έλεγχοι πέρασαν`}
                </p>
              </>
            )}
          </DataState>
        </Card>

        <Card title="Backup" actions={<Link href="/security#backups" className="text-xs text-gold-400 hover:underline">Ρυθμίσεις</Link>}>
          <DataState of={health}>
            {(report) => {
              const b = report.checks.find((c) => c.key === "backup");
              const d = report.checks.find((c) => c.key === "drill");
              if (!b) return <span className="text-sm text-ink-400">—</span>;
              return (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-lg font-semibold">{b.at ? athens(b.at) : "Κανένα ακόμα"}</span>
                  </div>
                  <p className="mt-1 text-xs text-ink-400">
                    {d?.status === "ok" ? "Η δοκιμή επαναφοράς πέτυχε" : d?.status === "critical" ? "Η δοκιμή επαναφοράς απέτυχε" : d ? `Δοκιμή επαναφοράς: ${d.detail}` : "Κρυπτογραφημένο"}
                  </p>
                </>
              );
            }}
          </DataState>
        </Card>

        <Card title="Paper trading" actions={<Link href="/paper" className="text-xs text-gold-400 hover:underline">Άνοιγμα</Link>}>
          <DataState of={paper}>
            {({ summary: ps }) =>
              ps ? (
                <>
                  <div className="flex items-baseline gap-2">
                    <span className="text-lg font-semibold tabular-nums">{money(ps.equity_eur)}</span>
                    <Pct v={ps.return_pct} />
                  </div>
                  <p className="mt-1 text-xs text-ink-400">
                    BTC στο ίδιο διάστημα {ps.btc_return_pct === null ? "—" : <Pct v={ps.btc_return_pct} />} · {ps.positions.length} ανοιχτές θέσεις
                  </p>
                </>
              ) : (
                <>
                  <div className="text-lg font-semibold">Δεν ξεκίνησε</div>
                  <p className="mt-1 text-xs text-ink-400">Εξάσκηση με ψεύτικα χρήματα και αληθινές τιμές. Οι 2 πρώτοι μήνες του πλάνου σου.</p>
                </>
              )
            }
          </DataState>
        </Card>

        <Card title="Ακρίβεια σημάτων" actions={<Link href="/learning" className="text-xs text-gold-400 hover:underline">Άνοιγμα</Link>}>
          <DataState of={accuracy}>
            {(acc) => {
              const h = acc.horizons.find((x) => x.days === 30 && x.n_done > 0) ?? acc.horizons.find((x) => x.days === 7 && x.n_done > 0);
              if (!h)
                return (
                  <>
                    <div className="text-lg font-semibold">Σε αναμονή</div>
                    <p className="mt-1 text-xs text-ink-400">{acc.pending} μετρήσεις περιμένουν να περάσει ο χρόνος.</p>
                  </>
                );
              return (
                <>
                  <div className="flex items-baseline gap-2">
                    <span className="text-lg font-semibold tabular-nums">{percent(h.hit_rate_pct)}</span>
                    <span className="text-xs text-ink-400">κερδοφόρα στις {h.days} ημ.</span>
                  </div>
                  <p className="mt-1 text-xs text-ink-400">
                    Μέση απόδοση <Pct v={h.avg_return_pct} /> · {h.n_done} επεισόδια{h.small_sample ? " (μικρό δείγμα)" : ""}
                  </p>
                </>
              );
            }}
          </DataState>
        </Card>
      </div>
    </>
  );
}

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div className="flex justify-between gap-4">
      <dt className="text-ink-400">{k}</dt>
      <dd className="text-right tabular-nums">{v}</dd>
    </div>
  );
}
