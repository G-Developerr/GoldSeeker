"use client";

import Link from "next/link";
import { type FormEvent, useState } from "react";
import { LoadFailed, Settling, Stale } from "@/components/data-state";
import { Skeleton } from "@/components/motion";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, ProgressBar, Select } from "@/components/ui";
import { del, post, put } from "@/lib/api";
import { athens, money, number, percent, price, quantity } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { readAmount, toAmountText } from "@/lib/numbers";
import type { MonthlyPlan } from "@/lib/types";

const SPLITS = [100, 75, 50, 25, 0];
const NAME: Record<string, string> = { BTC: "Bitcoin", ETH: "Ethereum" };
const monthName = (m: string) => new Date(`${m}-15T12:00:00Z`).toLocaleDateString("el-GR", { month: "long", year: "numeric" });
type Plan = NonNullable<MonthlyPlan["plan"]>;

export default function PlanPage() {
  const page = useApi<MonthlyPlan>("/api/plan");
  const [editing, setEditing] = useState(false);
  const v = page.data;
  if (page.loading && !v) return <Skeleton />;
  if (!v) return <LoadFailed of={page} />;
  const take = (next: MonthlyPlan) => {
    page.setData(next);
    setEditing(false);
  };
  return (
    <>
      <PageHeader title="Μηνιαίο πλάνο" subtitle="Το ίδιο ποσό σε Bitcoin και Ethereum κάθε μήνα, πάντα μέσα στα όριά σου. Σου το θυμίζω· η αγορά γίνεται μόνο από εσένα." />
      <Stale of={page} />
      {!v.real_money && (
        <div className="mb-6">
          <Alert tone="warning">
            Τώρα τα όριά σου δεν αφήνουν αγορά με αληθινά χρήματα. Μπορείς να φτιάξεις το πλάνο από τώρα και θα περιμένει. <Link href="/risk" className="underline">Δες τα όρια</Link>
          </Alert>
        </div>
      )}
      <Settling of={page}>
        <div className="space-y-6">
          {v.plan && !editing ? <Now p={v.plan} onChanged={take} onEdit={() => setEditing(true)} /> : <PlanForm v={v} onSaved={take} onCancel={v.plan ? () => setEditing(false) : undefined} />}
          {v.plan && v.plan.history.length > 1 && <History p={v.plan} />}
          <Past s={v.study} />
        </div>
      </Settling>
    </>
  );
}

function PlanForm({ v, onSaved, onCancel }: { v: MonthlyPlan; onSaved: (v: MonthlyPlan) => void; onCancel?: () => void }) {
  const act = useAction();
  const [amount, setAmount] = useState(v.plan ? toAmountText(v.plan.monthly_eur) : "");
  const [btc, setBtc] = useState(v.plan?.btc_pct ?? 50);
  const [day, setDay] = useState(v.plan?.day ?? 5);
  async function save(e: FormEvent) {
    e.preventDefault();
    const monthly = readAmount(amount);
    if (!monthly) return act.setError("Γράψε ένα ποσό σε ευρώ, π.χ. 50.");
    if (/\.\d{3,}$/.test(monthly)) return act.setError("Το ποσό παίρνει έως δύο δεκαδικά, π.χ. 50,25.");
    const r = await act.run(() => put<MonthlyPlan>("/api/plan", { monthly_eur: monthly, btc_pct: btc, day }));
    if (r) onSaved(r);
  }
  return (
    <Card title={v.plan ? "Αλλαγή πλάνου" : "Φτιάξε το πλάνο σου"} subtitle={v.cap_eur !== null ? `Το μηνιαίο όριό σου για κρυπτονομίσματα είναι ${money(v.cap_eur)}. Το πλάνο δεν το αλλάζει.` : "Χωρίς εγκεκριμένο Οικονομικό Προφίλ δεν υπάρχουν όρια, άρα ούτε ποσό που χωράει."}>
      <form onSubmit={save} className="grid gap-4 sm:grid-cols-3 sm:items-start">
        <Field label="Κάθε μήνα (€)"><Input inputMode="decimal" value={amount} placeholder="π.χ. 50" onChange={(e) => setAmount(e.target.value)} /></Field>
        <Field label="Μοίρασμα">
          <Select value={btc} onChange={(e) => setBtc(Number(e.target.value))}>
            {[...new Set([...SPLITS, btc])].sort((a, b) => b - a).map((s) => <option key={s} value={s}>{s === 100 ? "Μόνο Bitcoin" : s === 0 ? "Μόνο Ethereum" : `${s}% Bitcoin, ${100 - s}% Ethereum`}</option>)}
          </Select>
        </Field>
        <Field label="Ημέρα του μήνα" hint="Υπενθύμιση στις 10:00">
          <Select value={day} onChange={(e) => setDay(Number(e.target.value))}>
            {Array.from({ length: v.last_day }, (_, i) => i + 1).map((d) => <option key={d} value={d}>{d}</option>)}
          </Select>
        </Field>
        <div className="flex flex-wrap items-center gap-3 sm:col-span-3">
          <Button type="submit" disabled={act.busy}>{act.busy ? "Αποθηκεύω…" : "Αποθήκευση πλάνου"}</Button>
          {onCancel && <Button type="button" variant="ghost" onClick={onCancel}>Άκυρο</Button>}
        </div>
      </form>
      {act.error && <div className="mt-4"><Alert tone="critical">{act.error}</Alert></div>}
    </Card>
  );
}

function Now({ p, onChanged, onEdit }: { p: Plan; onChanged: (v: MonthlyPlan) => void; onEdit: () => void }) {
  const act = useAction();
  const n = p.now;
  const run = (f: () => Promise<MonthlyPlan>) => void act.run(async () => onChanged(await f()));
  return (
    <Card
      title={`Αυτόν τον μήνα: ${monthName(n.month)}`}
      subtitle={`Πλάνο ${money(p.monthly_eur)} στις ${p.day} του μήνα${p.next_at ? ` · επόμενη υπενθύμιση ${athens(p.next_at)}` : ""}`}
      actions={!p.active ? <Badge tone="warn">Σε παύση</Badge> : n.done ? <Badge tone="gain">Έγινε</Badge> : undefined}
    >
      {n.stopped.length > 0 && <div className="mb-4"><Alert tone="warning">{n.stopped.join("\n")}</Alert></div>}
      <div className="grid gap-4 sm:grid-cols-2">
        {n.parts.map((x) => (
          <div key={x.symbol} className="rounded-xl border border-ink-700 p-4">
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-medium">{NAME[x.symbol] ?? x.symbol}</span>
              <span className="text-xs tabular-nums text-ink-400">{money(x.bought_eur)} από {money(x.planned_eur)}</span>
            </div>
            <div className="mt-2"><ProgressBar value={Number(x.bought_eur)} max={Number(x.planned_eur)} label={`Αγορές ${x.symbol} του μήνα`} /></div>
            {x.done ? (
              <p className="mt-3 text-sm text-gain">Η αγορά του μήνα έγινε.</p>
            ) : (
              <>
                <p className="mt-3 text-xs text-ink-400">Χωράνε σήμερα</p>
                <p className="text-xl font-semibold tabular-nums text-gold-400">{money(x.fits_eur)}</p>
                {x.quantity !== null && <p className="text-xs text-ink-400">περίπου {quantity(x.quantity)} {x.symbol} στα {price(x.price_eur)}, {athens(x.price_at)}</p>}
                {x.why.map((w) => <p key={w} className="mt-1 text-xs text-ink-300">{w}</p>)}
                {x.small && <p className="mt-1 text-xs text-warn">Μικρό ποσό: η χρέωση ζυγίζει περισσότερο. Μπορείς να το αφήσεις για τον άλλο μήνα.</p>}
                {Number(x.fits_eur) > 0 && <Link href={`/check?coin=${encodeURIComponent(x.coingecko_id)}`} className="mt-2 inline-block text-sm text-gold-300 hover:underline pointer-coarse:py-1.5">Έλεγχος πριν αγοράσεις →</Link>}
              </>
            )}
          </div>
        ))}
      </div>
      <p className="mt-4 text-xs text-ink-400">Μετράει μόνο ό,τι γράφεις στο Χαρτοφυλάκιο με νέα χρήματα. Όταν ένα όριο κόβει το ποσό, το πλάνο το ακολουθεί και δεν το μεταφέρει στον επόμενο μήνα.</p>
      <div className="mt-4 flex flex-wrap gap-3 border-t border-ink-800 pt-3">
        <Button variant="ghost" onClick={onEdit} disabled={act.busy}>Αλλαγή</Button>
        <Button variant="ghost" disabled={act.busy} onClick={() => run(() => post<MonthlyPlan>("/api/plan/active", { active: !p.active }))}>{p.active ? "Παύση" : "Συνέχεια"}</Button>
        <Button variant="danger" disabled={act.busy} onClick={() => window.confirm("Να σβηστεί το πλάνο; Οι αγορές σου μένουν.") && run(() => del<MonthlyPlan>("/api/plan"))}>Διαγραφή</Button>
      </div>
      {act.error && <div className="mt-4"><Alert tone="critical">{act.error}</Alert></div>}
    </Card>
  );
}

function History({ p }: { p: Plan }) {
  return (
    <Card title="Μήνας με τον μήνα" subtitle="Πόσα Bitcoin και Ethereum αγόρασες, δίπλα στο σημερινό πλάνο.">
      <ul className="space-y-3 text-sm">
        {p.history.map((h) => (
          <li key={h.month} className="grid grid-cols-[8.5rem_1fr_auto] items-center gap-3">
            <span className="text-ink-300">{monthName(h.month)}</span>
            <ProgressBar value={Number(h.bought_eur)} max={Number(p.monthly_eur)} label={monthName(h.month)} />
            <span className="tabular-nums">{money(h.bought_eur)}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Past({ s }: { s: MonthlyPlan["study"] }) {
  const rows = [
    { name: "Όλα μαζί την πρώτη μέρα", v: s.once },
    { name: "Σε 12 μηνιαίες δόσεις", v: s.monthly },
  ];
  return (
    <Card title="Τι έκαναν οι δόσεις στο παρελθόν" subtitle={`Μισά Bitcoin, μισά Ethereum, αποτέλεσμα μετά από 12 μήνες, με έξοδα. ${number(s.starts, 0)} ημέρες έναρξης, από Ιούνιο 2018 έως Δεκέμβριο 2025.`}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-ink-400">
            <tr>
              <th className="py-1.5 text-left font-medium">Τρόπος</th>
              <th className="py-1.5 pl-3 text-right font-medium">Διάμεσος</th>
              <th className="py-1.5 pl-3 text-right font-medium">Χειρότερο</th>
              <th className="py-1.5 pl-3 text-right font-medium">Με ζημιά</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.name} className="border-t border-ink-800">
                <td className="py-1.5">{r.name}</td>
                <td className="py-1.5 pl-3 text-right tabular-nums text-gain">{percent(r.v.median_pct)}</td>
                <td className="py-1.5 pl-3 text-right tabular-nums text-loss">{percent(r.v.worst_pct)}</td>
                <td className="py-1.5 pl-3 text-right tabular-nums">{r.v.loss_share_pct}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="mt-3 text-sm text-ink-300">
        Οι δόσεις βγήκαν καλύτερες στο {s.beats_pct}% των περιπτώσεων συνολικά, αλλά στο {s.when_bad_pct}% όταν η αγορά με τη μία έχανε. Δηλαδή συνήθως κερδίζεις λιγότερα, και πονάς λιγότερο όταν πάει στραβά.
      </p>
      <p className="mt-2 text-xs text-ink-400">Τέσσερις μικρότερες αγορές μέσα στον μήνα δεν έδωσαν καλύτερο αποτέλεσμα από μία. Οι περίοδοι επικαλύπτονται, άρα τα ανεξάρτητα δείγματα είναι πολύ λιγότερα. Το παρελθόν δεν υπόσχεται το μέλλον.</p>
    </Card>
  );
}
