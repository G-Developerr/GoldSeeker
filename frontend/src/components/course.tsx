"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { BetweenChart } from "./between-chart";
import { DataState } from "./data-state";
import { Pct, signTone } from "./learning";
import { Slider } from "./motion";
import { Card, cx } from "./ui";
import { money, percent, shortDay, sign, signed } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { CourseStretch, PortfolioCourse, PortfolioSummary } from "@/lib/types";

const NAME: Record<string, [chip: string, said: string]> = {
  "7": ["7 μέρες", "Τις τελευταίες 7 ημέρες"],
  "30": ["30 μέρες", "Τις τελευταίες 30 ημέρες"],
  "90": ["3 μήνες", "Τους τελευταίους 3 μήνες"],
  "365": ["1 χρόνος", "Τον τελευταίο χρόνο"],
  all: ["Όλα", "Από την πρώτη αγορά"],
};


/** What each coin brought: to the right what it earned, to the left what it lost, from one line in the middle. */
function Brought({ s }: { s: CourseStretch }) {
  const most = Math.max(...s.coins.map((c) => Math.abs(Number(c.eur))), 0.01);
  return (
    <ul className="space-y-2" aria-label="Τι έφερε κάθε νόμισμα">
      {s.coins.map((c, i) => {
        const v = Number(c.eur);
        const w = (Math.abs(v) / most) * 50;
        return (
          <li key={c.coingecko_id ?? c.symbol} className="grid grid-cols-[3.5rem_1fr_5.5rem] items-center gap-2 text-sm">
            {c.coingecko_id ? <Link href={`/asset?id=${encodeURIComponent(c.coingecko_id)}`} className="truncate font-medium hover:text-gold-300">{c.symbol}</Link> : <span className="truncate font-medium">{c.symbol}</span>}
            <span className="relative h-3" aria-hidden>
              <span className="absolute inset-y-[-3px] left-1/2 w-px bg-ink-600" />
              <span className={cx("absolute inset-y-0 animate-grow", v < 0 ? "right-1/2 origin-right rounded-l bg-loss" : "left-1/2 origin-left rounded-r bg-gain")} style={{ width: `${w}%`, animationDelay: `${Math.min(i, 8) * 45}ms` }} />
            </span>
            <span className={cx("text-right tabular-nums", signTone(c.eur))}>{signed(c.eur)}</span>
          </li>
        );
      })}
    </ul>
  );
}

/** How the money is shared out now, the largest first. */
function Shares({ holdings }: { holdings: PortfolioSummary["holdings"] }) {
  const rows = holdings.filter((h) => h.weight_pct !== null && h.weight_pct !== undefined).sort((a, b) => (b.weight_pct ?? 0) - (a.weight_pct ?? 0));
  if (rows.length < 2 || rows.length < holdings.length) return null;
  const most = rows[0].weight_pct || 1;
  return (
    <div>
      <h3 className="mb-3 text-xs font-medium text-ink-400">Πώς μοιράζονται τώρα</h3>
      <ul className="space-y-2">
        {rows.map((h, i) => (
          <li key={h.symbol} className="grid grid-cols-[3.5rem_1fr_3.5rem] items-center gap-2 text-sm">
            <span className="truncate font-medium">{h.symbol}</span>
            <span className="h-3" aria-hidden><span className="block h-full origin-left animate-grow rounded-r bg-gold-500" style={{ width: `${((h.weight_pct ?? 0) / most) * 100}%`, animationDelay: `${Math.min(i, 8) * 45}ms` }} /></span>
            <span className="text-right tabular-nums text-ink-200">{percent(h.weight_pct)}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Course({ c, holdings }: { c: PortfolioCourse; holdings: PortfolioSummary["holdings"] }) {
  const [key, setKey] = useState("all");
  const s = c.stretches.find((x) => x.key === key) ?? c.stretches[c.stretches.length - 1];
  const points = useMemo(() => c.points.filter((p) => p.day >= s.since).map((p) => ({ day: p.day, value: p.have, base: p.put_in, more: p.gain })), [c.points, s.since]);
  return (
    <>
      {c.stretches.length > 1 && (
        <div className="relative mb-4 flex w-fit max-w-full flex-wrap gap-1 rounded-lg border border-ink-800 p-1 text-xs" role="group" aria-label="Διάστημα">
          <Slider at={s.key} />
          {c.stretches.map((x) => (
            <button key={x.key} data-on={x.key === s.key || undefined} aria-pressed={x.key === s.key} onClick={() => setKey(x.key)} className={cx("rounded-md px-2 py-1 sm:px-2.5 pointer-coarse:py-2", x.key === s.key ? "text-gold-300" : "text-ink-400 hover:text-ink-100")}>
              {NAME[x.key][0]}
            </button>
          ))}
        </div>
      )}
      <p className="mb-4 text-sm text-ink-300">
        {s.key === "all" ? `Από την πρώτη αγορά (${shortDay(c.since)})` : NAME[s.key][1]}:{" "}
        {s.eur === null ? (
          "το αποτέλεσμα δεν υπολογίζεται, γιατί λείπουν παλιές τιμές."
        ) : (
          <>
            <span className={cx("text-xl font-semibold tabular-nums", signTone(s.eur))}>{signed(s.eur)}</span> {s.pct !== null && <Pct v={s.pct} />}
          </>
        )}
        {s.key !== "all" && sign(s.new_money_eur) > 0 && <span className="block text-xs text-ink-400">Στο ίδιο διάστημα έβαλες {money(s.new_money_eur)}. Δεν μετράνε σαν κέρδος.</span>}
      </p>
      <BetweenChart key={s.key} points={points} names={["Αξία", "Χρήματα που έβαλες", "Διαφορά"]} label="Αξία του χαρτοφυλακίου και χρήματα που μπήκαν, ανά ημέρα" show={money} showMore={signed} />
      <div className="mt-6 grid gap-x-10 gap-y-6 lg:grid-cols-2">
        {s.coins.length > 0 && (
          <div>
            <h3 className="mb-3 text-xs font-medium text-ink-400">Τι έφερε κάθε νόμισμα</h3>
            <Brought key={s.key} s={s} />
          </div>
        )}
        <Shares holdings={holdings} />
      </div>
      <p className="mt-4 text-xs text-ink-400">
        Κάθε ημέρα με την τιμή κλεισίματος του Binance σε ευρώ, η τελευταία με την τωρινή τιμή. Οι χρεώσεις των αγορών είναι μέσα, η χρέωση μιας πώλησης όχι.
        {sign(c.from_sales_eur) > 0 && ` Στην αξία μετράνε και ${money(c.from_sales_eur)} που πήρες από πωλήσεις και δεν ξαναέβαλες.`}
        {c.no_history.length > 0 && ` Χωρίς παλιές τιμές στο Binance: ${c.no_history.join(", ")}. Οι ημέρες που τα είχες φαίνονται μόνο όπου η εφαρμογή είχε γράψει η ίδια την αξία.`}
        {s.missing.length > 0 && ` Δεν μετράνε παραπάνω: ${s.missing.join(", ")}.`}
      </p>
    </>
  );
}

/** The course of the real portfolio. Hidden until there is a first purchase. `refresh` changes with the records. */
export function CourseCard({ holdings, refresh }: { holdings: PortfolioSummary["holdings"]; refresh: string | null }) {
  const api = useApi<PortfolioCourse | null>(refresh === null ? null : `/api/learning/portfolio-path?r=${refresh}`);
  if (refresh === null || (!api.loading && !api.error && !api.data)) return null;
  return (
    <Card title="Η πορεία σου" subtitle="Τι αξίζουν όσα έχεις, απέναντι στα χρήματα που έβαλες. Πράσινο ανάμεσά τους όσο είσαι μπροστά, κόκκινο όσο είσαι πίσω." className="mb-6">
      <DataState of={api}>{(c) => <Course c={c} holdings={holdings} />}</DataState>
    </Card>
  );
}
