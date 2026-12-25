"use client";

import Link from "next/link";
import { useEffect } from "react";
import { BackgroundCard } from "@/components/background-card";
import { LoadFailed, Stale } from "@/components/data-state";
import { SelfTestCard } from "@/components/self-test";
import { UpdateCard } from "@/components/updates";
import { UpgradeGuide } from "@/components/upgrade-guide";
import { Badge, Card, cx, PageHeader, Spinner, Stat } from "@/components/ui";
import { athens, spent } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { HealthReport, HealthStatus } from "@/lib/types";

const STATUS: Record<HealthStatus, { label: string; tone: "gain" | "warn" | "loss" | "default"; dot: string }> = {
  ok: { label: "Εντάξει", tone: "gain", dot: "bg-gain" },
  warning: { label: "Προσοχή", tone: "warn", dot: "bg-warn" },
  critical: { label: "Πρόβλημα", tone: "loss", dot: "bg-loss" },
  unknown: { label: "Άγνωστο", tone: "default", dot: "bg-ink-500" },
};

const OVERALL: Record<HealthStatus, string> = {
  ok: "Όλα δουλεύουν κανονικά.",
  warning: "Κάτι θέλει προσοχή· δες παρακάτω τι και πού.",
  critical: "Υπάρχει πρόβλημα που χρειάζεται τη βοήθειά σου.",
  unknown: "Δεν υπάρχουν ακόμα αρκετά στοιχεία (π.χ. πρώτη εκκίνηση).",
};

function uptime(s: number): string {
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  return d ? `${d} ημ. ${h} ώρ.` : h ? `${h} ώρ. ${m} λεπ.` : `${m} λεπ.`;
}

function every(min: number | null): string {
  if (min === null) return "όταν χρειάζεται";
  if (min < 60) return `κάθε ${min} λεπ.`;
  if (min < 1440) return `κάθε ${min / 60} ώρ.`;
  return min === 1440 ? "κάθε μέρα" : `κάθε ${min / 1440} ημ.`;
}

export default function HealthPage() {
  const page = useApi<HealthReport>("/api/system/health-report");
  const { data, loading, reload } = page;

  useEffect(() => {
    const t = setInterval(() => void reload(), 30_000);
    return () => clearInterval(t);
  }, [reload]);

  if (loading && !data)
    return (
      <div className="flex items-center gap-3 text-sm text-ink-400">
        <Spinner /> Έλεγχος συστήματος…
      </div>
    );
  if (!data) return <LoadFailed of={page} />;
  const st = STATUS[data.status];
  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Υγεία Συστήματος"
        subtitle="Αν όλα δουλεύουν: κύκλοι έρευνας, πηγές δεδομένων, εργασίες στο παρασκήνιο, backups, δίσκος. Ανανεώνεται κάθε 30 δευτερόλεπτα."
      />
      <div className={cx("mb-6 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border p-4 sm:p-5", data.status === "ok" ? "border-gain/30 bg-gain/5" : data.status === "critical" ? "border-loss/40 bg-loss/5" : data.status === "warning" ? "border-warn/40 bg-warn/5" : "border-ink-700 bg-ink-900/80")}>
        <span className={cx("h-4 w-4 shrink-0 rounded-full", st.dot, data.status !== "ok" && "animate-pulse")} />
        <div className="min-w-0 flex-1 basis-48">
          <div className="text-lg font-semibold">{st.label}</div>
          <div className="text-sm text-ink-300">{OVERALL[data.status]}</div>
        </div>
        <div className="ml-8 text-xs text-ink-400 sm:ml-auto sm:text-right">
          Έκδοση {data.version}
          <span className="sm:hidden"> · </span>
          <br className="hidden sm:block" />
          σε λειτουργία {uptime(data.uptime_seconds)}
        </div>
      </div>

      <div id="upgrade" className="scroll-mt-24">
        <UpdateCard />
      </div>

      <SelfTestCard onDone={reload} />

      <BackgroundCard />

      <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {data.checks.map((c) => {
          const s = STATUS[c.status];
          const body = (
            <div className={cx("lit h-full rounded-xl border bg-ink-900/80 p-4 transition", c.link ? "hover:border-gold-600" : "", c.status === "critical" ? "border-loss/50" : c.status === "warning" ? "border-warn/40" : "border-ink-700")}>
              <div className="flex items-center justify-between gap-2">
                <span className="inline-flex items-center gap-2 text-sm font-medium">
                  <span className={cx("h-2.5 w-2.5 rounded-full", s.dot)} />
                  {c.title}
                </span>
                <Badge tone={s.tone}>{s.label}</Badge>
              </div>
              <p className="mt-2 text-sm text-ink-300">{c.detail}</p>
              {c.at && <p className="mt-1 text-xs text-ink-400">{athens(c.at)}</p>}
            </div>
          );
          return c.link ? (
            <Link key={c.key} href={c.link}>
              {body}
            </Link>
          ) : (
            <div key={c.key}>{body}</div>
          );
        })}
      </div>

      <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Έξοδα αυτόν τον μήνα" value={spent(data.spend.spent_this_month_eur)} tone={Number(data.spend.spent_this_month_eur) > 0 ? "warn" : "gain"} hint="Κανόνας #1: μόνο με δική σου έγκριση" />
        <Stat label="Εγκεκριμένοι προϋπολογισμοί" value={data.spend.active_budgets} hint={data.spend.active_budgets ? "Δες τον Κανόνα #1" : "Καμία πληρωμένη υπηρεσία"} />
        <Stat label="Αιτήματα σε αναμονή" value={data.spend.pending_requests} tone={data.spend.pending_requests ? "warn" : "default"} />
        <Stat label="Τοπικό AI" value={<span className="text-base">{data.spend.local_ai}</span>} />
      </div>

      <Card title="Εργασίες στο παρασκήνιο" subtitle="Τι τρέχει μόνο του και πότε πέτυχε τελευταία φορά." className="mb-6">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr>
                <th className="py-1.5 font-medium">Εργασία</th>
                <th className="font-medium">Συχνότητα</th>
                <th className="font-medium">Τελευταία επιτυχία</th>
                <th className="font-medium">Τελευταία αποτυχία</th>
                <th className="text-right font-medium">Εκτελέσεις</th>
                <th className="pl-4 font-medium">Κατάσταση</th>
              </tr>
            </thead>
            <tbody>
              {data.jobs.map((j) => (
                <tr key={j.key} className="border-t border-ink-800 align-middle">
                  <td className="py-2">{j.title}</td>
                  <td className="text-ink-300">{every(j.every_minutes)}</td>
                  <td className="tabular-nums">{j.last_success_at ? athens(j.last_success_at) : "—"}</td>
                  <td className="tabular-nums">
                    {j.last_failure_at ? (
                      <span title={j.last_error ?? ""}>
                        {athens(j.last_failure_at)}
                        {j.last_error && <span className="block max-w-xs truncate text-xs text-loss">{j.last_error}</span>}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td className="text-right tabular-nums text-ink-300">
                    {j.total_runs}
                    {j.total_failures > 0 && <span className="text-loss"> / {j.total_failures} αποτ.</span>}
                  </td>
                  <td className="pl-4">
                    {j.total_runs === 0 ? (
                      <Badge>Δεν έτρεξε ακόμα</Badge>
                    ) : j.consecutive_failures ? (
                      <Badge tone="loss">{j.consecutive_failures === 1 ? "Απέτυχε την τελευταία φορά" : `${j.consecutive_failures} αποτυχίες στη σειρά`}</Badge>
                    ) : (
                      <Badge tone="gain">Εντάξει</Badge>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      <div id="upgrade-guide" className="scroll-mt-24">
        <UpgradeGuide version={data.version} />
      </div>

      <Card title="Σφάλματα των τελευταίων 7 ημερών" subtitle="Χωρίς ποσά ή προσωπικά στοιχεία: στις εργασίες με χρήματα κρατιέται μόνο το είδος του σφάλματος.">
        {data.failures.length === 0 ? (
          <p className="text-sm text-gain">Κανένα σφάλμα.</p>
        ) : (
          <ul className="max-h-80 space-y-1 overflow-y-auto text-sm">
            {data.failures.map((f, i) => (
              <li key={i} className="flex flex-wrap gap-x-3 rounded bg-ink-850 px-2 py-1">
                <span className="text-xs text-ink-400 tabular-nums">{athens(f.at)}</span>
                <span className="text-gold-300">{f.title}</span>
                <span className="font-mono text-xs text-ink-300">{f.error}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="mt-3 text-sm text-ink-300">
          Κάτι δεν δουλεύει ή λείπει; Γράψ&apos; το στα <Link href="/improvements" className="text-gold-300 underline">Αιτήματα βελτίωσης</Link> για να φτιαχτεί.
        </p>
      </Card>
    </>
  );
}
