"use client";

import { useState } from "react";
import { DataState, LoadFailed, Stale } from "@/components/data-state";
import { Skeleton } from "@/components/motion";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Stat } from "@/components/ui";
import { del, post } from "@/lib/api";
import { athens, money, spent } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { PROVIDER_CATEGORY } from "@/lib/labels";
import { readAmount } from "@/lib/numbers";
import type { ProviderRow, SpendOverview } from "@/lib/types";
import { PHONE } from "@/lib/where";

interface LedgerRow {
  provider_key: string;
  amount_eur: string;
  description: string;
  created_at: string;
}

export default function RuleOnePage() {
  const ov = useApi<SpendOverview>("/api/spend/overview");
  const ledger = useApi<LedgerRow[]>("/api/spend/ledger");
  const act = useAction();
  const [budgetFor, setBudgetFor] = useState<ProviderRow | null>(null);
  const [cap, setCap] = useState("");

  if (ov.loading && !ov.data) return <Skeleton />;
  if (!ov.data) return <LoadFailed of={ov} />;

  const free = ov.data.providers.filter((p) => !p.paid);
  const paid = ov.data.providers.filter((p) => p.paid);

  async function refresh() {
    await Promise.all([ov.reload(), ledger.reload()]);
  }

  async function decide(id: number, approve: boolean) {
    const ok = await act.run(() => post(`/api/spend/requests/${id}/decision`, { approve }));
    if (ok !== undefined) await refresh();
  }

  async function revoke(key: string) {
    const ok = await act.run(() => del(`/api/spend/budgets/${key}`));
    if (ok !== undefined) await refresh();
  }

  async function approveBudget() {
    if (!budgetFor) return;
    const value = readAmount(cap);
    if (!value) {
      act.setError("Γράψε ένα θετικό ποσό σε ευρώ, π.χ. 5 ή 5,50");
      return;
    }
    if (!window.confirm(`Εγκρίνεις έως ${money(value)} τον μήνα για ${budgetFor.name}; Δεν θα ξεπεραστεί ποτέ.`)) return;
    const ok = await act.run(() => post("/api/spend/budgets", { provider_key: budgetFor.key, monthly_cap_eur: value }));
    if (ok) {
      setBudgetFor(null);
      setCap("");
      await refresh();
    }
  }

  const nameOf = (key: string) => [...free, ...paid].find((p) => p.key === key)?.name ?? key;

  return (
    <>
      <Stale of={ov} />
      <PageHeader title="Κανόνας #1" subtitle="Καμία πληρωμή χωρίς το δικό σου ΟΚ. Αν δεν απαντήσεις σε ένα αίτημα, η απάντηση είναι όχι." />
      {PHONE && <p className="mb-4 text-xs text-ink-400">Εγκρίσεις και όρια αλλάζουν μόνο στον υπολογιστή.</p>}
      {act.error && !budgetFor && <div className="mb-4"><Alert tone="critical">{act.error}</Alert></div>}

      <div className="mb-6 grid gap-4 grid-cols-2 sm:grid-cols-3">
        <Stat label="Ξοδεύτηκαν αυτόν τον μήνα" value={spent(ov.data.total_spent_this_month_eur)} tone={Number(ov.data.total_spent_this_month_eur) > 0 ? "warn" : "gain"} />
        <Stat label="Δωρεάν πηγές" value={free.length} hint="Χρησιμοποιούνται χωρίς κόστος" />
        <Stat label="Πληρωμένες με έγκριση" value={paid.filter((p) => !p.locked).length} hint={`από ${paid.length} διαθέσιμες`} />
      </div>

      {ov.data.pending_requests.length > 0 && (
        <Card title="Αιτήματα που περιμένουν απάντηση" className="mb-6 border-gold-600/60">
          <ul className="space-y-3">
            {ov.data.pending_requests.map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-ink-850 p-3">
                <div className="text-sm">
                  <div className="font-medium">{nameOf(r.provider_key)} · έως {money(r.monthly_amount_eur)} / μήνα</div>
                  <div className="text-ink-300">{r.reason}</div>
                  <div className="text-xs text-ink-400">Λήγει (= όχι) {athens(r.expires_at)}</div>
                </div>
                {!PHONE && <div className="flex gap-2">
                  <Button onClick={() => decide(r.id, true)} disabled={act.busy}>Έγκριση</Button>
                  <Button variant="ghost" onClick={() => decide(r.id, false)} disabled={act.busy}>Απόρριψη</Button>
                </div>}
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card title="Πληρωμένες υπηρεσίες" subtitle="Κλειδωμένες μέχρι να εγκρίνεις μηνιαίο όριο. Ακόμα και τότε, το όριο δεν ξεπερνιέται ποτέ." className="mb-6">
        <div className="divide-y divide-ink-800">
          {paid.map((p) => (
            <div key={p.key} className="flex flex-wrap items-center justify-between gap-3 py-3">
              <div>
                <div className="flex items-center gap-2 text-sm font-medium">
                  {p.name}
                  <Badge>{PROVIDER_CATEGORY[p.category] ?? p.category}</Badge>
                  
                  {p.locked ? <Badge tone="loss">Κλειδωμένο</Badge> : <Badge tone="gain">Όριο {money(p.budget_eur)} / μήνα</Badge>}
                </div>
                {!p.locked && <div className="mt-0.5 text-xs text-ink-400">Ξοδεύτηκαν {spent(p.spent_this_month_eur)} αυτόν τον μήνα</div>}
              </div>
              {!PHONE && <div className="flex gap-2">
                {p.locked ? (
                  <Button variant="ghost" onClick={() => { setBudgetFor(p); setCap(""); act.setError(null); }}>Έγκριση ορίου</Button>
                ) : (
                  <Button variant="danger" onClick={() => revoke(p.key)} disabled={act.busy}>Ανάκληση</Button>
                )}
              </div>}
            </div>
          ))}
        </div>
        {budgetFor && (
          <div className="mt-4 flex flex-wrap items-end gap-3 rounded-lg border border-gold-600/50 bg-ink-850 p-4">
            <Field label={`Μηνιαίο όριο για ${budgetFor.name} (€)`}>
              <Input inputMode="decimal" value={cap} onChange={(e) => setCap(e.target.value)} className="w-40" autoFocus />
            </Field>
            <Button onClick={approveBudget} disabled={act.busy || !cap.trim()}>Εγκρίνω</Button>
            <Button variant="ghost" onClick={() => { setBudgetFor(null); act.setError(null); }}>Άκυρο</Button>
            {act.error && <div className="w-full"><Alert tone="critical">{act.error}</Alert></div>}
          </div>
        )}
      </Card>

      <Card title="Δωρεάν πηγές" className="mb-6">
        <ul className="grid gap-2 sm:grid-cols-2">
          {free.map((p) => (
            <li key={p.key} className="rounded-lg bg-ink-850 px-3 py-2 text-sm">
              <div className="flex items-center gap-2">{p.name} </div>
              {p.notes && <div className="text-xs text-ink-400">{p.notes}</div>}
            </li>
          ))}
        </ul>
      </Card>

      <Card title="Βιβλίο εξόδων" subtitle="Κάθε σεντ που ξοδεύτηκε, με ημερομηνία και αιτία.">
        <DataState of={ledger} isEmpty={(rows) => rows.length === 0} empty={<p className="text-sm text-ink-400">Δεν έχει ξοδευτεί τίποτα.</p>}>
          {(rows) => (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[460px] text-sm">
                <thead className="text-left text-xs text-ink-400"><tr><th className="py-1.5">Πότε</th><th>Υπηρεσία</th><th>Αιτία</th><th className="text-right">Ποσό</th></tr></thead>
                <tbody>
                  {rows.map((r, i) => (
                    <tr key={i} className="border-t border-ink-800">
                      <td className="py-2">{athens(r.created_at)}</td><td>{nameOf(r.provider_key)}</td><td>{r.description}</td>
                      <td className="text-right tabular-nums">{spent(r.amount_eur)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </DataState>
      </Card>
    </>
  );
}
