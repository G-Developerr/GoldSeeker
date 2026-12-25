"use client";

import Link from "next/link";
import { LoadFailed, Stale } from "@/components/data-state";
import { Alert, Badge, Card, PageHeader, Spinner } from "@/components/ui";
import { athens, money } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { PROVIDER_CATEGORY } from "@/lib/labels";
import type { ProviderHealth, SpendOverview } from "@/lib/types";

function health(p: ProviderHealth): { label: string; tone: "gain" | "warn" | "loss" | "default" } {
  if (!p.in_use) return { label: "Δεν χρησιμοποιείται ακόμη", tone: "default" };
  if (p.consecutive_failures >= 3) return { label: "Εκτός λειτουργίας", tone: "loss" };
  if (p.consecutive_failures > 0) return { label: "Προβλήματα", tone: "warn" };
  return { label: "Λειτουργεί", tone: "gain" };
}

export default function DataSourcesPage() {
  const page = useApi<ProviderHealth[]>("/api/providers/status");
  const { data, loading } = page;
  const spend = useApi<SpendOverview>("/api/spend/overview");
  if (loading && !data) {
    return (
      <div className="flex justify-center py-20">
        <Spinner />
      </div>
    );
  }
  if (!data) return <LoadFailed of={page} />;

  const free = data.filter((p) => !p.paid);
  const paid = data.filter((p) => p.paid);
  const budget = (key: string) => spend.data?.providers.find((p) => p.key === key);

  return (
    <>
      <Stale of={page} />
      <PageHeader title="Πηγές Δεδομένων" subtitle="Από πού έρχονται τα στοιχεία, αν λειτουργούν και πόσο κοστίζουν." />
      <div className="mb-6">
        <Alert tone="success">
          Οι πηγές της αγοράς που χρησιμοποιούνται είναι δωρεάν. Οι επί πληρωμή υπηρεσίες ελέγχονται από τον{" "}
          <Link href="/rule-1" className="underline">
            Κανόνα #1
          </Link>{" "}
          και ανοίγουν μόνο με δικό σου ΟΚ και όριο εξόδων.
        </Alert>
      </div>

      <Card title="Δωρεάν πηγές">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr>
                <th className="py-1.5">Πηγή</th>
                <th>Είδος</th>
                <th>Κατάσταση</th>
                <th>Τελευταία επιτυχία</th>
                <th className="text-right">Κλήσεις</th>
                <th className="text-right">Αποτυχίες</th>
                <th className="text-right">Καθυστέρηση</th>
              </tr>
            </thead>
            <tbody>
              {free.map((p) => {
                const h = health(p);
                return (
                  <tr key={p.key} className="border-t border-ink-800 align-top">
                    <td className="py-2">
                      <div className="font-medium">{p.name}</div>
                      {p.last_error && p.consecutive_failures > 0 && <div className="text-xs text-loss">{p.last_error}</div>}
                      {!p.in_use && <div className="text-xs text-ink-400">Δεν χρησιμοποιείται ακόμα</div>}
                    </td>
                    <td className="py-2 text-ink-300">{PROVIDER_CATEGORY[p.category] ?? p.category}</td>
                    <td className="py-2">
                      <Badge tone={h.tone}>{h.label}</Badge>
                    </td>
                    <td className="py-2 tabular-nums text-ink-300">{athens(p.last_success_at)}</td>
                    <td className="py-2 text-right tabular-nums">{p.total_calls}</td>
                    <td className="py-2 text-right tabular-nums">{p.total_failures}</td>
                    <td className="py-2 text-right tabular-nums">{p.last_latency_ms != null ? `${Math.round(p.last_latency_ms)} ms` : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>

      <Card title="Επί πληρωμή" className="mt-6" subtitle="Δεν καλούνται ποτέ χωρίς εγκεκριμένο μηνιαίο όριο.">
        <ul className="grid gap-2 text-sm sm:grid-cols-2">
          {paid.map((p) => {
            const b = budget(p.key);
            return (
              <li key={p.key} className="flex items-center justify-between gap-3 rounded-lg border border-ink-800 px-3 py-2">
                <span>
                  {p.name} <span className="text-xs text-ink-400">· {PROVIDER_CATEGORY[p.category] ?? p.category}</span>
                </span>
                {!b ? (
                  <Badge>{spend.loading ? "…" : "Άγνωστο όριο"}</Badge>
                ) : b.locked ? (
                  <Badge>🔒 Κλειδωμένη</Badge>
                ) : (
                  <Badge tone="gain">Όριο {money(b.budget_eur)} / μήνα</Badge>
                )}
              </li>
            );
          })}
        </ul>
      </Card>
    </>
  );
}
