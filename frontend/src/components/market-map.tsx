"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useWidth } from "./learning";
import { Slider } from "./motion";
import { Card, cx } from "./ui";
import { change, compactMoney } from "@/lib/format";
import { treemap } from "@/lib/treemap";
import type { AssetRow } from "@/lib/types";

const SPAN = { day: "24 ώρες", week: "7 μέρες" } as const;
type Span = keyof typeof SPAN;
const FULL = { day: 8, week: 15 }; // percent: from here on the colour does not get stronger
const of = (a: AssetRow, s: Span) => (s === "day" ? a.change_24h_pct : a.change_7d_pct);

/** Coins with a fixed price do not move with the market: their boxes would only take room. The scan names those it
 * knows; one that it did not analyse and that has hardly moved in a week is taken for one of them. */
const FIXED = ["stablecoin", "pegged_price"];
const moves = (a: AssetRow) => a.change_24h_pct !== null && a.change_7d_pct !== null && !a.reasons.some((r) => FIXED.includes(r)) && !(a.stage === "filtered" && a.coingecko_id !== "bitcoin" && Math.abs(a.change_24h_pct) < 0.2 && Math.abs(a.change_7d_pct) < 0.2);

function paint(v: number | null, s: Span): string {
  if (v === null || Math.abs(v) < 0.05) return "var(--color-ink-700)";
  const deep = Math.round(22 + Math.min(1, Math.abs(v) / FULL[s]) * 48);
  return `color-mix(in srgb, var(--color-${v > 0 ? "gain" : "loss"}) ${deep}%, var(--color-ink-800))`;
}

/** The market at a glance: a larger box is a larger coin, green rose and red fell. Both spans are painted at once and
 * one fades over the other, so the change of colour is work for the graphics card only. */
export function MarketMap({ assets, own }: { assets: AssetRow[]; own: string[] }) {
  const [span, setSpan] = useState<Span>("day");
  const [W, box] = useWidth(900);
  const H = W < 520 ? 440 : 400;
  const rows = useMemo(() => assets.filter((a) => (a.market_cap_eur ?? 0) > 0 && moves(a)).sort((a, b) => (b.market_cap_eur ?? 0) - (a.market_cap_eur ?? 0)).slice(0, W < 520 ? 16 : 36), [assets, W]);
  const tiles = useMemo(() => treemap(rows, (a) => (a.market_cap_eur ?? 0) ** 0.55, W, H), [rows, W, H]);
  if (rows.length < 6) return null;
  const known = rows.filter((a) => of(a, span) !== null);
  const up = known.filter((a) => (of(a, span) ?? 0) > 0).length;
  const mine = rows.some((a) => own.includes(a.coingecko_id));
  return (
    <Card
      className="mt-6"
      title="Χάρτης αγοράς"
      subtitle={`Τα ${rows.length} μεγαλύτερα νομίσματα που κινούνται (χωρίς όσα έχουν σταθερή τιμή). Ανέβηκαν ${up} από ${known.length}.`}
      actions={
        <div className="relative flex rounded-lg border border-ink-700 p-0.5 text-xs" role="group" aria-label="Διάστημα">
          <Slider at={span} />
          {(Object.keys(SPAN) as Span[]).map((k) => (
            <button key={k} type="button" aria-pressed={span === k} data-on={span === k || undefined} onClick={() => setSpan(k)} className={cx("rounded-md px-2.5 py-1 pointer-coarse:py-2", span === k ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}>{SPAN[k]}</button>
          ))}
        </div>
      }
    >
      <div ref={box} className="relative overflow-hidden rounded-lg" style={{ height: H }}>
        {tiles.map(({ item: a, x, y, w, h }, i) => {
          const v = of(a, span);
          const [wide, tall] = [w > 36, h > 34];
          return (
            <Link
              key={a.coingecko_id}
              href={`/asset?id=${encodeURIComponent(a.coingecko_id)}`}
              title={`${a.name}: ${change(a.change_24h_pct)} σε 24 ώρες, ${change(a.change_7d_pct)} σε 7 ημέρες, κεφαλαιοποίηση ${compactMoney(a.market_cap_eur)}`}
              className="tile absolute p-px"
              style={{ left: x, top: y, width: w, height: h, animationDelay: `${Math.min(i, 24) * 18}ms` }}
            >
              <span className={cx("relative flex h-full w-full flex-col items-center justify-center overflow-hidden rounded-[5px] text-center leading-tight text-white", own.includes(a.coingecko_id) && "ring-2 ring-inset ring-gold-400")}>
                <span className="absolute inset-0 -z-10 transition-opacity duration-500" style={{ background: paint(a.change_24h_pct, "day"), opacity: span === "day" ? 1 : 0 }} />
                <span className="absolute inset-0 -z-10 transition-opacity duration-500" style={{ background: paint(a.change_7d_pct, "week"), opacity: span === "week" ? 1 : 0 }} />
                {wide && <span className="max-w-full truncate px-1 font-semibold" style={{ fontSize: Math.max(10, Math.min(26, w / 5, h / 3)) }}>{a.symbol}</span>}
                {wide && tall && <span className="tabular-nums" style={{ fontSize: Math.max(10, Math.min(16, w / 7, h / 4.5)) }}>{change(v)}</span>}
              </span>
            </Link>
          );
        })}
      </div>
      <p className="mt-3 text-xs text-ink-400">
        Μεγαλύτερο κουτί σημαίνει μεγαλύτερη κεφαλαιοποίηση, όχι σε ακριβή αναλογία: το Bitcoin θα σκέπαζε τα μισά.{mine && " Με χρυσό περίγραμμα είναι όσα έχεις ή παρακολουθείς."} Πάτα ένα για το γράφημά του.
      </p>
    </Card>
  );
}
