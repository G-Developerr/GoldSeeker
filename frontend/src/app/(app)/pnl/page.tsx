"use client";

import Link from "next/link";
import { BenchmarkCard } from "@/components/benchmark";
import { LoadFailed, Stale } from "@/components/data-state";
import { signTone } from "@/components/learning";
import { SaveLink } from "@/components/save-link";
import { Card, PageHeader, ProgressBar, Spinner, Stat, cx } from "@/components/ui";
import { athens, money, percent, quantity, sign } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { PortfolioSummary, RiskOverview } from "@/lib/types";

const MONTHS = ["Ιαν", "Φεβ", "Μαρ", "Απρ", "Μάι", "Ιουν", "Ιουλ", "Αύγ", "Σεπ", "Οκτ", "Νοε", "Δεκ"];
const monthLabel = (k: string) => {
  const [y, m] = k.split("-");
  return `${MONTHS[Number(m) - 1]} ${y}`;
};
const tone = (v: string | null) => ({ "1": "gain", "0": "default", "-1": "loss" } as const)[sign(v)];

export default function PnlPage() {
  const page = useApi<PortfolioSummary>("/api/portfolio");
  const { data, loading } = page;
  const risk = useApi<RiskOverview>("/api/risk");

  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!data) return <LoadFailed of={page} />;

  const lossCheck = risk.data?.checks.find((c) => c.code === "monthly_loss");
  const maxAbs = Math.max(1, ...data.realized_by_month.map((m) => Math.abs(Number(m.pnl_eur))));
  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Κέρδη / Ζημιές"
        subtitle="Πάντα μετά τις χρεώσεις, με τη μέθοδο του μέσου κόστους. Από τις κινήσεις που καταχωρίζεις στο Χαρτοφυλάκιο."
        actions={
          <SaveLink href="/api/portfolio/export.csv" className="text-sm text-gold-300 hover:underline">
            Εξαγωγή CSV (για φορολογικά)
          </SaveLink>
        }
      />
      <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Πραγματοποιημένα (σύνολο)" value={money(data.totals.realized_eur)} tone={tone(data.totals.realized_eur)} />
        <Stat label="Μη πραγματοποιημένα" value={money(data.totals.unrealized_eur)} tone={tone(data.totals.unrealized_eur)} hint={data.totals.unrealized_eur === null ? "Λείπει τιμή ή χρέωση πώλησης" : "Αν πουλούσες τώρα, μετά τη χρέωση"} />
        <Stat label="Αυτόν τον μήνα" value={money(data.month.realized_eur)} tone={tone(data.month.realized_eur)} hint={monthLabel(data.month.key)} />
        <Stat label="Συνολικά έβαλες / πήρες" value={`${money(data.totals.invested_eur)}`} hint={`Πήρες πίσω ${money(data.totals.received_eur)}`} />
      </div>

      {lossCheck && lossCheck.limit !== null && (
        <Card title="Μηνιαίο όριο ζημιάς" className="mb-6">
          <div className="mb-2 flex justify-between text-sm">
            <span>Ζημιές μήνα {money(lossCheck.used)}</span>
            <span className="text-ink-400">όριο {money(lossCheck.limit)}</span>
          </div>
          <ProgressBar value={lossCheck.used ?? 0} max={lossCheck.limit} label={lossCheck.label} />
          <p className="mt-2 text-xs text-ink-400">{lossCheck.text}</p>
        </Card>
      )}

      <BenchmarkCard kind="portfolio" />

      <div className="mb-6 grid gap-6 lg:grid-cols-2">
        <Card title="Ανά μήνα">
          {data.realized_by_month.length === 0 ? (
            <p className="text-sm text-ink-400">Δεν υπάρχουν πωλήσεις ακόμα.</p>
          ) : (
            <ul className="space-y-2 text-sm">
              {data.realized_by_month.map((m) => {
                const v = Number(m.pnl_eur);
                return (
                  <li key={m.month}>
                    <div className="flex justify-between">
                      <span>{monthLabel(m.month)}</span>
                      <span className={cx("tabular-nums", signTone(m.pnl_eur))}>{money(m.pnl_eur)}</span>
                    </div>
                    <div className="mt-1 h-1.5 rounded-full bg-ink-800">
                      <div className={cx("h-full origin-left animate-grow rounded-full", v >= 0 ? "bg-gain" : "bg-loss")} style={{ width: `${(Math.abs(v) / maxAbs) * 100}%` }} />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>
        <Card title="Ανά νόμισμα">
          {data.realized_by_asset.length === 0 && data.holdings.length === 0 ? (
            <p className="text-sm text-ink-400">Τίποτα ακόμα.</p>
          ) : (
            <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-ink-400">
                <tr className="text-left">
                  <th className="py-1 font-medium">Νόμισμα</th>
                  <th className="py-1 text-right font-medium">Πραγματοποιημένα</th>
                  <th className="py-1 text-right font-medium">Μη πραγματοπ.</th>
                </tr>
              </thead>
              <tbody>
                {Array.from(new Set([...data.realized_by_asset.map((r) => r.symbol), ...data.holdings.map((h) => h.symbol)])).map((sym) => {
                  const r = data.realized_by_asset.find((x) => x.symbol === sym);
                  const h = data.holdings.find((x) => x.symbol === sym);
                  return (
                    <tr key={sym} className="border-t border-ink-800">
                      <td className="py-1 font-medium">{sym}</td>
                      <td className={cx("py-1 text-right tabular-nums", signTone(r?.pnl_eur ?? null))}>{money(r?.pnl_eur ?? null)}</td>
                      <td className={cx("py-1 text-right tabular-nums", signTone(h?.unrealized_eur ?? null))}>
                        {money(h?.unrealized_eur ?? null)} {h?.unrealized_pct != null && <span className="text-xs">({percent(h.unrealized_pct)})</span>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          )}
        </Card>
      </div>

      <Card title="Πωλήσεις" subtitle="Κάθε πώληση με το κόστος της (μέσο κόστος, με τις χρεώσεις αγοράς) και το καθαρό αποτέλεσμα.">
        {data.realized_events.length === 0 ? (
          <p className="text-sm text-ink-400">
            Δεν υπάρχουν πωλήσεις. Καταχώρισε κινήσεις στο <Link href="/portfolio" className="underline">Χαρτοφυλάκιο</Link>.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-ink-400">
                <tr className="text-left">
                  <th className="py-1 pr-3 font-medium">Ημερομηνία</th>
                  <th className="py-1 pr-3 font-medium">Νόμισμα</th>
                  <th className="py-1 pr-3 text-right font-medium">Ποσότητα</th>
                  <th className="py-1 pr-3 text-right font-medium">Έσοδα (μετά χρέωση)</th>
                  <th className="py-1 pr-3 text-right font-medium">Κόστος</th>
                  <th className="py-1 text-right font-medium">Αποτέλεσμα</th>
                </tr>
              </thead>
              <tbody>
                {data.realized_events.map((e) => (
                  <tr key={e.tx_id} className="border-t border-ink-800">
                    <td className="py-1 pr-3 text-ink-300">{athens(e.at)}</td>
                    <td className="py-1 pr-3 font-medium">{e.symbol}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{quantity(e.quantity)}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{money(e.proceeds_eur)}</td>
                    <td className="py-1 pr-3 text-right tabular-nums">{money(e.cost_eur)}</td>
                    <td className={cx("py-1 text-right tabular-nums", signTone(e.pnl_eur))}>{money(e.pnl_eur)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
