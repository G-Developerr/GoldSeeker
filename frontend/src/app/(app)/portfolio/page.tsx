"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useState } from "react";
import { CourseCard } from "@/components/course";
import { DataState, LoadFailed, Stale } from "@/components/data-state";
import { JournalNudge } from "@/components/journal";
import { NumberChoice } from "@/components/number-choice";
import { RevolutImport } from "@/components/revolut-import";
import { RevolutLinkCard } from "@/components/revolut-link";
import { SaveLink } from "@/components/save-link";
import { Flash, Skeleton } from "@/components/motion";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select, Stat, cx } from "@/components/ui";
import { del, post } from "@/lib/api";
import { athens, athensLocal, athensToIso, money, percent, price, quantity, sign } from "@/lib/format";
import { useAction, useApi, useNow } from "@/lib/hooks";
import { normaliseAmount, readAmount, toAmountText, twoReadings } from "@/lib/numbers";
import type { AssetRow, FundState, PortfolioSummary, PortfolioTx, Venue } from "@/lib/types";

function tone(v: string | null | undefined): "gain" | "loss" | "default" {
  if (v === null || v === undefined) return "default";
  return ({ "1": "gain", "0": "default", "-1": "loss" } as const)[sign(v)];
}

const OTHER = "other";
const BLANK = { quantity: "", price_eur: "", total_eur: "", fee_eur: "", note: "", from_fund: false, exchanged: false };

/** What the boxes say, or the message about the first one that is missing or unclear. */
function readTx(f: { kind: string; by: string; quantity: string; price_eur: string; total_eur: string; fee_eur: string }): { quantity: string; price: string; fee: string; total: number } | string {
  if (twoReadings(f.quantity) || (f.by === "price" && twoReadings(f.price_eur))) return "Διάλεξε ποιον αριθμό εννοείς (κάτω από το κουτί)";
  const quantity = readAmount(f.quantity);
  if (!quantity) return "Γράψε πόσα νομίσματα ήταν, π.χ. 0,05";
  const fee = readAmount(f.fee_eur, true);
  if (fee === null) return "Γράψε τη χρέωση από την απόδειξη. Αν δεν είχε καθόλου, γράψε 0.";
  if (fee === undefined) return "Η χρέωση δεν είναι σωστός αριθμός, π.χ. 0,45";
  if (f.by === "price") {
    const price = readAmount(f.price_eur);
    if (!price) return "Γράψε την τιμή του ενός νομίσματος σε ευρώ";
    return { quantity, price, fee, total: Number(quantity) * Number(price) + (f.kind === "buy" ? 1 : -1) * Number(fee) };
  }
  const total = readAmount(f.total_eur);
  if (!total) return f.kind === "buy" ? "Γράψε πόσα ευρώ έδωσες συνολικά" : "Γράψε πόσα ευρώ πήρες συνολικά";
  const worth = f.kind === "buy" ? Number(total) - Number(fee) : Number(total) + Number(fee);
  if (worth <= 0) return "Η χρέωση είναι μεγαλύτερη από το ποσό";
  // Twelve digits: multiplied back by the quantity it gives the same cents.
  return { quantity, price: normaliseAmount(toAmountText(Number((worth / Number(quantity)).toPrecision(12)))), fee, total: Number(total) };
}

function TxForm({ assets, venues, onSaved }: { assets: AssetRow[]; venues: Venue[]; onSaved: () => void }) {
  const act = useAction();
  const active = venues.find((v) => v.is_active)?.key ?? "";
  const [f, setF] = useState({
    kind: "buy" as "buy" | "sell",
    by: "total" as "total" | "price",
    coin: "",
    symbol: "",
    executed_at: null as string | null, // null = now, until the owner writes another time
    venue_key: null as string | null, // null = not chosen yet: the active venue (it may load later)
    ...BLANK,
  });
  const now = useNow();
  const [done, setDone] = useState<string | null>(null);
  const venue = f.venue_key ?? active;
  const set = (k: keyof typeof f, v: string | boolean) => {
    setDone(null);
    act.setError(null);
    setF((x) => ({ ...x, [k]: v }));
  };
  // A symbol typed by hand that the research knows is that coin; two coins with the same symbol are not guessed.
  const typed = f.symbol.trim().toUpperCase();
  const same = f.coin === OTHER ? assets.filter((a) => a.symbol === typed) : [];
  const asset = f.coin === OTHER ? (same.length === 1 ? same[0] : undefined) : assets.find((a) => a.coingecko_id === f.coin);
  const symbol = asset?.symbol ?? (f.coin === OTHER ? typed : "");
  const read = readTx(f);
  const sentence = (r: { quantity: string; price: string; fee: string; total: number }) =>
    `${f.kind === "buy" ? "Αγορά" : "Πώληση"} ${quantity(r.quantity)} ${symbol} προς ${price(r.price)} το ένα, ${f.kind === "buy" ? "έδωσες" : "πήρες"} ${money(r.total)}, με χρέωση ${money(r.fee)} μέσα`;

  async function save() {
    setDone(null);
    if (!symbol) return act.setError(f.coin === OTHER ? "Γράψε το σύμβολο του νομίσματος" : "Διάλεξε νόμισμα");
    if (same.length > 1) return act.setError(`Υπάρχουν ${same.length} νομίσματα με το σύμβολο ${typed}: διάλεξε το σωστό από τη λίστα`);
    if (typeof read === "string") return act.setError(read);
    const executedAt = f.executed_at === null ? new Date().toISOString() : athensToIso(f.executed_at);
    if (!executedAt) return act.setError("Συμπλήρωσε ημερομηνία και ώρα");
    const ok = await act.run(() =>
      post("/api/portfolio/transactions", {
        kind: f.kind,
        symbol,
        coingecko_id: asset?.coingecko_id ?? null,
        venue_key: venue || null,
        quantity: read.quantity,
        price_eur: read.price,
        fee_eur: read.fee,
        executed_at: executedAt,
        note: f.note || null,
        from_fund: f.kind === "buy" && f.from_fund,
        exchanged: f.kind === "buy" && f.exchanged,
      }),
    );
    if (ok !== undefined) {
      setDone(`Καταχωρίστηκε: ${sentence(read)}.`);
      setF((x) => ({ ...x, ...BLANK }));
      onSaved();
    }
  }

  return (
    <Card title="Καταχώριση αγοράς ή πώλησης" subtitle="Γράψε ό,τι έκανες στην πλατφόρμα σου. Το GoldSeeker δεν αγοράζει και δεν πουλάει ποτέ μόνο του.">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Κίνηση">
          <Select value={f.kind} onChange={(e) => set("kind", e.target.value)}>
            <option value="buy">Αγορά</option>
            <option value="sell">Πώληση</option>
          </Select>
        </Field>
        <Field label="Νόμισμα">
          <Select value={f.coin} onChange={(e) => set("coin", e.target.value)}>
            <option value="">Διάλεξε νόμισμα</option>
            {assets.map((a) => (
              <option key={a.coingecko_id} value={a.coingecko_id}>
                {a.symbol} · {a.name}
              </option>
            ))}
            <option value={OTHER}>Άλλο (γράψε σύμβολο)</option>
          </Select>
        </Field>
        {f.coin === OTHER && (
          <Field label="Σύμβολο" hint={asset ? `Βρέθηκε στην έρευνα: ${asset.name}` : "Αν δεν το ξέρει η έρευνα, η τρέχουσα τιμή του θα είναι άγνωστη."}>
            <Input value={f.symbol} maxLength={24} onChange={(e) => set("symbol", e.target.value)} />
          </Field>
        )}
        <div>
          <Field label="Πόσα νομίσματα">
            <Input inputMode="decimal" placeholder="π.χ. 0,05" value={f.quantity} onChange={(e) => set("quantity", e.target.value)} />
          </Field>
          <NumberChoice value={f.quantity} onPick={(v) => set("quantity", v)} />
        </div>
        <Field label="Ξέρω">
          <Select value={f.by} onChange={(e) => set("by", e.target.value)}>
            <option value="total">το συνολικό ποσό</option>
            <option value="price">την τιμή του ενός</option>
          </Select>
        </Field>
        {f.by === "total" ? (
          <Field label={f.kind === "buy" ? "Πόσα € έδωσες συνολικά" : "Πόσα € πήρες συνολικά"} hint={f.kind === "buy" ? "Μαζί με τη χρέωση" : "Αφού κρατήθηκε η χρέωση"}>
            <Input inputMode="decimal" value={f.total_eur} onChange={(e) => set("total_eur", e.target.value)} />
          </Field>
        ) : (
          <div>
            <Field label="Τιμή του ενός (€)">
              <Input inputMode="decimal" value={f.price_eur} onChange={(e) => set("price_eur", e.target.value)} />
            </Field>
            <NumberChoice value={f.price_eur} onPick={(v) => set("price_eur", v)} />
          </div>
        )}
        <Field label="Χρέωση (€)" hint="Από την απόδειξη. Αν δεν είχε, γράψε 0.">
          <Input inputMode="decimal" value={f.fee_eur} onChange={(e) => set("fee_eur", e.target.value)} />
        </Field>
        <Field label="Ημερομηνία και ώρα (Ελλάδας)" hint={f.executed_at === null ? "Τώρα. Άλλαξέ την αν έγινε νωρίτερα." : undefined}>
          <Input type="datetime-local" value={f.executed_at ?? athensLocal(now)} onChange={(e) => set("executed_at", e.target.value)} />
        </Field>
        <Field label="Πλατφόρμα">
          <Select value={venue} onChange={(e) => set("venue_key", e.target.value)}>
            <option value="">—</option>
            {venues.map((v) => (
              <option key={v.key} value={v.key}>
                {v.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Σημείωση (προαιρετικό)">
          <Input value={f.note} maxLength={300} onChange={(e) => set("note", e.target.value)} />
        </Field>
        {f.kind === "buy" && (
          <div className="space-y-2 self-end pb-2 text-sm text-ink-300">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={f.from_fund} disabled={f.exchanged} onChange={(e) => set("from_fund", e.target.checked)} />
              Από το Ταμείο Ευκαιριών (με έγκρισή σου)
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={f.exchanged} disabled={f.from_fund} onChange={(e) => set("exchanged", e.target.checked)} />
              Το πλήρωσα με άλλο νόμισμα
            </label>
          </div>
        )}
      </div>
      {f.kind === "buy" && f.exchanged && (
        <p className="mt-3 text-sm text-ink-300">Γράψε πρώτα την πώληση του νομίσματος που έδωσες, με την ίδια ημερομηνία και ώρα. Μετά αυτή την αγορά, με την αξία της σε ευρώ εκείνη τη στιγμή.</p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button onClick={save} disabled={act.busy}>
          Καταχώριση
        </Button>
        {symbol && typeof read !== "string" && <span className="text-sm text-ink-200">{sentence(read)}.</span>}
      </div>
      {done && (
        <div className="mt-3">
          <Alert tone="success">{done}</Alert>
        </div>
      )}
      {act.error && (
        <div className="mt-3">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}
    </Card>
  );
}

function FundCard({ fund, onChanged }: { fund: FundState; onChanged: () => void }) {
  const act = useAction();
  const [symbol, setSymbol] = useState("");
  const [amount, setAmount] = useState("");
  async function approve() {
    const ok = await act.run(() => post("/api/portfolio/fund/approvals", { symbol: symbol.trim().toUpperCase(), amount_eur: normaliseAmount(amount) }));
    if (ok !== undefined) {
      setSymbol("");
      setAmount("");
      onChanged();
    }
  }
  async function revoke(id: number) {
    const ok = await act.run(() => del(`/api/portfolio/fund/approvals/${id}`));
    if (ok !== undefined) onChanged();
  }
  return (
    <Card
      title="Ταμείο Ευκαιριών"
      subtitle="Ό,τι δεν χρησιμοποίησες από τον μηνιαίο προϋπολογισμό σε προηγούμενους μήνες. Ανεβάζει μόνο το ποσό μίας αγοράς, ποτέ τα όρια ρίσκου."
    >
      {fund.frozen && (
        <div className="mb-3">
          <Alert tone="info">Παγωμένο: πραγματικά χρήματα δεν επιτρέπονται τώρα (π.χ. συμπληρώνεται το αποθεματικό).</Alert>
        </div>
      )}
      <div className="grid gap-3 grid-cols-2 sm:grid-cols-4">
        <Stat label="Διαθέσιμο" value={money(fund.balance_eur)} tone="gold" hint={`Ανώτατο όριο ${money(fund.hard_cap_eur)} (3 μήνες)`} />
        <Stat label="Μάζεψε" value={money(fund.accrued_eur)} hint="Αχρησιμοποίητος προϋπολογισμός" />
        <Stat label="Χρησιμοποιήθηκε" value={money(fund.used_eur)} />
        <Stat label="Μέγιστο ανά έγκριση" value={money(fund.max_single_use_eur)} hint={`Δεσμευμένα ${money(fund.reserved_eur)}`} />
      </div>
      {fund.approvals.length > 0 && (
        <ul className="mt-4 space-y-2 text-sm">
          {fund.approvals.map((a) => (
            <li key={a.id} className="flex flex-wrap items-center gap-3">
              <Badge tone="gold">{a.symbol}</Badge>
              <span>{money(a.amount_eur)}</span>
              <span className="text-xs text-ink-400">ισχύει έως {athens(a.expires_at)}</span>
              <Button variant="danger" className="px-2 py-0.5 text-xs" onClick={() => revoke(a.id)} disabled={act.busy}>
                Ανάκληση
              </Button>
            </li>
          ))}
        </ul>
      )}
      {!fund.frozen && Number(fund.max_single_use_eur) > 0 && (
        <div className="mt-4 flex flex-wrap items-end gap-2 border-t border-ink-800 pt-3">
          <Field label="Νόμισμα">
            <Input className="w-28" value={symbol} maxLength={24} onChange={(e) => setSymbol(e.target.value)} placeholder="π.χ. BTC" />
          </Field>
          <Field label="Ποσό (€)">
            <Input className="w-28" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value)} />
          </Field>
          <Button onClick={approve} disabled={act.busy || !symbol || !amount}>
            Εγκρίνω (μία χρήση, 7 ημέρες)
          </Button>
        </div>
      )}
      {act.error && (
        <div className="mt-3">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}
    </Card>
  );
}

/** How far the price is from giving back what the coin cost, with the fee of the sale counted. */
function Even({ h }: { h: PortfolioSummary["holdings"][number] }) {
  if (h.break_even_eur === null) return null;
  return <span className="shrink-0" title={`Στα ίσα με τιμή ${price(h.break_even_eur)}, με τη χρέωση πώλησης μέσα`}>{h.to_even_pct === null ? `Στα ίσα ${price(h.break_even_eur)}` : h.to_even_pct <= 0 ? "Πάνω από τα ίσα" : `Θέλει ${percent(h.to_even_pct)} για τα ίσα`}</span>;
}

/** On a phone the seven columns do not fit: the same figures, one coin after the other. */
function HoldingCards({ holdings }: { holdings: PortfolioSummary["holdings"] }) {
  return (
    <ul className="divide-y divide-ink-800 sm:hidden">
      {holdings.map((h) => {
        const t = tone(h.unrealized_eur);
        const body = (
          <>
            <div className="flex items-baseline justify-between gap-3">
              <span className="font-medium text-ink-100">
                {h.symbol}
                <span className="ml-2 text-xs font-normal text-ink-400">{h.weight_pct === undefined || h.weight_pct === null ? "" : percent(h.weight_pct)}</span>
              </span>
              <span className="tabular-nums text-ink-100">{money(h.value_eur)}</span>
            </div>
            <div className="mt-0.5 flex items-baseline justify-between gap-3 text-xs text-ink-400">
              <span className="min-w-0 tabular-nums">
                {quantity(h.quantity)} × <span className={h.price_stale ? "text-warn" : undefined}>{price(h.price_eur)}{h.price_stale && " ⚠"}</span>
              </span>
              <span className={cx("shrink-0 tabular-nums", t === "gain" ? "text-gain" : t === "loss" ? "text-loss" : "")}>
                {money(h.unrealized_eur)} {h.unrealized_pct !== null && `(${percent(h.unrealized_pct)})`}
              </span>
            </div>
            <div className="mt-0.5 flex items-baseline justify-between gap-3 text-xs tabular-nums text-ink-400">
              <span>Μέσο κόστος {price(h.avg_cost_eur)}</span>
              <Even h={h} />
            </div>
          </>
        );
        return (
          <li key={h.symbol}>
            {h.coingecko_id ? (
              <Link href={`/asset?id=${encodeURIComponent(h.coingecko_id)}`} className="block py-3 active:bg-ink-850">
                {body}
              </Link>
            ) : (
              <div className="py-3">{body}</div>
            )}
            <Link href={`/check?sell=${encodeURIComponent(h.symbol)}`} className="-mt-1 mb-2 inline-block py-1.5 text-xs text-gold-300 hover:underline">Αν το πουλήσεις →</Link>
          </li>
        );
      })}
    </ul>
  );
}

export default function PortfolioPage() {
  const sum = useApi<PortfolioSummary>("/api/portfolio");
  const txs = useApi<PortfolioTx[]>("/api/portfolio/transactions");
  const fund = useApi<FundState | null>("/api/portfolio/fund");
  const market = useApi<{ assets: AssetRow[] }>("/api/market/overview");
  const venues = useApi<{ venues: Venue[] }>("/api/venues");
  const act = useAction();

  if (sum.loading && !sum.data) return <Skeleton />;
  if (!sum.data) return <LoadFailed of={sum} />;
  const s = sum.data;

  async function refreshAll() {
    await Promise.all([sum.reload(), txs.reload(), fund.reload()]);
  }
  async function remove(t: PortfolioTx) {
    const what = `${t.kind === "buy" ? "αγορά" : "πώληση"} ${quantity(t.quantity)} ${t.symbol} στις ${athens(t.executed_at)}`;
    if (!window.confirm(`Διαγραφή: ${what}; Αλλάζουν τα κέρδη και η ετήσια κατάσταση, και δεν αναιρείται.`)) return;
    const ok = await act.run(() => del(`/api/portfolio/transactions/${t.id}`));
    if (ok !== undefined) await refreshAll();
  }

  const assets = [...(market.data?.assets ?? [])].sort((a, b) => a.symbol.localeCompare(b.symbol));
  return (
    <>
      <Stale of={sum} />
      <PageHeader
        title="Χαρτοφυλάκιο"
        subtitle="Τι έχεις, με τι κόστος και πόσο αξίζει, μετά τις χρεώσεις. Τα ποσά αποθηκεύονται κρυπτογραφημένα και δεν στέλνονται ποτέ σε AI."
        actions={
          <span className="flex flex-wrap gap-x-4 text-sm">
            <Link href="/check" className="text-gold-300 hover:underline pointer-coarse:py-1.5">Πριν αγοράσεις →</Link>
            <Link href="/check?sell=" className="text-gold-300 hover:underline pointer-coarse:py-1.5">Πριν πουλήσεις →</Link>
            <Link href="/pnl" className="text-gold-300 hover:underline pointer-coarse:py-1.5">Κέρδη / Ζημιές →</Link>
          </span>
        }
      />
      <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Τρέχουσα αξία" value={money(s.totals.value_eur)} hint={s.totals.value_eur === null ? "Λείπει τιμή για κάποιο νόμισμα" : "Οι τιμές ανανεώνονται κάθε 5 λεπτά"} />
        <Stat label="Κόστος ανοιχτών θέσεων" value={money(s.totals.cost_eur)} hint="Με τις χρεώσεις αγοράς" />
        <Stat label="Μη πραγματοποιημένο" value={money(s.totals.unrealized_eur)} tone={tone(s.totals.unrealized_eur)} hint="Μετά τη χρέωση πώλησης, με εντολή limit όπου υπάρχει" />
        <Stat
          label="Πτώση από την κορυφή"
          value={s.drawdown.pct === null ? "—" : percent(s.drawdown.pct)}
          tone={s.drawdown.pct && s.drawdown.pct > 5 ? "warn" : "default"}
          hint={s.drawdown.known ? "Από όσα έβαλες ή από το καλύτερο σημείο" : "Άγνωστη: λείπει ή είναι παλιά κάποια τιμή"}
        />
      </div>

      <CourseCard holdings={s.holdings} refresh={txs.data?.length ? `${txs.data.length}-${txs.data[0].id}` : null} />

      <JournalNudge source="real" refresh={(txs.data ?? []).map((t) => t.id).join()} />

      <Card title="Θέσεις" className="mb-6">
        {s.holdings.length === 0 ? (
          <p className="text-sm text-ink-400">Δεν έχεις καταχωρίσει ακόμα αγορές.</p>
        ) : (
          <>
            <HoldingCards holdings={s.holdings} />
            <div className="hidden overflow-x-auto sm:block">
              <table className="w-full text-sm">
                <thead className="text-xs text-ink-400">
                  <tr className="text-left">
                    <th className="py-1.5 pr-3 font-medium">Νόμισμα</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Ποσότητα</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Μέσο κόστος</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Τιμή</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Αξία</th>
                    <th className="py-1.5 pr-3 text-right font-medium">Μη πραγματοπ.</th>
                    <th className="py-1.5 text-right font-medium">Βάρος</th>
                  </tr>
                </thead>
                <tbody>
                  {s.holdings.map((h) => (
                    <tr key={h.symbol} className="border-t border-ink-800">
                      <td className="py-1.5 pr-3 font-medium">
                        {h.coingecko_id ? (
                          <Link href={`/asset?id=${encodeURIComponent(h.coingecko_id)}`} className="hover:text-gold-300">
                            {h.symbol}
                          </Link>
                        ) : (
                          h.symbol
                        )}
                        <Link href={`/check?sell=${encodeURIComponent(h.symbol)}`} className="block text-[11px] font-normal text-gold-300 hover:underline pointer-coarse:py-2">Αν το πουλήσεις →</Link>
                      </td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{quantity(h.quantity)}</td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{price(h.avg_cost_eur)}</td>
                      <td className={cx("py-1.5 pr-3 text-right tabular-nums", h.price_stale && "text-warn")} title={h.price_retrieved_at ? `Τιμή από ${athens(h.price_retrieved_at)}` : "Άγνωστη τιμή"}>
                        <Flash value={h.price_eur}>{price(h.price_eur)}</Flash>
                        {h.price_stale && " ⚠"}
                      </td>
                      <td className="py-1.5 pr-3 text-right tabular-nums">{money(h.value_eur)}</td>
                      <td className={cx("py-1.5 pr-3 text-right tabular-nums", tone(h.unrealized_eur) === "gain" ? "text-gain" : tone(h.unrealized_eur) === "loss" ? "text-loss" : "")}>
                        {money(h.unrealized_eur)} {h.unrealized_pct !== null && <span className="text-xs">({percent(h.unrealized_pct)})</span>}
                        <span className="block text-[11px] text-ink-400"><Even h={h} /></span>
                      </td>
                      <td className="py-1.5 text-right tabular-nums">{h.weight_pct === undefined || h.weight_pct === null ? "—" : percent(h.weight_pct)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="mt-2 text-xs text-ink-400">⚠ = τιμή παλαιότερη από 6 ώρες. Όσο η εφαρμογή δουλεύει, οι τιμές ελέγχονται κάθε 5 λεπτά. Όσα νομίσματα δεν έχει το Binance ανανεώνονται σε κάθε σάρωση.</p>
          </>
        )}
      </Card>

      {market.error && !market.data && (
        <div className="mb-4">
          <Alert tone="warning">Δεν φορτώθηκε η λίστα νομισμάτων, γράψε το σύμβολο με το χέρι: {market.error}</Alert>
        </div>
      )}
      <div className="mb-6">
        <TxForm assets={assets} venues={(venues.data?.venues ?? []).filter((v) => v.enabled)} onSaved={refreshAll} />
      </div>

      <div className="mb-6">
        <RevolutLinkCard onSaved={refreshAll} />
      </div>

      <div className="mb-6">
        <RevolutImport onSaved={refreshAll} />
      </div>

      <div className="mb-6">
        {fund.data ? (
          <FundCard fund={fund.data} onChanged={refreshAll} />
        ) : (
          <Card title="Ταμείο Ευκαιριών">
            <DataState
              of={fund}
              empty={
                <p className="text-sm text-ink-300">
                  Χρειάζεται εγκεκριμένο <Link href="/finance" className="underline">Οικονομικό Προφίλ</Link>.
                </p>
              }
            >
              {() => null}
            </DataState>
          </Card>
        )}
      </div>

      <Card
        title="Κινήσεις"
        actions={
          <div className="flex flex-wrap justify-end gap-x-4 gap-y-1 text-xs text-gold-300">
            <Link href="/statement" className="hover:underline">Ετήσια κατάσταση</Link>
            <SaveLink href="/api/portfolio/export.csv" className="hover:underline">Εξαγωγή CSV</SaveLink>
          </div>
        }
      >
        {act.error && (
          <div className="mb-3">
            <Alert tone="critical">{act.error}</Alert>
          </div>
        )}
        <DataState of={txs} isEmpty={(rows) => rows.length === 0} empty={<p className="text-sm text-ink-400">Καμία κίνηση.</p>}>
          {(rows) => (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-ink-400">
                <tr className="text-left">
                  <th className="py-1.5 pr-3 font-medium">Ημερομηνία</th>
                  <th className="py-1.5 pr-3 font-medium">Κίνηση</th>
                  <th className="py-1.5 pr-3 text-right font-medium">Ποσότητα</th>
                  <th className="py-1.5 pr-3 text-right font-medium">Τιμή</th>
                  <th className="py-1.5 pr-3 text-right font-medium">Χρέωση</th>
                  <th className="py-1.5 pr-3 text-right font-medium">Σύνολο</th>
                  <th className="py-1.5" />
                </tr>
              </thead>
              <tbody>
                {rows.map((t) => (
                  <tr key={t.id} className="border-t border-ink-800">
                    <td className="py-1.5 pr-3 text-ink-300">{athens(t.executed_at)}</td>
                    <td className="py-1.5 pr-3">
                      <Badge tone={t.kind === "buy" ? "gain" : "warn"}>{t.kind === "buy" ? "Αγορά" : "Πώληση"}</Badge> <span className="font-medium">{t.symbol}</span>
                      {t.from_fund && <span className="ml-1 text-xs text-gold-300">· Ταμείο</span>}
                      {t.exchanged && <span className="ml-1 text-xs text-ink-400">· Ανταλλαγή</span>}
                      {t.note && <div className="text-xs text-ink-400">{t.note}</div>}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{quantity(t.quantity)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{price(t.price_eur)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{money(t.fee_eur)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{money(t.total_eur)}</td>
                    <td className="py-1.5 text-right">
                      <Button variant="danger" className="px-2 py-0.5 text-xs" onClick={() => remove(t)} disabled={act.busy}>
                        Διαγραφή
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          )}
        </DataState>
      </Card>
      <Glossary terms={["drawdown", "spread"]} />
    </>
  );
}
