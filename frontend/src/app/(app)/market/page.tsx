"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useMemo, useState } from "react";
import { MarketMap } from "@/components/market-map";
import { changeTone, StatusBadge } from "@/components/market";
import { Sparkline } from "@/components/price-chart";
import { LoadFailed, Stale } from "@/components/data-state";
import { Badge, Card, Input, PageHeader, Spinner, Stat, cx } from "@/components/ui";
import { athens, change, compactMoney, price } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { REGIME_LABEL } from "@/lib/labels";
import type { AssetRow, ResearchCycle } from "@/lib/types";

type SortKey = "rank" | "change_24h_pct" | "change_7d_pct" | "volume_24h_eur";

export default function MarketPage() {
  const page = useApi<{ cycle: ResearchCycle | null; assets: AssetRow[]; sparklines?: Record<string, number[]>; own?: string[] }>("/api/market/overview");
  const { data, loading } = page;
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<SortKey>("rank");

  const rows = useMemo(() => {
    const find = q.trim().toLowerCase(); // a phone's keyboard adds a space after every word
    const list = (data?.assets ?? []).filter((a) => !find || a.symbol.toLowerCase().includes(find) || a.name.toLowerCase().includes(find));
    const val = (a: AssetRow) => (sort === "rank" ? -(a.rank ?? 1e9) : (a[sort] ?? -1e18));
    return [...list].sort((x, y) => val(y) - val(x));
  }, [data, q, sort]);

  if (loading && !data) {
    return (
      <div className="flex justify-center py-20">
        <Spinner />
      </div>
    );
  }
  if (!data) return <LoadFailed of={page} />;

  const c = data.cycle;
  if (!c) {
    return (
      <>
        <PageHeader title="Αγορά" subtitle="Εικόνα της αγοράς από την τελευταία σάρωση." />
        <Card title="Δεν υπάρχουν ακόμη δεδομένα">
          <p className="text-sm text-ink-300">
            Τα στοιχεία αγοράς έρχονται με κάθε σάρωση. Ξεκίνα μία από το{" "}
            <Link href="/research" className="text-gold-400 hover:underline">
              Κέντρο Έρευνας
            </Link>
            .
          </p>
        </Card>
      </>
    );
  }

  const m = c.market;
  const regime = REGIME_LABEL[m.regime ?? "unknown"];
  const sortBtn = (k: SortKey, label: string) => (
    <button onClick={() => setSort(k)} className={cx("hover:text-gold-300", sort === k && "text-gold-400")}>
      {label}
    </button>
  );

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Αγορά"
        subtitle={`Στοιχεία της σάρωσης ${athens(c.started_at)} · ανανεώνονται με κάθε κύκλο έρευνας (κάθε 3 ώρες ή χειροκίνητα).`}
      />
      <div className="mb-4 flex flex-wrap gap-2">
        <Badge tone={regime.tone}>{regime.label}</Badge>
        {c.status === "partial" && <Badge tone="warn">Μερικά δεδομένα</Badge>}
      </div>
      <div className="grid gap-4 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Συνολική κεφαλαιοποίηση" value={compactMoney(m.total_market_cap_eur)} hint={<span className={changeTone(m.market_cap_change_24h_pct)}>{change(m.market_cap_change_24h_pct)} σε 24ω</span>} />
        <Stat label="Κυριαρχία BTC" value={m.btc_dominance_pct != null ? `${m.btc_dominance_pct.toFixed(1).replace(".", ",")}%` : "—"} hint="μερίδιο του Bitcoin στη συνολική αγορά" />
        <Stat label="Εύρος αγοράς" value={m.breadth_pct != null ? `${Math.round(m.breadth_pct)}%` : "—"} hint="αναλυμένα νομίσματα πάνω από τον EMA50" />
        <Stat label="Κυριαρχία ETH" value={m.eth_dominance_pct != null ? `${m.eth_dominance_pct.toFixed(1).replace(".", ",")}%` : "—"} />
      </div>

      <MarketMap assets={data.assets} own={data.own ?? []} />

      <Card
        className="mt-6"
        title="Κορυφαία 100 νομίσματα"
        subtitle="Τιμές σε ευρώ (CoinGecko). Πάτα ένα νόμισμα για γράφημα, δείκτες και θεμελιώδη. Η στήλη «Αποτέλεσμα» δείχνει τι αποφάσισε η σάρωση."
        actions={
          <div className="w-44 shrink-0">
            <Input aria-label="Αναζήτηση νομίσματος" placeholder="Αναζήτηση…" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
        }
      >
        <div className="overflow-x-auto">
          <table className="w-full min-w-[860px] text-sm">
            <thead className="text-left text-xs text-ink-400">
              <tr>
                <th className="py-1.5">{sortBtn("rank", "#")}</th>
                <th>Νόμισμα</th>
                <th className="text-right">Τιμή</th>
                <th className="text-right">{sortBtn("change_24h_pct", "24ω")}</th>
                <th className="text-right">{sortBtn("change_7d_pct", "7ημ.")}</th>
                <th className="pl-4 text-right">Γράφημα 7ημ.</th>
                <th className="pl-4 text-right">Κεφαλαιοποίηση</th>
                <th className="pl-4 text-right">{sortBtn("volume_24h_eur", "Όγκος 24ω")}</th>
                <th className="pl-4">Αποτέλεσμα</th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 && (
                <tr>
                  <td colSpan={9} className="py-6 text-ink-400">{q.trim() ? `Κανένα νόμισμα της σάρωσης δεν ταιριάζει με «${q.trim()}».` : "Η σάρωση δεν έχει νομίσματα."}</td>
                </tr>
              )}
              {rows.map((a) => (
                <tr key={a.coingecko_id} className="border-t border-ink-800">
                  <td className="py-1.5 text-xs text-ink-400 tabular-nums">{a.rank ?? "—"}</td>
                  <td className="max-w-[9rem]">
                    <Link href={`/asset?id=${a.coingecko_id}`} title={a.name} className="group block py-0.5 leading-tight">
                      <span className="font-medium group-hover:text-gold-300">{a.symbol}</span>
                      <span className="block truncate text-xs text-ink-400">{a.name}</span>
                    </Link>
                  </td>
                  <td className="whitespace-nowrap text-right tabular-nums">{price(a.price_eur)}</td>
                  <td className={cx("text-right tabular-nums", changeTone(a.change_24h_pct))}>{change(a.change_24h_pct)}</td>
                  <td className={cx("text-right tabular-nums", changeTone(a.change_7d_pct))}>{change(a.change_7d_pct)}</td>
                  <td className="pl-4 text-right">
                    <Sparkline points={data?.sparklines?.[a.coingecko_id]} />
                  </td>
                  <td className="whitespace-nowrap pl-4 text-right tabular-nums">{compactMoney(a.market_cap_eur)}</td>
                  <td className="whitespace-nowrap pl-4 text-right tabular-nums">{compactMoney(a.volume_24h_eur)}</td>
                  <td className="max-w-[16rem] pl-4 text-xs">
                    {a.stage === "filtered" && !a.status ? (
                      <span className="line-clamp-2 min-w-[8rem] leading-tight text-ink-400" title={a.reasons_el.join(" · ")}>
                        {a.reasons_el[0] ?? "Φιλτραρίστηκε"}
                      </span>
                    ) : (
                      <StatusBadge s={a.status} reasons={a.reasons} />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Glossary terms={["ema200", "riskoff"]} />
    </>
  );
}
