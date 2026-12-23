"use client";

import Link from "next/link";
import { useState } from "react";
import { LoadFailed, Stale } from "@/components/data-state";
import { Cell, MoneyInput, Rows } from "@/components/money-rows";
import { Alert, Button, Card, cx, Field, Input, PageHeader, Select, Spinner, Stat } from "@/components/ui";
import { del, put } from "@/lib/api";
import { scrollStyle } from "@/lib/device";
import { count, money, sign } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { CATEGORY_LABEL } from "@/lib/labels";
import { normaliseAmount, toAmountText } from "@/lib/numbers";
import type { MonthRecord, MonthsResponse } from "@/lib/types";

const CATEGORIES = { ...CATEGORY_LABEL, debt: "Δόση οφειλής" } as Record<string, string>;
const CHOICES = 13; // the running month and a year back

const nameFmt = new Intl.DateTimeFormat("el-GR", { month: "long", year: "numeric", timeZone: "UTC" });
const nameOf = (m: string) => nameFmt.format(new Date(`${m}-01T12:00:00Z`));
const back = (m: string, n: number) => {
  const [y, mo] = m.split("-").map(Number);
  const t = y * 12 + mo - 1 - n;
  return `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, "0")}`;
};

export default function ExpensesPage() {
  const of = useApi<MonthsResponse>("/api/finance/months");
  const [picked, setPicked] = useState<string | null>(null);
  const { data: d } = of;
  if (!d) return of.loading ? <div className="flex justify-center py-20"><Spinner /></div> : <LoadFailed of={of} />;

  const written = (m: string) => d.months.find((x) => x.month === m);
  // The month that has just ended, until it is written down; after that the running one.
  const month = picked ?? (written(d.last)?.complete ? d.current : d.last);
  const row = written(month);
  const latest = d.months.find((m) => m.complete);
  return (
    <>
      <Stale of={of} />
      <PageHeader title="Έξοδα του μήνα" subtitle="Τι μπήκε και τι βγήκε στ᾽ αλήθεια, δίπλα σε όσα υπολόγιζες. Κρυπτογραφημένα, μόνο στον υπολογιστή σου." />

      {latest && (
        <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Τελευταίος πλήρης μήνας" value={nameOf(latest.month)} />
          <Stat label="Μπήκαν" value={money(latest.income)} hint={latest.planned_income ? `Υπολόγιζες ${money(latest.planned_income)}` : undefined} />
          <Stat label="Βγήκαν" value={money(latest.spent)} hint={latest.planned_spent ? `Υπολόγιζες ${money(latest.planned_spent)}` : undefined} />
          <Stat label="Έμειναν" value={money(latest.left)} tone={sign(latest.left) < 0 ? "loss" : "gain"} />
        </div>
      )}
      <Finding d={d} />

      <div className="grid items-start gap-6 xl:grid-cols-[3fr_2fr]">
        <Card title={`Συμπλήρωσε: ${nameOf(month)}`} subtitle="Γράψε ό,τι πλήρωσες πραγματικά. Αν ένα ποσό δεν το θυμάσαι, άφησέ το κενό: δεν μετράει για μηδέν.">
          <Field label="Μήνας">
            <Select value={month} onChange={(e) => setPicked(e.target.value)}>
              {Array.from({ length: CHOICES }, (_, i) => back(d.current, i)).map((m) => (
                <option key={m} value={m}>{nameOf(m)}{written(m) ? " ✓" : m === d.current ? " (τρέχει ακόμα)" : ""}</option>
              ))}
            </Select>
          </Field>
          <MonthForm key={month} month={month} row={row} d={d} onSaved={of.setData} onOpen={() => setPicked(month)} />
        </Card>
        <Card title="Οι μήνες σου" subtitle="Η γραμμή δείχνει τα έξοδα που είχες υπολογίσει στο προφίλ.">
          {d.months.length === 0 ? <p className="text-sm text-ink-400">Δεν έχεις γράψει κανέναν μήνα ακόμα.</p> : <Months months={d.months} onPick={(m) => { setPicked(m); window.scrollTo({ top: 0, behavior: scrollStyle() }); }} />}
        </Card>
      </div>
    </>
  );
}

function Finding({ d }: { d: MonthsResponse }) {
  const a = d.average;
  if (d.months.length === 0) return null;
  let body: React.ReactNode;
  if (!a.finding) {
    if (a.months >= a.needed) return null;
    body = <Alert tone="info">Με {count(a.needed - a.months, "πλήρη μήνα", "πλήρεις μήνες")} ακόμα θα σου πω αν το οικονομικό σου προφίλ ταιριάζει με την πραγματικότητα.</Alert>;
  } else {
    const numbers = `Στους ${a.months} τελευταίους μήνες έβγαιναν κατά μέσο όρο ${money(a.spent)} και έμπαιναν ${money(a.income)}.`;
    body = a.finding === "same" ? (
      <Alert tone="success">{numbers} Ταιριάζει με το προφίλ σου.</Alert>
    ) : (
      <Alert tone={a.finding === "worse" ? "warning" : "info"}>
        {numbers} {a.finding === "worse" ? "Είναι χειρότερα από το προφίλ σου, άρα τα όριά σου βγαίνουν από χρήματα που δεν υπάρχουν." : "Είναι καλύτερα από το προφίλ σου."}{" "}
        Τα όρια δεν αλλάζουν μόνα τους. <Link href="/finance" className="underline">Διόρθωσε το Οικονομικό Προφίλ →</Link>
      </Alert>
    );
  }
  return <div className="mb-6">{body}</div>;
}

type Line = { label: string; category: string; amount: string };
const BLANK: Line = { label: "", category: "other", amount: "" };

/** The rows of the profile, without their amounts: what was planned is not what was paid. */
function fromProfile(d: MonthsResponse): Line[] {
  return d.template.length > 0 ? d.template.map((t) => ({ label: t.label, category: t.category, amount: "" })) : [BLANK];
}

function MonthForm({ month, row, d, onSaved, onOpen }: { month: string; row: MonthRecord | undefined; d: MonthsResponse; onSaved: (v: MonthsResponse) => void; onOpen: () => void }) {
  const [income, setIncome] = useState(toAmountText(row?.income));
  const [lines, setLines] = useState<Line[]>(() =>
    row ? row.expenses.map((e) => ({ label: e.label, category: e.category, amount: toAmountText(e.amount) })) : fromProfile(d),
  );
  const [saved, setSaved] = useState(false);
  const act = useAction();
  const planned = (l: Line) => d.template.find((t) => t.label === l.label && t.category === l.category)?.planned;
  const change = (f: () => void) => {
    f();
    setSaved(false);
  };

  async function save() {
    const amount = (v: string) => (v.trim() === "" ? null : normaliseAmount(v));
    const all = [income, ...lines.map((l) => l.amount)].map(amount);
    if (all.some((v) => v !== null && !/^\d+(\.\d{1,2})?$/.test(v))) return act.setError("Κάποιο ποσό δεν διαβάζεται. Γράψε μόνο αριθμό, π.χ. 70 ή 70,50.");
    if (all.every((v) => v === null)) return act.setError("Γράψε τουλάχιστον ένα ποσό.");
    const nameless = lines.findIndex((l) => l.label.trim() === "" && l.amount.trim() !== "");
    if (nameless >= 0) return act.setError(`Γραμμή ${nameless + 1}: γράψε τι ήταν αυτό το έξοδο.`);
    onOpen(); // stay on this month, although it is complete now
    const body = { income: amount(income), expenses: lines.filter((l) => l.label.trim() !== "").map((l) => ({ label: l.label.trim(), category: l.category, amount: amount(l.amount) })) };
    const next = await act.run(() => put<MonthsResponse>(`/api/finance/months/${month}`, body));
    if (next) {
      onSaved(next);
      setSaved(true);
    }
  }

  async function remove() {
    if (!window.confirm(`Να σβηστούν όσα έγραψες για: ${nameOf(month)};`)) return;
    const next = await act.run(() => del<MonthsResponse>(`/api/finance/months/${month}`));
    if (next) {
      onSaved(next);
      setIncome("");
      setLines(fromProfile(next));
    }
  }

  return (
    <div className="mt-4 space-y-5">
      <Field label="Πόσα μπήκαν συνολικά (€)" hint={d.planned_income ? `Στο προφίλ σου: ${money(d.planned_income)}` : undefined}>
        <MoneyInput value={income} placeholder="—" onChange={(v) => change(() => setIncome(v))} />
      </Field>
      <Rows
        items={lines}
        onChange={(v) => change(() => setLines(v))}
        blank={BLANK}
        headers={[{ label: "Τι πλήρωσες", span: "sm:col-span-5" }, { label: "Κατηγορία", span: "sm:col-span-3" }, { label: "Ποσό (€)", span: "sm:col-span-3" }]}
        render={(l, upd) => (
          <>
            <Cell label="Τι πλήρωσες" span="sm:col-span-5"><Input value={l.label} maxLength={80} onChange={(e) => upd({ label: e.target.value })} /></Cell>
            <Cell label="Κατηγορία" span="sm:col-span-3">
              <Select value={l.category} onChange={(e) => upd({ category: e.target.value })}>
                {Object.entries(CATEGORIES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </Select>
            </Cell>
            <Cell label="Ποσό (€)" span="sm:col-span-3">
              <MoneyInput value={l.amount} placeholder={planned(l) ? `σχέδιο ${toAmountText(planned(l))}` : "—"} onChange={(v) => upd({ amount: v })} />
            </Cell>
          </>
        )}
      />
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      {saved && !act.error && <Alert tone="success">Αποθηκεύτηκε.{row && row.missing > 0 ? ` Λείπουν ακόμα ${count(row.missing, "ποσό", "ποσά")}, οπότε ο μήνας δεν συγκρίνεται με το προφίλ.` : ""}</Alert>}
      <div className="flex flex-wrap justify-end gap-2">
        {row && <Button variant="ghost" onClick={remove} disabled={act.busy}>Σβήσιμο</Button>}
        <Button onClick={save} disabled={act.busy}>{act.busy ? "Αποθήκευση…" : "Αποθήκευση"}</Button>
      </div>
    </div>
  );
}

function Months({ months, onPick }: { months: MonthRecord[]; onPick: (m: string) => void }) {
  const max = Math.max(1, ...months.flatMap((m) => [Number(m.spent), Number(m.planned_spent ?? 0)]));
  return (
    <ul className="space-y-4">
      {months.map((m) => {
        const plan = m.planned_spent ? Number(m.planned_spent) : null;
        const over = m.over_plan !== null && sign(m.over_plan) > 0;
        return (
          <li key={m.month}>
            <button type="button" onClick={() => onPick(m.month)} className="w-full rounded-lg text-left hover:opacity-85">
              <span className="flex flex-wrap items-baseline justify-between gap-x-3 text-sm">
                <span>{nameOf(m.month)}</span>
                <span className="tabular-nums">{money(m.spent)}</span>
              </span>
              <span className="relative mt-1.5 block h-2.5 rounded-full bg-ink-700" aria-hidden>
                <span className={cx("block h-full origin-left animate-grow rounded-full", over ? "bg-warn" : "bg-gold-500")} style={{ width: `${(Number(m.spent) / max) * 100}%` }} />
                {plan !== null && <span className="absolute -inset-y-1 w-0.5 bg-ink-100" style={{ left: `min(${(plan / max) * 100}%, calc(100% - 2px))` }} />}
              </span>
              <span className="mt-1 block text-xs text-ink-400">
                {m.missing > 0
                  ? `Λείπουν ${count(m.missing, "ποσό", "ποσά")}`
                  : m.over_plan === null
                    ? "Χωρίς προφίλ για σύγκριση"
                    : sign(m.over_plan) === 0
                      ? "Όσα υπολόγιζες"
                      : `${money(String(Math.abs(Number(m.over_plan))))} ${over ? "πάνω από" : "κάτω από"} όσα υπολόγιζες`}
                {m.left !== null && ` · έμειναν ${money(m.left)}`}
                {m.running && " · τρέχει ακόμα"}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
