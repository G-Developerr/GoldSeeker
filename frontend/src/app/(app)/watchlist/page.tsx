"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useMemo, useState } from "react";
import { StatusBadge, changeTone } from "@/components/market";
import { NumberChoice } from "@/components/number-choice";
import { scoreTone } from "@/components/phase4";
import { LoadFailed, Stale } from "@/components/data-state";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select, Spinner, cx } from "@/components/ui";
import { del, patch, post } from "@/lib/api";
import { athens, change, price } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { readAmount, toAmountText, twoReadings } from "@/lib/numbers";
import type { AssetRow, WatchItem } from "@/lib/types";

function Sparkline({ values }: { values: (number | null)[] }) {
  const pts = values.filter((v): v is number => v !== null);
  if (pts.length < 2) return <span className="text-xs text-ink-500">λίγο ιστορικό</span>;
  const w = 120;
  const h = 28;
  const step = w / (pts.length - 1);
  const d = pts.map((v, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)},${(h - (v / 100) * h).toFixed(1)}`).join(" ");
  return (
    <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-label="Ιστορικό σκορ" className="overflow-visible">
      <path d={d} fill="none" stroke="currentColor" strokeWidth="1.5" className="text-gold-400" />
    </svg>
  );
}

function Row({ it, onChanged }: { it: WatchItem; onChanged: () => void }) {
  const act = useAction();
  const [editing, setEditing] = useState(false);
  const [note, setNote] = useState(it.note ?? "");
  const [below, setBelow] = useState(toAmountText(it.alert_below_eur));
  const [above, setAbove] = useState(toAmountText(it.alert_above_eur));

  // The boxes always open with what is saved now, not with what was left from last time.
  function edit() {
    setNote(it.note ?? "");
    setBelow(toAmountText(it.alert_below_eur));
    setAbove(toAmountText(it.alert_above_eur));
    act.setError(null);
    setEditing(true);
  }

  async function save() {
    if (twoReadings(below) || twoReadings(above)) return act.setError("Διάλεξε ποιον αριθμό εννοείς (κάτω από το κουτί)");
    const b = readAmount(below);
    const a = readAmount(above);
    if (b === undefined || a === undefined) {
      act.setError("Τα επίπεδα ειδοποίησης πρέπει να είναι θετικοί αριθμοί, π.χ. 1,25");
      return;
    }
    const ok = await act.run(() => patch(`/api/watchlist/${it.id}`, { note, alert_below_eur: b === null ? null : Number(b), alert_above_eur: a === null ? null : Number(a) }));
    if (ok !== undefined) {
      setEditing(false);
      onChanged();
    }
  }

  async function remove() {
    if (!window.confirm(`Να βγει το ${it.symbol} από την Παρακολούθηση;${it.note ? " Σβήνεται και η σημείωσή σου." : ""}`)) return;
    const ok = await act.run(() => del(`/api/watchlist/${it.id}`));
    if (ok !== undefined) onChanged();
  }

  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          <Link href={`/asset?id=${encodeURIComponent(it.coingecko_id)}`} className="hover:text-gold-300">
            {it.symbol} <span className="font-normal text-ink-400">· {it.name}</span>
          </Link>
          <StatusBadge s={it.status} />
          {it.stage === "candidate" && <Badge tone="gold">Υποψήφιος</Badge>}
        </span>
      }
      subtitle={it.price_retrieved_at ? `Τιμή από ${athens(it.price_retrieved_at)}` : "Δεν υπάρχει πρόσφατη τιμή"}
      actions={
        <div className="text-right">
          <div className="text-lg font-semibold tabular-nums">{price(it.price_eur)}</div>
          <div className={cx("text-xs tabular-nums", changeTone(it.change_24h_pct))}>24ω {change(it.change_24h_pct)}</div>
        </div>
      }
    >
      {it.alerts.length > 0 && (
        <div className="mb-3 space-y-1">
          {it.alerts.map((a) => (
            <Alert key={a.code} tone={a.code === "invalidated" ? "critical" : "warning"}>
              🔔 {a.label}
            </Alert>
          ))}
        </div>
      )}
      <div className="grid gap-4 text-sm sm:grid-cols-3">
        <div>
          <div className="text-xs text-ink-400">Σκορ</div>
          <div className="mt-1">
            Τεχνικό <span className="tabular-nums text-ink-100">{it.technical_score ?? "—"}</span> · πολλών παραγόντων{" "}
            <span className={cx("tabular-nums", scoreTone(it.composite_score))}>{it.composite_score ?? "—"}</span>
          </div>
          {it.vetoes_el.map((v) => (
            <div key={v} className="mt-1 text-xs text-loss">
              ⛔ {v}
            </div>
          ))}
        </div>
        <div>
          <div className="text-xs text-ink-400">Επίπεδα</div>
          <div className="mt-1 text-xs text-ink-300">
            Στήριξη {price(it.support_eur)} · αντίσταση {price(it.resistance_eur)}
            <br />
            Ακύρωση {price(it.invalidation_eur)}
          </div>
        </div>
        <div>
          <div className="text-xs text-ink-400">Τεχνικό σκορ ανά σάρωση</div>
          <Sparkline values={it.history.map((h) => h.technical_score)} />
        </div>
      </div>
      {!editing && (
        <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-ink-800 pt-3 text-xs text-ink-300">
          <span className="min-w-0 flex-1 whitespace-pre-line">{it.note ? `📝 ${it.note}` : <span className="text-ink-500">Χωρίς σημείωση</span>}</span>
          <span className="text-ink-400">
            Ειδοποίηση: κάτω από {price(it.alert_below_eur)} · πάνω από {price(it.alert_above_eur)}
          </span>
          <Button variant="ghost" className="px-2.5 py-1 text-xs" onClick={edit}>
            Επεξεργασία
          </Button>
          <Button variant="danger" className="px-2.5 py-1 text-xs" onClick={remove} disabled={act.busy}>
            Αφαίρεση
          </Button>
        </div>
      )}
      {editing && (
        <div className="mt-3 grid gap-3 border-t border-ink-800 pt-3 sm:grid-cols-3">
          <Field label="Σημείωση (κρυπτογραφημένη)">
            <Input value={note} maxLength={1000} onChange={(e) => setNote(e.target.value)} />
          </Field>
          <div>
            <Field label="Ειδοποίηση αν πέσει κάτω από (€)">
              <Input inputMode="decimal" value={below} onChange={(e) => setBelow(e.target.value)} />
            </Field>
            <NumberChoice value={below} onPick={setBelow} />
          </div>
          <div>
            <Field label="Ειδοποίηση αν ανέβει πάνω από (€)">
              <Input inputMode="decimal" value={above} onChange={(e) => setAbove(e.target.value)} />
            </Field>
            <NumberChoice value={above} onPick={setAbove} />
          </div>
          <div className="flex gap-2 sm:col-span-3">
            <Button onClick={save} disabled={act.busy}>
              Αποθήκευση
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                act.setError(null);
                setEditing(false);
              }}
            >
              Ακύρωση
            </Button>
          </div>
        </div>
      )}
      {act.error && (
        <div className="mt-2">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}
    </Card>
  );
}

export default function WatchlistPage() {
  const page = useApi<WatchItem[]>("/api/watchlist");
  const { data, loading, reload } = page;
  const market = useApi<{ assets: AssetRow[] }>("/api/market/overview");
  const act = useAction();
  const [pick, setPick] = useState("");
  const [query, setQuery] = useState("");

  const options = useMemo(() => {
    const have = new Set((data ?? []).map((d) => d.coingecko_id));
    const q = query.trim().toLowerCase();
    return (market.data?.assets ?? [])
      .filter((a) => !have.has(a.coingecko_id))
      .filter((a) => !q || a.symbol.toLowerCase().includes(q) || a.name.toLowerCase().includes(q));
  }, [market.data, data, query]);

  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!data) return <LoadFailed of={page} />;

  async function add() {
    const id = pick || options[0]?.coingecko_id;
    if (!id) return;
    const ok = await act.run(() => post("/api/watchlist", { coingecko_id: id }));
    if (ok !== undefined) {
      setPick("");
      setQuery("");
      await reload();
    }
  }

  const alerts = data.reduce((n, it) => n + it.alerts.length, 0);
  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Λίστα Παρακολούθησης"
        subtitle="Τα νομίσματα που σε ενδιαφέρουν, με τα σκορ κάθε σάρωσης, τις σημειώσεις σου και ειδοποιήσεις τιμής. Ενημερώνεται σε κάθε κύκλο έρευνας (κάθε 3 ώρες)."
      />
      <Card title="Πρόσθεση νομίσματος" className="mb-6">
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Αναζήτηση">
            <Input className="w-48" placeholder="π.χ. SOL ή Solana" value={query} onChange={(e) => { setQuery(e.target.value); setPick(""); }} />
          </Field>
          <Field label="Νόμισμα">
            <Select className="w-64" value={pick} onChange={(e) => setPick(e.target.value)}>
              <option value="">{options[0] ? `${options[0].symbol} · ${options[0].name}` : "—"}</option>
              {options.slice(1, 200).map((a) => (
                <option key={a.coingecko_id} value={a.coingecko_id}>
                  {a.symbol} · {a.name}
                </option>
              ))}
            </Select>
          </Field>
          <Button onClick={add} disabled={act.busy || options.length === 0}>
            Πρόσθεση
          </Button>
        </div>
        <p className="mt-2 text-xs text-ink-400">Μπορείς να προσθέσεις και από τη σελίδα κάθε νομίσματος ή από τις Κορυφαίες Ευκαιρίες (☆).</p>
        {market.error && !market.data && (
          <div className="mt-2">
            <Alert tone="warning">Δεν φορτώθηκε η λίστα νομισμάτων: {market.error}</Alert>
          </div>
        )}
        {act.error && (
          <div className="mt-2">
            <Alert tone="critical">{act.error}</Alert>
          </div>
        )}
      </Card>
      {alerts > 0 && (
        <div className="mb-4">
          <Alert tone="warning">🔔 {alerts === 1 ? "1 ειδοποίηση" : `${alerts} ειδοποιήσεις`} στη λίστα σου.</Alert>
        </div>
      )}
      {data.length === 0 && <Alert tone="info">Η λίστα είναι άδεια. Πρόσθεσε ένα νόμισμα για να το παρακολουθείς.</Alert>}
      <div className="space-y-4">
        {data.map((it) => (
          <Row key={it.id} it={it} onChanged={reload} />
        ))}
      </div>
      <Glossary terms={["support", "invalidation", "veto"]} />
    </>
  );
}
