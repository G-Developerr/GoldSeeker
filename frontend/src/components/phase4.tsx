"use client";

import { useState } from "react";
import { Alert, Badge, Button, Input, Spinner, cx } from "@/components/ui";
import { ApiError, post } from "@/lib/api";
import { money, number1, percent } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { signTone } from "./learning";
import { VERDICT_TONE } from "@/lib/labels";
import { normaliseAmount } from "@/lib/numbers";
import type { Evaluation, ScenariosResponse, Sizing, Validation } from "@/lib/types";

const FACTOR_ORDER = ["technical", "liquidity", "fundamentals", "news", "regime"];

export function scoreTone(v: number | null | undefined): string {
  if (v === null || v === undefined) return "text-ink-400";
  return v >= 75 ? "text-gain" : v >= 62 ? "text-gold-400" : v >= 45 ? "text-ink-100" : "text-loss";
}

/** Composite score and each factor with its weight. Unknown factors are shown as unknown. */
export function ScoreBreakdown({ ev }: { ev: Evaluation }) {
  return (
    <div className="space-y-2">
      <div className="flex items-baseline justify-between">
        <span className="text-xs text-ink-400">Σκορ πολλών παραγόντων</span>
        <span className={cx("text-lg font-semibold tabular-nums", scoreTone(ev.composite))}>
          {ev.composite ?? "—"}
          <span className="text-xs text-ink-400">/100</span>
        </span>
      </div>
      {FACTOR_ORDER.map((k) => {
        const v = ev.factors[k];
        return (
          <div key={k} className="text-xs">
            <div className="mb-0.5 flex justify-between text-ink-300">
              <span>
                {ev.factor_labels[k] ?? k} <span className="text-ink-500">· βάρος {ev.weights[k]}</span>
              </span>
              <span className="tabular-nums">{v === null || v === undefined ? "άγνωστο" : v}</span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-ink-700">
              {v !== null && v !== undefined && (
                <div className={cx("h-full origin-left animate-grow rounded-full", v >= 62 ? "bg-gain" : v >= 45 ? "bg-gold-500" : "bg-loss")} style={{ width: `${v}%` }} />
              )}
            </div>
          </div>
        );
      })}
      <p className="text-xs text-ink-400">
        Κάλυψη δεδομένων {Math.round(ev.coverage * 100)}%. {ev.status_reason_el}
      </p>
      {ev.vetoes_el.length > 0 && (
        <ul className="space-y-1 text-xs text-loss">
          {ev.vetoes_el.map((v) => (
            <li key={v}>⛔ {v}</li>
          ))}
        </ul>
      )}
      {ev.warnings_el.length > 0 && (
        <ul className="space-y-1 text-xs text-warn">
          {ev.warnings_el.map((w) => (
            <li key={w}>⚠ {w}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function VerdictBadge({ v }: { v: Validation }) {
  return <Badge tone={VERDICT_TONE[v.verdict] ?? "default"}>{v.verdict_el}</Badge>;
}

export function SizingView({ s }: { s: Sizing }) {
  const amount = Number(s.amount_eur);
  return (
    <div className="space-y-2 text-sm">
      <div className="flex items-baseline justify-between">
        <span className="text-xs text-ink-400">Προτεινόμενο μέγιστο ποσό</span>
        <span className={cx("text-lg font-semibold tabular-nums", amount > 0 ? "text-gold-400" : "text-ink-400")}>{money(s.amount_eur)}</span>
      </div>
      {s.venue_name && (
        <p className="text-xs text-ink-400">
          Πλατφόρμα: {s.venue_name}
          {s.venue_basis === "cheapest" ? " (η φθηνότερη ενεργοποιημένη)" : ""}
          {s.round_trip_fee_pct !== null && <> · χρεώσεις αγοράς+πώλησης {percent(s.round_trip_fee_pct)}</>}
        </p>
      )}
      {amount > 0 && (
        <p className="text-xs text-ink-300">
          Αν χτυπήσει το stop ({percent(s.stop_pct)} κάτω): ζημιά έως <span className="text-loss">{money(s.loss_at_stop_eur)}</span> με τις χρεώσεις, μέσα
          στο όριο ρίσκου {money(s.risk_budget_eur)}.
        </p>
      )}
      {s.limits.length > 0 && (
        <ul className="space-y-0.5 text-xs">
          {s.limits.map((l) => (
            <li key={l.code} className={cx("flex justify-between gap-3", l.binding ? "text-gold-300" : "text-ink-400")}>
              <span>
                {l.binding ? "▸ " : ""}
                {l.label}
              </span>
              <span className="tabular-nums">{money(l.max_eur)}</span>
            </li>
          ))}
        </ul>
      )}
      {s.volatility?.times && s.volatility.times > 1 && (
        <p className="text-xs text-ink-300">
          Κινείται {number1(s.volatility.times)} φορές πιο απότομα από το Bitcoin (90 ημέρες), γι’ αυτό το ποσό είναι τόσες φορές μικρότερο.
        </p>
      )}
      {s.blockers_el.map((b) => (
        <p key={b} className="text-xs text-warn">
          🔒 {b}
        </p>
      ))}
      {s.warnings_el.map((w) => (
        <p key={w} className="text-xs text-ink-300">
          ⚠ {w}
        </p>
      ))}
    </div>
  );
}

export function ValidationView({ v }: { v: Validation }) {
  return (
    <div className="space-y-1.5 text-xs">
      <div className="flex items-center justify-between gap-2">
        <span className="text-ink-400">Έλεγχος του σχεδίου</span>
        <VerdictBadge v={v} />
      </div>
      <ul className="space-y-1">
        {v.checks.map((c) => (
          <li key={c.code} className={cx(c.ok === true ? "text-ink-300" : c.ok === false ? (c.kind === "veto" ? "text-loss" : "text-warn") : "text-ink-400")}>
            {c.ok === true ? "✓" : c.ok === false ? "✗" : "?"} {c.label}
          </li>
        ))}
      </ul>
      <p className="text-ink-500">{v.note}</p>
    </div>
  );
}

const DEFAULT_AMOUNTS = [50, 100, 250, 500, 1000];

/** "If the price moves X%" tables for several amounts, after the venue's fees. */
export function ScenarioPanel({ coingeckoId }: { coingeckoId?: string }) {
  const act = useAction();
  const [data, setData] = useState<ScenariosResponse | null>(null);
  const [custom, setCustom] = useState("");
  const [tab, setTab] = useState(0);

  async function load(amounts: number[]) {
    const r = await act.run(() => post<ScenariosResponse>("/api/opportunities/scenarios", { amounts, coingecko_id: coingeckoId ?? null }));
    if (r) {
      setData(r);
      setTab(0);
    }
  }

  async function addCustom() {
    const n = Number(normaliseAmount(custom));
    if (!Number.isFinite(n) || n <= 0) {
      act.setError("Γράψε ένα θετικό ποσό σε ευρώ");
      return;
    }
    await load([n, ...DEFAULT_AMOUNTS]);
  }

  const res = data?.results[tab];
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <Button variant="ghost" onClick={() => load(DEFAULT_AMOUNTS)} disabled={act.busy}>
          Σενάρια €50 – €1.000
        </Button>
        <Input className="w-32" inputMode="decimal" placeholder="Δικό σου ποσό" aria-label="Δικό σου ποσό σε ευρώ" value={custom} onChange={(e) => setCustom(e.target.value)} />
        <Button variant="ghost" onClick={addCustom} disabled={act.busy}>
          Υπολογισμός
        </Button>
        {act.busy && <Spinner />}
      </div>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      {data && (
        <>
          <div className="flex flex-wrap gap-1.5">
            {data.results.map((r, i) => (
              <button
                key={`${r.amount_eur}-${i}`}
                onClick={() => setTab(i)}
                className={cx("rounded-full border px-2.5 py-0.5 text-xs", i === tab ? "border-gold-500 text-gold-300" : "border-ink-600 text-ink-300")}
              >
                {money(r.amount_eur)}
              </button>
            ))}
          </div>
          {res && !res.known && <Alert tone="warning">{res.reason}</Alert>}
          {res && res.known && (
            <div className="overflow-x-auto">
              <p className="mb-2 text-xs text-ink-400">
                {res.venue_name} · {res.order_type === "limit" ? "εντολή limit" : "εντολή αγοράς (market)"} · κόστος αγοράς+πώλησης χωρίς κίνηση τιμής{" "}
                {money(res.round_trip_cost_eur)} · χρειάζεται άνοδος {percent(res.breakeven_move_pct)} για να βγεις στα ίσα
                {!res.spread_included && " · χωρίς εκτίμηση spread (δεν την έχεις ορίσει)"}
              </p>
              <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead className="text-ink-400">
                  <tr className="text-left">
                    <th className="py-1 pr-3 font-medium">Αν η τιμή…</th>
                    <th className="py-1 pr-3 text-right font-medium">Αξία στην έξοδο</th>
                    <th className="py-1 pr-3 text-right font-medium">Χρεώσεις</th>
                    <th className="py-1 text-right font-medium">Καθαρό αποτέλεσμα</th>
                  </tr>
                </thead>
                <tbody>
                  {res.rows.map((r) => (
                    <tr key={r.label} className="border-t border-ink-800">
                      <td className="py-1 pr-3 text-ink-200">
                        {r.label}
                        {r.exceeds_limit && <span className="ml-1 text-loss">· πάνω από το όριο ρίσκου σου</span>}
                      </td>
                      <td className="py-1 pr-3 text-right tabular-nums">{money(r.exit_value_eur)}</td>
                      <td className="py-1 pr-3 text-right tabular-nums text-ink-400">{money(r.fees_eur)}</td>
                      <td className={cx("py-1 text-right tabular-nums", signTone(r.net_eur))}>
                        {money(r.net_eur)} ({r.net_pct > 0 ? "+" : ""}
                        {percent(r.net_pct)})
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
              <p className="mt-2 text-xs text-ink-500">{res.note}</p>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** One-click add to the watchlist. */
export function WatchButton({ coingeckoId, watched = false }: { coingeckoId: string; watched?: boolean }) {
  const act = useAction();
  const [done, setDone] = useState<string | null>(watched ? "Στην Παρακολούθηση" : null);
  async function add() {
    try {
      await post("/api/watchlist", { coingecko_id: coingeckoId });
      setDone("Προστέθηκε στην Παρακολούθηση");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setDone(e.message);
      else act.setError(e instanceof Error ? e.message : String(e));
    }
  }
  if (done) return <span className="text-xs text-gold-300">★ {done}</span>;
  return (
    <span className="inline-flex items-center gap-2">
      <Button variant="ghost" onClick={() => act.run(add)} disabled={act.busy} className="px-2.5 py-1 text-xs">
        ☆ Παρακολούθηση
      </Button>
      {act.error && <span className="text-xs text-loss">{act.error}</span>}
    </span>
  );
}
