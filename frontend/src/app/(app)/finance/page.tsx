"use client";

import { useEffect, useState } from "react";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select, Spinner, Stat } from "@/components/ui";
import { post, put } from "@/lib/api";
import { athens, money } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { normaliseAmount } from "@/lib/numbers";
import { CAP_REASON, CATEGORY_LABEL, fieldLabel, fieldValue, HORIZON_LABEL, INCOME_KIND_LABEL, PHASE_LABEL, PROTECTION_LABEL } from "@/lib/labels";
import type { ExpenseItem, FinancialProfile, IncomeItem, Liability, ProfileResponse, ProtectionKey } from "@/lib/types";

const EMPTY: FinancialProfile = {
  currency: "EUR",
  employment_status: null,
  occupation: null,
  income: [{ label: "Μισθός", kind: "salary", monthly_amount: "" }],
  expenses: [{ label: "Βασικά έξοδα", category: "other", monthly_amount: "", essential: true }],
  liabilities: [],
  available_cash: "0",
  emergency_savings: "0",
  existing_investments: "0",
  crypto_holdings_value: "0",
  objectives: {
    desired_monthly_investment: null,
    max_crypto_exposure_pct: "30",
    profit_target_eur: null,
    profit_target_date: null,
    horizon: "months",
    protection_profile: "conservative",
    max_acceptable_monthly_loss_eur: null,
    emergency_reserve_months: 3,
    liquidity_needs_eur: "0",
  },
};

/** Boxes that must say something: an empty expense is unknown, not zero, and zero would allow investing. */
function missing(p: FinancialProfile): string | null {
  const rows: [string, { label: string }[], (r: never) => string[]][] = [
    ["Εισόδημα", p.income, (r: IncomeItem) => [r.monthly_amount]],
    ["Έξοδα", p.expenses, (r: ExpenseItem) => [r.monthly_amount]],
    ["Οφειλές", p.liabilities, (r: Liability) => [r.balance, r.monthly_payment]],
  ];
  for (const [title, list, amounts] of rows) {
    const i = list.findIndex((r) => amounts(r as never).some((v) => v.trim() === ""));
    if (i >= 0) return `${title}, γραμμή ${i + 1}${list[i].label ? ` («${list[i].label}»)` : ""}: γράψε το ποσό, ή σβήσε τη γραμμή με το ✕ αν δεν υπάρχει.`;
  }
  return null;
}

const same = (a: FinancialProfile, b: FinancialProfile) => JSON.stringify(normalise(a), order(a)) === JSON.stringify(normalise(b), order(a));
/** Every key once, sorted, so the order in which the server writes them does not matter. */
function order(p: FinancialProfile): string[] {
  const keys = new Set<string>();
  JSON.stringify([EMPTY, p, { balance: 0, monthly_payment: 0 }], (k, v) => (keys.add(k), v));
  return [...keys].sort();
}

// Send "" as 0 for required money fields and as null for optional ones.
function normalise(p: FinancialProfile): FinancialProfile {
  const req = (v: string) => (v.trim() === "" ? "0" : normaliseAmount(v));
  const opt = (v: string | null) => (v === null || v.trim() === "" ? null : normaliseAmount(v));
  return {
    ...p,
    employment_status: p.employment_status?.trim() || null,
    occupation: p.occupation?.trim() || null,
    income: p.income.map((i) => ({ ...i, monthly_amount: req(i.monthly_amount) })),
    expenses: p.expenses.map((e) => ({ ...e, monthly_amount: req(e.monthly_amount) })),
    liabilities: p.liabilities.map((l) => ({ ...l, balance: req(l.balance), monthly_payment: req(l.monthly_payment) })),
    available_cash: req(p.available_cash),
    emergency_savings: req(p.emergency_savings),
    existing_investments: req(p.existing_investments),
    crypto_holdings_value: req(p.crypto_holdings_value),
    objectives: {
      ...p.objectives,
      desired_monthly_investment: opt(p.objectives.desired_monthly_investment),
      profit_target_eur: opt(p.objectives.profit_target_eur),
      profit_target_date: opt(p.objectives.profit_target_date),
      max_acceptable_monthly_loss_eur: opt(p.objectives.max_acceptable_monthly_loss_eur),
      liquidity_needs_eur: req(p.objectives.liquidity_needs_eur),
      max_crypto_exposure_pct: req(p.objectives.max_crypto_exposure_pct),
    },
  };
}

function MoneyInput({ value, onChange, placeholder }: { value: string | null; onChange: (v: string) => void; placeholder?: string }) {
  const raw = value ?? "";
  const invalid = raw.trim() !== "" && !/^\d+(\.\d{1,2})?$/.test(normaliseAmount(raw));
  return (
    <div>
      <Input
        inputMode="decimal"
        value={raw}
        placeholder={placeholder ?? "0"}
        aria-invalid={invalid}
        className={invalid ? "border-loss/70 focus:border-loss" : undefined}
        onChange={(e) => onChange(e.target.value)}
      />
      {invalid && <p className="mt-1 text-[11px] text-loss">Μόνο αριθμός, π.χ. 70 ή 70,50</p>}
    </div>
  );
}

/** Keeps what is typed (also an empty box) while editing; only a whole number from 1 up reaches the profile. */
function MonthsInput({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  const [text, setText] = useState<string | null>(null);
  return (
    <Input
      inputMode="numeric"
      value={text ?? String(value)}
      onChange={(e) => {
        const t = e.target.value.replace(/\D/g, "");
        setText(t);
        if (Number(t) >= 1) onChange(Number(t));
      }}
      onBlur={() => setText(null)}
    />
  );
}

export default function FinancePage() {
  const prof = useApi<ProfileResponse>("/api/finance/profile");
  const [form, setForm] = useState<FinancialProfile | null>(null);
  const save = useAction();
  const decide = useAction();
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    if (prof.data && form === null) {
      // Initialise the editor once from the server state.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setForm(prof.data.draft?.data ?? prof.data.active?.data ?? EMPTY);
    }
  }, [prof.data, form]);

  if (prof.loading && !prof.data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (prof.error) return <Alert tone="critical">{prof.error}</Alert>;
  if (!form) return null;

  const set = (patch: Partial<FinancialProfile>) => setForm({ ...form, ...patch });
  const setObj = (patch: Partial<FinancialProfile["objectives"]>) => setForm({ ...form, objectives: { ...form.objectives, ...patch } });
  const draft = prof.data?.draft;

  // Compared by value: the server writes 900 as "900.00".
  const plain = (p: FinancialProfile) => JSON.parse(JSON.stringify(p), (_, v) => (typeof v === "string" && /^\d+\.\d+$/.test(v) ? v.replace(/\.?0+$/, "") : v)) as FinancialProfile;
  const changed = !!draft && !same(plain(form), plain(draft.data));

  async function saveDraft() {
    setSaved(false);
    const blank = missing(form!);
    if (blank) return save.setError(blank);
    if (!form!.expenses.some((e) => e.essential && Number(normaliseAmount(e.monthly_amount)) > 0)
      && !window.confirm("Δεν έγραψες κανένα βασικό έξοδο, οπότε το αποθεματικό θα υπολογιστεί στο μηδέν. Είναι σωστό ότι δεν έχεις βασικά έξοδα;")) return;
    const ok = await save.run(() => put("/api/finance/profile/draft", normalise(form!)));
    if (ok) {
      setSaved(true);
      await prof.reload();
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  async function approve(approveIt: boolean) {
    if (!draft) return;
    if (!approveIt && !window.confirm("Να πεταχτεί το πρόχειρο; Χάνονται και όσα άλλαξες στη φόρμα.")) return;
    const ok = await decide.run(() => post(`/api/finance/profile/${approveIt ? "approve" : "reject"}`, { version: draft.version, content_hash: draft.content_hash }));
    if (ok) {
      setSaved(false);
      if (!approveIt) setForm(prof.data?.active?.data ?? EMPTY);
      await prof.reload();
    }
  }

  return (
    <>
      <PageHeader
        title="Οικονομικό Προφίλ"
        subtitle="Κρυπτογραφημένο. Καμία αλλαγή δεν ισχύει πριν την εγκρίνεις."
        actions={prof.data?.active ? <Badge tone="gain">Ενεργή έκδοση v{prof.data.active.version} · {athens(prof.data.active.approved_at)}</Badge> : <Badge>Δεν υπάρχει ενεργό προφίλ</Badge>}
      />

      {draft && (
        <Card title={`Πρόχειρο v${draft.version}: έλεγξε και ενέκρινε`} subtitle="Αυτό θα αλλάξει αν πατήσεις Έγκριση." className="mb-6 border-gold-600/60">
          <div className="grid gap-4 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-400">Αλλαγές</h3>
              {draft.changes.filter((c) => c.field !== "currency").length === 0 ? (
                <p className="text-sm text-ink-400">Καμία διαφορά από την ενεργή έκδοση.</p>
              ) : (
                <ul className="max-h-64 space-y-1 overflow-y-auto text-xs">
                  {draft.changes.filter((c) => c.field !== "currency").map((c) => (
                    <li key={c.field} className="flex flex-wrap gap-x-2 rounded bg-ink-850 px-2 py-1">
                      <span className="text-ink-300">{fieldLabel(c.field)}</span>
                      <span className="text-loss line-through">{fieldValue(c.field, c.before)}</span>
                      <span className="text-gain">{fieldValue(c.field, c.after)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-400">Αποτέλεσμα μετά την έγκριση</h3>
              <div className="grid grid-cols-2 gap-2">
                <Stat label="Περίσσευμα" value={money(draft.preview_summary.disposable_income)} />
                <Stat label="Κρυπτό / μήνα" tone="gold" value={money(draft.preview_summary.crypto_monthly_cap)} hint={CAP_REASON[draft.preview_summary.crypto_cap_reason]} />
                <Stat label="Αποθεματικό / μήνα" value={money(draft.preview_summary.reserve_contribution_monthly)} />
                <Stat label="Μέγ. ζημιά / μήνα" tone="warn" value={money(draft.preview_summary.max_monthly_loss)} />
              </div>
              <div className="mt-2">
                <Badge tone={PHASE_LABEL[draft.preview_summary.phase].tone}>{PHASE_LABEL[draft.preview_summary.phase].label}</Badge>
              </div>
            </div>
          </div>
          {decide.error && <div className="mt-3"><Alert tone="critical">{decide.error}</Alert></div>}
          {changed && <div className="mt-3"><Alert tone="warning">Άλλαξες τη φόρμα μετά το πρόχειρο. Αποθήκευσέ το ξανά (στο τέλος της σελίδας), για να εγκρίνεις αυτά που βλέπεις.</Alert></div>}
          <div className="mt-4 flex gap-2">
            <Button onClick={() => approve(true)} disabled={decide.busy || changed}>Έγκριση</Button>
            <Button variant="ghost" onClick={() => approve(false)} disabled={decide.busy}>Απόρριψη</Button>
          </div>
        </Card>
      )}

      {saved && !draft && <div className="mb-4"><Alert tone="success">Αποθηκεύτηκε.</Alert></div>}

      <div className="space-y-6">
        <Card title="Εισόδημα (μηνιαίο, καθαρό)">
          <Rows
            items={form.income}
            onChange={(income) => set({ income })}
            blank={{ label: "", kind: "other", monthly_amount: "" } as IncomeItem}
            headers={[{ label: "Περιγραφή", span: "sm:col-span-5" }, { label: "Είδος", span: "sm:col-span-3" }, { label: "Ποσό / μήνα (€)", span: "sm:col-span-3" }]}
            render={(it: IncomeItem, upd) => (
              <>
                <Cell label="Περιγραφή" span="sm:col-span-5"><Input value={it.label} onChange={(e) => upd({ label: e.target.value })} /></Cell>
                <Cell label="Είδος" span="sm:col-span-3">
                  <Select value={it.kind} onChange={(e) => upd({ kind: e.target.value as IncomeItem["kind"] })}>
                    {Object.entries(INCOME_KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </Select>
                </Cell>
                <Cell label="Ποσό / μήνα (€)" span="sm:col-span-3"><MoneyInput value={it.monthly_amount} onChange={(v) => upd({ monthly_amount: v })} /></Cell>
              </>
            )}
          />
          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <Field label="Επαγγελματική κατάσταση (προαιρετικό)">
              <Input value={form.employment_status ?? ""} onChange={(e) => set({ employment_status: e.target.value })} />
            </Field>
            <Field label="Επάγγελμα (προαιρετικό)">
              <Input value={form.occupation ?? ""} onChange={(e) => set({ occupation: e.target.value })} />
            </Field>
          </div>
        </Card>

        <Card title="Μηνιαία έξοδα" subtitle="Τα «βασικά» μετράνε στο αποθεματικό έκτακτης ανάγκης. Τις δόσεις δανείων τις βάζεις στις Οφειλές.">
          <Rows
            items={form.expenses}
            onChange={(expenses) => set({ expenses })}
            blank={{ label: "", category: "other", monthly_amount: "", essential: true } as ExpenseItem}
            headers={[{ label: "Περιγραφή", span: "sm:col-span-4" }, { label: "Κατηγορία", span: "sm:col-span-3" }, { label: "Ποσό / μήνα (€)", span: "sm:col-span-2" }, { label: "Βασικό;", span: "sm:col-span-2" }]}
            render={(it: ExpenseItem, upd) => (
              <>
                <Cell label="Περιγραφή" span="sm:col-span-4"><Input value={it.label} onChange={(e) => upd({ label: e.target.value })} /></Cell>
                <Cell label="Κατηγορία" span="sm:col-span-3">
                  <Select value={it.category} onChange={(e) => upd({ category: e.target.value as ExpenseItem["category"] })}>
                    {Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </Select>
                </Cell>
                <Cell label="Ποσό / μήνα (€)" span="sm:col-span-2"><MoneyInput value={it.monthly_amount} onChange={(v) => upd({ monthly_amount: v })} /></Cell>
                <label className="flex items-center gap-2 text-xs text-ink-300 sm:col-span-2">
                  <input type="checkbox" checked={it.essential} onChange={(e) => upd({ essential: e.target.checked })} className="accent-amber-500" />
                  Βασικό
                </label>
              </>
            )}
          />
        </Card>

        <Card title="Οφειλές" subtitle="Μόνο ό,τι αποπληρώνεται: δάνεια, κάρτες, αγορές με δόσεις. Ενοίκια και πάγια (π.χ. γκαράζ) πάνε στα Έξοδα. Άφησε κενό αν δεν έχεις.">
          <Rows
            items={form.liabilities}
            onChange={(liabilities) => set({ liabilities })}
            blank={{ label: "", balance: "", monthly_payment: "" }}
            headers={[{ label: "Περιγραφή", span: "sm:col-span-5" }, { label: "Υπόλοιπο που χρωστάς (€)", span: "sm:col-span-3" }, { label: "Δόση / μήνα (€)", span: "sm:col-span-3" }]}
            render={(it: Liability, upd) => (
              <>
                <Cell label="Περιγραφή" span="sm:col-span-5"><Input value={it.label} onChange={(e) => upd({ label: e.target.value })} /></Cell>
                <Cell label="Υπόλοιπο που χρωστάς (€)" span="sm:col-span-3"><MoneyInput value={it.balance} onChange={(v) => upd({ balance: v })} /></Cell>
                <Cell label="Δόση / μήνα (€)" span="sm:col-span-3"><MoneyInput value={it.monthly_payment} onChange={(v) => upd({ monthly_payment: v })} /></Cell>
              </>
            )}
          />
        </Card>

        <Card title="Περιουσία σήμερα">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Field label="Αποθεματικό έκτακτης ανάγκης" hint="Δεν επενδύεται ποτέ."><MoneyInput value={form.emergency_savings} onChange={(v) => set({ emergency_savings: v })} /></Field>
            <Field label="Άλλα διαθέσιμα μετρητά"><MoneyInput value={form.available_cash} onChange={(v) => set({ available_cash: v })} /></Field>
            <Field label="Άλλες επενδύσεις"><MoneyInput value={form.existing_investments} onChange={(v) => set({ existing_investments: v })} /></Field>
            <Field label="Αξία κρυπτό που έχεις"><MoneyInput value={form.crypto_holdings_value} onChange={(v) => set({ crypto_holdings_value: v })} /></Field>
          </div>
        </Card>

        <Card title="Στόχοι και προστασία">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <Field label="Προφίλ προστασίας" hint={PROTECTION_LABEL[form.objectives.protection_profile].text}>
              <Select value={form.objectives.protection_profile} onChange={(e) => setObj({ protection_profile: e.target.value as ProtectionKey })}>
                {Object.entries(PROTECTION_LABEL).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </Select>
            </Field>
            <Field label="Πόσα θέλεις να επενδύεις / μήνα" hint="Αν ξεπερνά το όριο του προφίλ, ισχύει το όριο.">
              <MoneyInput value={form.objectives.desired_monthly_investment} placeholder="όσο επιτρέπει το όριο" onChange={(v) => setObj({ desired_monthly_investment: v })} />
            </Field>
            <Field label="Μέγιστη ζημιά που αντέχεις / μήνα" hint="Ισχύει το μικρότερο από αυτό και το όριο του προφίλ.">
              <MoneyInput value={form.objectives.max_acceptable_monthly_loss_eur} placeholder="όριο προφίλ" onChange={(v) => setObj({ max_acceptable_monthly_loss_eur: v })} />
            </Field>
            <Field label="Μήνες αποθεματικού">
              <MonthsInput value={form.objectives.emergency_reserve_months} onChange={(v) => setObj({ emergency_reserve_months: v })} />
            </Field>
            <Field label="Μέγιστη έκθεση σε κρυπτό (%)" hint="Ποσοστό των ρευστών σου.">
              <Input inputMode="decimal" value={form.objectives.max_crypto_exposure_pct} onChange={(e) => setObj({ max_crypto_exposure_pct: e.target.value })} />
            </Field>
            <Field label="Επιπλέον ρευστότητα που κρατάς πάντα">
              <MoneyInput value={form.objectives.liquidity_needs_eur} onChange={(v) => setObj({ liquidity_needs_eur: v })} />
            </Field>
            <Field label="Ορίζοντας">
              <Select value={form.objectives.horizon} onChange={(e) => setObj({ horizon: e.target.value as FinancialProfile["objectives"]["horizon"] })}>
                {Object.entries(HORIZON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </Select>
            </Field>
            <Field label="Στόχος κέρδους (€, προαιρετικό)">
              <MoneyInput value={form.objectives.profit_target_eur} placeholder="—" onChange={(v) => setObj({ profit_target_eur: v })} />
            </Field>
            <Field label="Μέχρι (ημερομηνία, προαιρετικό)">
              <Input type="date" value={form.objectives.profit_target_date ?? ""} onChange={(e) => setObj({ profit_target_date: e.target.value || null })} />
            </Field>
          </div>
        </Card>

        {save.error && <Alert tone="critical">{save.error}</Alert>}
        <div className="flex justify-end">
          <Button onClick={saveDraft} disabled={save.busy}>{save.busy ? "Αποθήκευση…" : "Αποθήκευση ως πρόχειρο"}</Button>
        </div>
      </div>
    </>
  );
}

/** One box of a row: its name is visible on a phone, where the column titles are hidden, and always read aloud. */
function Cell({ label, span, children }: { label: string; span: string; children: React.ReactNode }) {
  return (
    <label className={`block ${span}`}>
      <span className="mb-1 block text-xs text-ink-400 sm:sr-only">{label}</span>
      {children}
    </label>
  );
}

function Rows<T>({
  items,
  onChange,
  blank,
  render,
  headers,
}: {
  items: T[];
  onChange: (items: T[]) => void;
  blank: T;
  render: (item: T, update: (patch: Partial<T>) => void) => React.ReactNode;
  /** Column titles shown above the rows (labels stay visible after typing). */
  headers?: { label: string; span: string }[];
}) {
  return (
    <div className="space-y-2">
      {headers && items.length > 0 && (
        <div className="hidden gap-2 text-[11px] font-medium uppercase tracking-wide text-ink-400 sm:grid sm:grid-cols-12">
          {headers.map((h) => (
            <div key={h.label} className={h.span}>
              {h.label}
            </div>
          ))}
        </div>
      )}
      {items.map((it, idx) => (
        <div key={idx} className="grid gap-2 sm:grid-cols-12 sm:items-center">
          {render(it, (patch) => onChange(items.map((x, i) => (i === idx ? { ...x, ...patch } : x))))}
          <button
            type="button"
            onClick={() => onChange(items.filter((_, i) => i !== idx))}
            className="justify-self-start rounded-lg px-2 py-1 text-xs text-ink-400 hover:text-loss sm:col-span-1 sm:justify-self-end"
            aria-label="Αφαίρεση"
          >
            ✕
          </button>
        </div>
      ))}
      <button type="button" onClick={() => onChange([...items, blank])} className="text-xs text-gold-400 hover:underline">
        + Προσθήκη
      </button>
    </div>
  );
}
