"use client";

import Link from "next/link";
import { useState } from "react";
import { DataState } from "@/components/data-state";
import { JournalNudge } from "@/components/journal";
import { RevolutImport } from "@/components/revolut-import";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select, Spinner, Stat, cx } from "@/components/ui";
import { del, post } from "@/lib/api";
import { athens, athensLocal, athensToIso, money, percent, price, quantity } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { normaliseAmount } from "@/lib/numbers";
import type { AssetRow, FundState, PortfolioSummary, PortfolioTx, Venue } from "@/lib/types";

function tone(v: string | null | undefined): "gain" | "loss" | "default" {
  if (v === null || v === undefined) return "default";
  const n = Number(v);
  return n > 0 ? "gain" : n < 0 ? "loss" : "default";
}

function TxForm({ assets, venues, onSaved }: { assets: AssetRow[]; venues: Venue[]; onSaved: () => void }) {
  const act = useAction();
  const active = venues.find((v) => v.is_active)?.key ?? "";
  const [f, setF] = useState({
    kind: "buy" as "buy" | "sell",
    coingecko_id: "",
    symbol: "",
    quantity: "",
    price_eur: "",
    fee_eur: "0",
    executed_at: athensLocal(new Date()), // always Greek time, whatever the device is set to
    venue_key: null as string | null, // null = not chosen yet: the active venue (it may load later)
    note: "",
    from_fund: false,
  });
  const venue = f.venue_key ?? active;
  const set = (k: keyof typeof f, v: string | boolean) => setF((x) => ({ ...x, [k]: v }));

  async function save() {
    const asset = assets.find((a) => a.coingecko_id === f.coingecko_id);
    const symbol = asset?.symbol ?? f.symbol.trim().toUpperCase();
    if (!symbol) {
      act.setError("Διάλεξε νόμισμα ή γράψε το σύμβολό του");
      return;
    }
    const executedAt = athensToIso(f.executed_at);
    if (!executedAt) {
      act.setError("Συμπλήρωσε ημερομηνία και ώρα");
      return;
    }
    const ok = await act.run(() =>
      post("/api/portfolio/transactions", {
        kind: f.kind,
        symbol,
        coingecko_id: asset?.coingecko_id ?? null,
        venue_key: venue || null,
        quantity: normaliseAmount(f.quantity),
        price_eur: normaliseAmount(f.price_eur),
        fee_eur: normaliseAmount(f.fee_eur || "0"),
        executed_at: executedAt,
        note: f.note || null,
        from_fund: f.kind === "buy" && f.from_fund,
      }),
    );
    if (ok !== undefined) {
      setF((x) => ({ ...x, quantity: "", price_eur: "", fee_eur: "0", note: "", from_fund: false }));
      onSaved();
    }
  }

  const total = Number(normaliseAmount(f.quantity)) * Number(normaliseAmount(f.price_eur));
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
          <Select value={f.coingecko_id} onChange={(e) => set("coingecko_id", e.target.value)}>
            <option value="">Άλλο (γράψε σύμβολο)</option>
            {assets.map((a) => (
              <option key={a.coingecko_id} value={a.coingecko_id}>
                {a.symbol} · {a.name}
              </option>
            ))}
          </Select>
        </Field>
        {!f.coingecko_id && (
          <Field label="Σύμβολο" hint="Χωρίς σύνδεση με την έρευνα δεν θα ξέρουμε την τρέχουσα τιμή.">
            <Input value={f.symbol} maxLength={24} onChange={(e) => set("symbol", e.target.value)} />
          </Field>
        )}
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
        <Field label="Ποσότητα">
          <Input inputMode="decimal" value={f.quantity} onChange={(e) => set("quantity", e.target.value)} />
        </Field>
        <Field label="Τιμή ανά μονάδα (€)">
          <Input inputMode="decimal" value={f.price_eur} onChange={(e) => set("price_eur", e.target.value)} />
        </Field>
        <Field label="Χρέωση (€)" hint="Όπως τη δείχνει η πλατφόρμα στην απόδειξη.">
          <Input inputMode="decimal" value={f.fee_eur} onChange={(e) => set("fee_eur", e.target.value)} />
        </Field>
        <Field label="Ημερομηνία και ώρα (Ελλάδας)">
          <Input type="datetime-local" value={f.executed_at} onChange={(e) => set("executed_at", e.target.value)} />
        </Field>
        <Field label="Σημείωση">
          <Input value={f.note} maxLength={300} onChange={(e) => set("note", e.target.value)} />
        </Field>
        {f.kind === "buy" && (
          <label className="flex items-center gap-2 self-end pb-2 text-sm text-ink-300">
            <input type="checkbox" checked={f.from_fund} onChange={(e) => set("from_fund", e.target.checked)} />
            Από το Ταμείο Ευκαιριών (με έγκρισή σου)
          </label>
        )}
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <Button onClick={save} disabled={act.busy}>
          Καταχώριση
        </Button>
        {Number.isFinite(total) && total > 0 && <span className="text-xs text-ink-400">Αξία χωρίς χρέωση: {money(total)}</span>}
      </div>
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
      <div className="grid gap-3 sm:grid-cols-4">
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

export default function PortfolioPage() {
  const sum = useApi<PortfolioSummary>("/api/portfolio");
  const txs = useApi<PortfolioTx[]>("/api/portfolio/transactions");
  const fund = useApi<FundState | null>("/api/portfolio/fund");
  const market = useApi<{ assets: AssetRow[] }>("/api/market/overview");
  const venues = useApi<{ venues: Venue[] }>("/api/venues");
  const act = useAction();

  if (sum.loading && !sum.data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (sum.error || !sum.data) return <Alert tone="critical">{sum.error}</Alert>;
  const s = sum.data;

  async function refreshAll() {
    await Promise.all([sum.reload(), txs.reload(), fund.reload()]);
  }
  async function remove(id: number) {
    const ok = await act.run(() => del(`/api/portfolio/transactions/${id}`));
    if (ok !== undefined) await refreshAll();
  }

  const assets = [...(market.data?.assets ?? [])].sort((a, b) => a.symbol.localeCompare(b.symbol));
  return (
    <>
      <PageHeader
        title="Χαρτοφυλάκιο"
        subtitle="Τι έχεις, με τι κόστος και πόσο αξίζει, μετά τις χρεώσεις. Τα ποσά αποθηκεύονται κρυπτογραφημένα και δεν στέλνονται ποτέ σε AI."
        actions={
          <Link href="/pnl" className="text-sm text-gold-300 hover:underline">
            Κέρδη / Ζημιές →
          </Link>
        }
      />
      <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Τρέχουσα αξία" value={money(s.totals.value_eur)} hint={s.totals.value_eur === null ? "Λείπει τιμή για κάποιο νόμισμα" : "Από τις τιμές της τελευταίας σάρωσης"} />
        <Stat label="Κόστος ανοιχτών θέσεων" value={money(s.totals.cost_eur)} hint="Με τις χρεώσεις αγοράς" />
        <Stat label="Μη πραγματοποιημένο" value={money(s.totals.unrealized_eur)} tone={tone(s.totals.unrealized_eur)} hint="Μετά την εκτιμώμενη χρέωση πώλησης" />
        <Stat
          label="Πτώση από την κορυφή"
          value={s.drawdown.pct === null ? "—" : percent(s.drawdown.pct)}
          tone={s.drawdown.pct && s.drawdown.pct > 5 ? "warn" : "default"}
          hint={s.drawdown.known ? "Από όσα έβαλες ή από το καλύτερο σημείο" : "Άγνωστη: λείπει ή είναι παλιά κάποια τιμή"}
        />
      </div>

      <JournalNudge source="real" refresh={(txs.data ?? []).map((t) => t.id).join()} />

      <Card title="Θέσεις" className="mb-6">
        {s.holdings.length === 0 ? (
          <p className="text-sm text-ink-400">Δεν έχεις καταχωρίσει ακόμα αγορές.</p>
        ) : (
          <div className="overflow-x-auto">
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
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{quantity(h.quantity)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{price(h.avg_cost_eur)}</td>
                    <td className={cx("py-1.5 pr-3 text-right tabular-nums", h.price_stale && "text-warn")} title={h.price_retrieved_at ? `Τιμή από ${athens(h.price_retrieved_at)}` : "Άγνωστη τιμή"}>
                      {price(h.price_eur)}
                      {h.price_stale && " ⚠"}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{money(h.value_eur)}</td>
                    <td className={cx("py-1.5 pr-3 text-right tabular-nums", tone(h.unrealized_eur) === "gain" ? "text-gain" : tone(h.unrealized_eur) === "loss" ? "text-loss" : "")}>
                      {money(h.unrealized_eur)} {h.unrealized_pct !== null && <span className="text-xs">({percent(h.unrealized_pct)})</span>}
                    </td>
                    <td className="py-1.5 text-right tabular-nums">{h.weight_pct === undefined || h.weight_pct === null ? "—" : percent(h.weight_pct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-ink-400">⚠ = τιμή παλαιότερη από 6 ώρες. Οι τιμές έρχονται από τις σαρώσεις, δεν είναι ζωντανές.</p>
          </div>
        )}
      </Card>

      <div className="mb-6">
        <TxForm assets={assets} venues={(venues.data?.venues ?? []).filter((v) => v.enabled)} onSaved={refreshAll} />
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
            <a href="/api/portfolio/export.csv" className="hover:underline">Εξαγωγή CSV</a>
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
                      {t.note && <div className="text-xs text-ink-400">{t.note}</div>}
                    </td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{quantity(t.quantity)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{price(t.price_eur)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{money(t.fee_eur)}</td>
                    <td className="py-1.5 pr-3 text-right tabular-nums">{money(t.total_eur)}</td>
                    <td className="py-1.5 text-right">
                      <Button variant="danger" className="px-2 py-0.5 text-xs" onClick={() => remove(t.id)} disabled={act.busy}>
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
    </>
  );
}
