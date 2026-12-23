"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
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
      subtitle={it.price_retrieved_at ? `${it.price_stale ? "⚠ Παλιά τιμή, χωρίς ειδοποιήσεις:" : "Τιμή από"} ${athens(it.price_retrieved_at)}` : "Δεν υπάρχει πρόσφατη τιμή"}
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
          <span className="min-w-0 basis-full whitespace-pre-line break-words sm:flex-1 sm:basis-0">{it.note ? `📝 ${it.note}` : <span className="text-ink-500">Χωρίς σημείωση</span>}</span>
          <span className="mr-auto text-ink-400 sm:mr-0">
            {it.alert_below_eur || it.alert_above_eur
              ? `Ειδοποίηση: ${[it.alert_below_eur && `κάτω από ${price(it.alert_below_eur)}`, it.alert_above_eur && `πάνω από ${price(it.alert_above_eur)}`].filter(Boolean).join(" · ")}`
              : "Χωρίς ειδοποίηση τιμής"}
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

/** An alert somebody else prepared (Τζίνι, a coin's page): nothing is saved until the owner says so. */
function ReadyAlert({ coin, name, item, side, value, onDone }: {
  coin: string;
  name: string;
  item: WatchItem | undefined;
  side: "below" | "above";
  value: string;
  onDone: (saved: boolean) => Promise<void>;
}) {
  const act = useAction();
  const [level, setLevel] = useState(toAmountText(value));
  const [added, setAdded] = useState<number>();
  const before = side === "below" ? item?.alert_below_eur : item?.alert_above_eur;

  async function save() {
    if (twoReadings(level)) return act.setError("Διάλεξε ποιον αριθμό εννοείς (κάτω από το κουτί)");
    const v = readAmount(level);
    if (!v || !(Number(v) > 0)) return act.setError("Το επίπεδο πρέπει να είναι θετικός αριθμός, π.χ. 1,25");
    const ok = await act.run(async () => {
      const id = item?.id ?? added ?? (await post<{ id: number }>("/api/watchlist", { coingecko_id: coin })).id;
      setAdded(id); // a second try, after a refused level, does not add it again
      return patch(`/api/watchlist/${id}`, side === "below" ? { alert_below_eur: Number(v) } : { alert_above_eur: Number(v) });
    });
    if (ok !== undefined) await onDone(true);
  }

  return (
    <Card title={`Νέα ειδοποίηση για ${name}`} className="mb-6">
      <div className="flex flex-wrap items-end gap-2">
        <div>
          <Field label={side === "below" ? "Αν πέσει σε ή κάτω από (€)" : "Αν ανέβει σε ή πάνω από (€)"}>
            <Input className="w-40" inputMode="decimal" value={level} onChange={(e) => setLevel(e.target.value)} />
          </Field>
          <NumberChoice value={level} onPick={setLevel} />
        </div>
        <Button onClick={save} disabled={act.busy}>
          Αποθήκευση
        </Button>
        <Button variant="ghost" onClick={() => onDone(false)}>
          Άκυρο
        </Button>
      </div>
      <p className="mt-2 text-xs text-ink-400">
        {item ? "Το παρακολουθείς ήδη." : "Μπαίνει και στη λίστα σου."}
        {before ? ` Αντικαθιστά την ειδοποίηση στα ${price(before)}.` : ""}
      </p>
      {act.error && (
        <div className="mt-2">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}
    </Card>
  );
}

export default function Page() {
  return (
    <Suspense fallback={<div className="flex justify-center py-20"><Spinner /></div>}>
      <WatchlistPage />
    </Suspense>
  );
}

function WatchlistPage() {
  const params = useSearchParams();
  const router = useRouter();
  const [saved, setSaved] = useState(false);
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

  const coin = params.get("coin");
  const side = params.get("below") ? "below" : "above";
  const value = params.get(side);
  const item = data.find((d) => d.coingecko_id === coin);
  const known = item ?? market.data?.assets.find((a) => a.coingecko_id === coin);
  const alerts = data.reduce((n, it) => n + it.alerts.length, 0);
  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Λίστα Παρακολούθησης"
        subtitle="Τα νομίσματα που σε ενδιαφέρουν, με σκορ, σημειώσεις και ειδοποιήσεις τιμής. Οι τιμές ελέγχονται κάθε 5 λεπτά, τα σκορ σε κάθε σάρωση (κάθε 3 ώρες)."
      />
      {coin && value && known && (
        <ReadyAlert
          key={`${coin}${side}${value}`}
          coin={coin}
          name={known.symbol}
          item={item}
          side={side}
          value={value}
          onDone={async (ok) => {
            setSaved(ok);
            router.replace("/watchlist");
            if (ok) await reload();
          }}
        />
      )}
      {saved && !coin && (
        <div className="mb-6">
          <Alert tone="info">Η ειδοποίηση αποθηκεύτηκε. Μόλις η τιμή φτάσει εκεί, θα το μάθεις.</Alert>
        </div>
      )}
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
