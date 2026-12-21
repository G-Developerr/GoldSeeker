"use client";

import Link from "next/link";
import { Alert, Badge, Card, PageHeader, ProgressBar, Spinner, Stat } from "@/components/ui";
import { athens, money, percent } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { CAP_REASON, CYCLE_STATUS, PHASE_LABEL, PROTECTION_LABEL, REGIME_LABEL } from "@/lib/labels";
import type { CycleDetail, FinanceSummary, ResearchSchedule, SpendOverview, Venue } from "@/lib/types";

export default function OverviewPage() {
  const summary = useApi<FinanceSummary | null>("/api/finance/summary");
  const venues = useApi<{ mode: string; venues: Venue[] }>("/api/venues");
  const spend = useApi<SpendOverview>("/api/spend/overview");
  const latest = useApi<CycleDetail | null>("/api/research/cycles/latest");
  const schedule = useApi<ResearchSchedule>("/api/research/schedule");

  if (summary.loading) {
    return (
      <div className="flex justify-center py-20">
        <Spinner />
      </div>
    );
  }

  const s = summary.data;
  const active = venues.data?.venues.find((v) => v.is_active);

  return (
    <>
      <PageHeader title="Επισκόπηση" subtitle="Η οικονομική σου εικόνα και τα όρια προστασίας, με μια ματιά." />

      {!s ? (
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
                <ProgressBar value={Number(s.emergency_savings)} max={Number(s.emergency_target)} />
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
          {active ? (
            <>
              <div className="text-lg font-semibold">{active.name}</div>
              <p className="mt-1 text-xs text-ink-400">
                {venues.data?.mode === "cheapest_enabled" ? "Λειτουργία: η φθηνότερη από τις ενεργές" : "Λειτουργία: μόνο η ενεργή"}
              </p>
            </>
          ) : (
            <span className="text-sm text-ink-400">—</span>
          )}
        </Card>

        <Card title="Κανόνας #1 · Έξοδα" actions={<Link href="/rule-1" className="text-xs text-gold-400 hover:underline">Λεπτομέρειες</Link>}>
          <div className="text-lg font-semibold tabular-nums">{money(spend.data?.total_spent_this_month_eur ?? "0")}</div>
          <p className="mt-1 text-xs text-ink-400">
            ξοδεύτηκαν αυτόν τον μήνα · {spend.data?.pending_requests.length ?? 0} αιτήματα σε αναμονή
          </p>
        </Card>

        <Card title="Κύκλος έρευνας" actions={<Link href="/research" className="text-xs text-gold-400 hover:underline">Άνοιγμα</Link>}>
          {latest.data ? (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-lg font-semibold tabular-nums">{latest.data.candidates} υποψήφια</span>
                <Badge tone={CYCLE_STATUS[latest.data.status]?.tone}>{CYCLE_STATUS[latest.data.status]?.label}</Badge>
              </div>
              <p className="mt-1 text-xs text-ink-400">
                {REGIME_LABEL[latest.data.market.regime ?? "unknown"].label} · σάρωση {athens(latest.data.started_at)}
                {schedule.data?.enabled && <> · επόμενη {athens(schedule.data.next_run_at)}</>}
              </p>
            </>
          ) : (
            <>
              <div className="text-lg font-semibold">Κάθε {schedule.data?.interval_hours ?? 3} ώρες</div>
              <p className="mt-1 text-xs text-ink-400">Δεν έχει γίνει ακόμη σάρωση. Ξεκίνα μία από το Κέντρο Έρευνας.</p>
            </>
          )}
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
