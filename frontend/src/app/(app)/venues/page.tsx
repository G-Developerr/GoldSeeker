"use client";

import { Glossary } from "@/components/glossary";
import { useState } from "react";
import { LoadFailed, Stale, Trouble } from "@/components/data-state";
import { Skeleton } from "@/components/motion";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select } from "@/components/ui";
import { get, patch, post, put } from "@/lib/api";
import { athens, count, money, number } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { normaliseAmount, toAmountText } from "@/lib/numbers";
import { MICA_LABEL } from "@/lib/labels";
import type { FeeEstimate, ListingSummary, Venue } from "@/lib/types";

type VenueForm = Pick<Venue, "fee_model" | "maker_fee_pct" | "taker_fee_pct" | "flat_fee_pct" | "min_fee_eur" | "spread_estimate_pct" | "supports_limit_orders" | "mica_status" | "notes"> & { fees_confirmed: boolean };

const num = (v: string | null) => (v === null || v.trim() === "" ? null : normaliseAmount(v));

export default function VenuesPage() {
  const page = useApi<{ mode: string; venues: Venue[] }>("/api/venues");
  const { data, loading, reload } = page;
  const act = useAction();
  const edit = useAction();
  const [editing, setEditing] = useState<string | null>(null);
  const [form, setForm] = useState<VenueForm | null>(null);
  const [amount, setAmount] = useState("100");
  const [orderType, setOrderType] = useState<"limit" | "market">("market");
  const compared = useApi<FeeEstimate[]>(Number(num(amount)) > 0 ? `/api/venues/fees/compare?amount=${encodeURIComponent(num(amount) ?? "")}&order_type=${orderType}` : null);
  const fees = compared.data;
  const spreads = fees?.some((f) => f.known && f.reason !== "spread_not_included");

  if (loading && !data) return <Skeleton />;
  if (!data) return <LoadFailed of={page} />;

  const name = (key: string) => data.venues.find((v) => v.key === key)?.name ?? key;

  async function doAct(fn: () => Promise<unknown>) {
    const ok = await act.run(fn);
    if (ok !== undefined) {
      await Promise.all([reload(), compared.reload()]);
    }
  }

  function startEdit(v: Venue) {
    edit.setError(null);
    setEditing(v.key);
    setForm({
      fee_model: v.fee_model, maker_fee_pct: toAmountText(v.maker_fee_pct), taker_fee_pct: toAmountText(v.taker_fee_pct), flat_fee_pct: toAmountText(v.flat_fee_pct),
      min_fee_eur: toAmountText(v.min_fee_eur), spread_estimate_pct: toAmountText(v.spread_estimate_pct), supports_limit_orders: v.supports_limit_orders,
      mica_status: v.mica_status, notes: v.notes, fees_confirmed: false,
    });
  }

  async function saveEdit() {
    if (!editing || !form) return;
    const ok = await edit.run(() =>
      patch(`/api/venues/${editing}`, {
        ...form,
        maker_fee_pct: num(form.maker_fee_pct),
        taker_fee_pct: num(form.taker_fee_pct),
        flat_fee_pct: num(form.flat_fee_pct),
        min_fee_eur: num(form.min_fee_eur),
        spread_estimate_pct: num(form.spread_estimate_pct),
      }),
    );
    if (ok === undefined) return; // the form stays open with what was typed
    setEditing(null);
    await Promise.all([reload(), compared.reload()]);
  }

  const fee = (v: string | null) => `${number(v, 4)}%`; // 0,075% is not 0,08%

  return (
    <>
      <Stale of={page} />
      <PageHeader title="Πλατφόρμες Αγοράς" subtitle="Διάλεξε από πού αγοράζεις. Οι χρεώσεις είναι ήδη συμπληρωμένες, και όλοι οι υπολογισμοί γίνονται με αυτές." />
      {act.error && <div className="mb-4"><Alert tone="critical">{act.error}</Alert></div>}

      <Card title="Λειτουργία" className="mb-6">
        <div className="flex flex-wrap gap-2">
          {[
            ["active_only", "Μόνο η ενεργή πλατφόρμα"],
            ["cheapest_enabled", "Η φθηνότερη από τις ενεργοποιημένες"],
          ].map(([k, label]) => (
            <Button key={k} variant={data.mode === k ? "primary" : "ghost"} onClick={() => doAct(() => put("/api/venues/mode", { mode: k }))} disabled={act.busy}>
              {label}
            </Button>
          ))}
        </div>
      </Card>

      <div className="space-y-3">
        {data.venues.map((v) => {
          const unknown = v.fee_model === "flat" ? v.flat_fee_pct === null : v.maker_fee_pct === null || v.taker_fee_pct === null;
          return (
            <Card key={v.key} className={v.is_active ? "border-gold-600/70" : ""}>
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold">{v.name}</span>
                    {v.is_active && <Badge tone="gold">Ενεργή</Badge>}
                    {v.enabled && !v.is_active && <Badge>Ενεργοποιημένη</Badge>}
                    <Badge tone={MICA_LABEL[v.mica_status].tone}>{MICA_LABEL[v.mica_status].label}</Badge>
                  </div>
                  <div className="mt-1.5 text-sm text-ink-300">
                    {unknown ? (
                      <span className="text-warn">Άγνωστες χρεώσεις. Συμπλήρωσέ τες από τον λογαριασμό σου.</span>
                    ) : v.fee_model === "flat" ? (
                      <>Χρέωση {fee(v.flat_fee_pct)} ανά συναλλαγή{Number(v.min_fee_eur) > 0 ? `, ελάχιστη ${money(v.min_fee_eur)}` : ""}</>
                    ) : (
                      <>Άμεση αγορά {fee(v.taker_fee_pct)} (taker) · Με δική σου τιμή {fee(v.maker_fee_pct)} (maker){Number(v.min_fee_eur) > 0 ? ` · ελάχιστη ${money(v.min_fee_eur)}` : ""}</>
                    )}
                    {!v.supports_limit_orders && " · χωρίς εντολές με δική σου τιμή (limit)"}
                  </div>
                  <div className="mt-1 text-xs text-ink-400">
                    {v.fees_verified_at ? `Χρεώσεις ενημερώθηκαν από σένα: ${athens(v.fees_verified_at)}` : v.fees_checked_on ? `Από τη δημόσια σελίδα της πλατφόρμας, ${v.fees_checked_on.split("-").reverse().join("/")}` : "Χρεώσεις: δεν έχουν επιβεβαιωθεί από σένα"}
                    {v.fees_source_url && (
                      <> · <a href={v.fees_source_url} target="_blank" rel="noreferrer noopener" className="text-gold-400 hover:underline">πηγή</a></>
                    )}
                  </div>
                  {v.notes && <p className="mt-1 text-xs text-ink-400">{v.notes}</p>}
                </div>
                <div className="flex flex-wrap gap-2">
                  {!v.is_active && <Button onClick={() => doAct(() => post(`/api/venues/${v.key}/activate`))} disabled={act.busy}>Κάνε ενεργή</Button>}
                  {!v.is_active && (
                    <Button variant="ghost" onClick={() => doAct(() => post(`/api/venues/${v.key}/enabled`, { enabled: !v.enabled }))} disabled={act.busy}>
                      {v.enabled ? "Απενεργοποίηση" : "Ενεργοποίηση"}
                    </Button>
                  )}
                  <Button variant="ghost" onClick={() => (editing === v.key ? setEditing(null) : startEdit(v))}>Χρεώσεις</Button>
                </div>
              </div>

              {editing === v.key && form && (
                <div className="mt-4 grid gap-3 border-t border-ink-700 pt-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Field label="Μοντέλο χρέωσης">
                    <Select value={form.fee_model} onChange={(e) => setForm({ ...form, fee_model: e.target.value as Venue["fee_model"] })}>
                      <option value="maker_taker">Maker / Taker (ανταλλακτήριο)</option>
                      <option value="flat">Σταθερό % ανά συναλλαγή</option>
                    </Select>
                  </Field>
                  {form.fee_model === "flat" ? (
                    <Field label="Χρέωση %"><Input inputMode="decimal" value={form.flat_fee_pct ?? ""} onChange={(e) => setForm({ ...form, flat_fee_pct: e.target.value })} /></Field>
                  ) : (
                    <>
                      <Field label="Maker %"><Input inputMode="decimal" value={form.maker_fee_pct ?? ""} onChange={(e) => setForm({ ...form, maker_fee_pct: e.target.value })} /></Field>
                      <Field label="Taker %"><Input inputMode="decimal" value={form.taker_fee_pct ?? ""} onChange={(e) => setForm({ ...form, taker_fee_pct: e.target.value })} /></Field>
                    </>
                  )}
                  <Field label="Ελάχιστη χρέωση €"><Input inputMode="decimal" value={form.min_fee_eur ?? ""} onChange={(e) => setForm({ ...form, min_fee_eur: e.target.value })} /></Field>
                  <Field label="Εκτίμηση spread %"><Input inputMode="decimal" value={form.spread_estimate_pct ?? ""} onChange={(e) => setForm({ ...form, spread_estimate_pct: e.target.value })} /></Field>
                  <Field label="MiCA">
                    <Select value={form.mica_status} onChange={(e) => setForm({ ...form, mica_status: e.target.value as Venue["mica_status"] })}>
                      <option value="unverified">Μη επαληθευμένο</option>
                      <option value="owner_verified">Το επαλήθευσα</option>
                      <option value="not_authorised">Χωρίς άδεια</option>
                    </Select>
                  </Field>
                  <label className="flex items-center gap-2 self-end pb-2 text-sm text-ink-300">
                    <input type="checkbox" checked={form.supports_limit_orders} onChange={(e) => setForm({ ...form, supports_limit_orders: e.target.checked })} />
                    Limit orders
                  </label>
                  <label className="flex items-center gap-2 self-end pb-2 text-sm text-ink-300 sm:col-span-2">
                    <input type="checkbox" checked={form.fees_confirmed} onChange={(e) => setForm({ ...form, fees_confirmed: e.target.checked })} />
                    Επιβεβαίωσα τις χρεώσεις στον λογαριασμό μου
                  </label>
                  {edit.error && <div className="sm:col-span-2 lg:col-span-4"><Alert tone="critical">{edit.error}</Alert></div>}
                  <div className="flex items-end gap-2 sm:col-span-2 lg:col-span-4">
                    <Button onClick={saveEdit} disabled={edit.busy}>Αποθήκευση</Button>
                    <Button variant="ghost" onClick={() => setEditing(null)}>Άκυρο</Button>
                  </div>
                </div>
              )}
            </Card>
          );
        })}
      </div>

      <ListingsCard venues={data.venues} />

      <Card title="Σύγκριση χρεώσεων" subtitle="Πόσο κοστίζει να αγοράσεις και μετά να πουλήσεις το ίδιο ποσό, σε κάθε πλατφόρμα. Πρώτη η φθηνότερη." className="mt-6">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Ποσό €"><Input inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} className="w-32" /></Field>
          <Field label="Τύπος εντολής">
            <Select value={orderType} onChange={(e) => setOrderType(e.target.value as "limit" | "market")} className="w-64">
              <option value="market">Άμεση αγορά (taker)</option>
              <option value="limit">Με δική σου τιμή (maker)</option>
            </Select>
          </Field>
        </div>
        {compared.error && <div className="mt-3"><Alert tone="critical">{compared.error}</Alert></div>}
        {fees && (
          <div className="overflow-x-auto">
          <table className="mt-4 w-full text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr><th className="py-1.5">Πλατφόρμα</th><th>Σύνολο</th><th>Αγορά</th><th>Πώληση</th>{spreads && <th>Spread</th>}</tr>
            </thead>
            <tbody>
              {fees.map((f, i) => (
                <tr key={f.venue_key} className="border-t border-ink-800">
                  <td className="py-2">{name(f.venue_key)} {i === 0 && f.known && fees.every((x) => !x.known || Number(x.round_trip_eur) >= Number(f.round_trip_eur)) && <Badge tone="gain">φθηνότερη</Badge>}</td>
                  {f.known ? (
                    <>
                      <td className="font-semibold tabular-nums">{money(f.round_trip_eur)} <span className="text-xs text-ink-400">({fee(f.round_trip_pct)})</span></td>
                      <td className="tabular-nums">{money(f.buy_fee_eur)}</td>
                      <td className="tabular-nums">{money(f.sell_fee_eur)}</td>
                      {spreads && <td className="tabular-nums">{f.reason === "spread_not_included" ? <span className="text-ink-400">άγνωστο</span> : money(f.spread_cost_eur)}</td>}
                    </>
                  ) : (
                    <td colSpan={4} className="text-warn">Άγνωστες χρεώσεις. Δεν κάνουμε εκτίμηση.</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-ink-400">Μόνο οι χρεώσεις. Το spread, η μικρή διαφορά ανάμεσα στην τιμή αγοράς και πώλησης, μπαίνει μόνο όπου το έχεις γράψει.</p>
          </div>
        )}
      </Card>
      <Glossary terms={["maker", "spread", "mica"]} />
    </>
  );
}

function ListingsCard({ venues }: { venues: Venue[] }) {
  const summary = useApi<ListingSummary>("/api/venues/listings/summary");
  const act = useAction();
  const [editing, setEditing] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [saved, setSaved] = useState<string | null>(null);

  async function openEditor(key: string) {
    const r = await act.run(() => get<{ symbols: string[] }>(`/api/venues/${key}/listings`));
    if (r) {
      setText(r.symbols.join(", "));
      setEditing(key);
      setSaved(null);
    }
  }

  async function save() {
    if (!editing) return;
    const r = await act.run(() => put<{ count: number }>(`/api/venues/${editing}/listings`, { symbols: text }));
    if (r) {
      setSaved(`${r.count === 1 ? "Αποθηκεύτηκε 1 νόμισμα" : `Αποθηκεύτηκαν ${r.count} νομίσματα`}.`);
      setEditing(null);
      await summary.reload();
    }
  }

  async function sync(key: string) {
    const r = await act.run(() => post<{ count: number }>(`/api/venues/${key}/listings/sync`));
    if (r) {
      setSaved(`Ενημερώθηκαν ${r.count} νομίσματα από το δημόσιο API.`);
      await summary.reload();
    }
  }

  const api = new Set(summary.data?.api_venues ?? []);
  return (
    <Card
      title="Ποια νομίσματα έχει κάθε πλατφόρμα"
      subtitle="Η έρευνα προτείνει μόνο ό,τι μπορείς να αγοράσεις. Χωρίς λίστα, η διαθεσιμότητα δείχνεται ως «άγνωστη» και δεν θεωρείται δεδομένη."
      className="mt-6"
    >
      {act.error && <div className="mb-3"><Alert tone="critical">{act.error}</Alert></div>}
      <Trouble of={summary} />
      {saved && <div className="mb-3"><Alert tone="success">{saved}</Alert></div>}
      <div className="space-y-2">
        {venues.filter((v) => v.enabled || v.is_active).map((v) => {
          const info = summary.data?.venues[v.key];
          return (
            <div key={v.key} className="rounded-lg border border-ink-800 px-3 py-2.5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="text-sm">
                  <span className="font-medium">{v.name}</span>{" "}
                  {info ? (
                    <span className="text-xs text-ink-400">
                      · {count(info.count, "νόμισμα", "νομίσματα")} · {info.source === "api" ? "από την ίδια την πλατφόρμα" : "από εσένα"} · {athens(info.updated_at)}
                    </span>
                  ) : summary.data ? (
                    api.has(v.key) ? <span className="text-xs text-ink-400">· μπαίνει μόνη της στην επόμενη σάρωση</span> : <Badge tone="warn">Άγνωστη λίστα</Badge>
                  ) : null}
                </div>
                {api.has(v.key) ? (
                  <Button variant="ghost" onClick={() => sync(v.key)} disabled={act.busy}>Ενημέρωση τώρα</Button>
                ) : (
                  <Button variant="ghost" onClick={() => (editing === v.key ? setEditing(null) : openEditor(v.key))} disabled={act.busy}>
                    {info ? "Επεξεργασία λίστας" : "Συμπλήρωση λίστας"}
                  </Button>
                )}
              </div>
              {editing === v.key && (
                <div className="mt-3 space-y-2">
                  <p className="text-xs text-ink-400">
                    Γράψε τα σύμβολα που βλέπεις στην εφαρμογή (π.χ. BTC, ETH, SOL), χωρισμένα με κόμμα ή κενό. Η {v.name} δεν
                    δίνει δημόσια λίστα, γι&apos; αυτό τη συμπληρώνεις εσύ.
                  </p>
                  <textarea
                    aria-label={`Σύμβολα νομισμάτων στην πλατφόρμα ${v.name}`}
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                    rows={4}
                    className="w-full rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 font-mono text-sm text-ink-100 focus:border-gold-500 focus:outline-none"
                    placeholder="BTC, ETH, SOL, ADA, XRP, ..."
                  />
                  <div className="flex gap-2">
                    <Button onClick={save} disabled={act.busy}>Αποθήκευση</Button>
                    <Button variant="ghost" onClick={() => setEditing(null)}>Άκυρο</Button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </Card>
  );
}
