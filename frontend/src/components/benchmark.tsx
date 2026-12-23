"use client";

import { useState } from "react";
import { DataState } from "./data-state";
import { LineChart, Pct, signTone } from "./learning";
import { Alert, Button, Card, Field, Input, cx } from "./ui";
import { put } from "@/lib/api";
import { money, percent, shortDay } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { readAmount, toAmountText } from "@/lib/numbers";
import type { BenchmarkResponse, BenchmarkSide, Comparison } from "@/lib/types";

const PATH = "/api/learning/benchmark";
const TONE: Record<string, string> = { ahead: "text-gain", behind: "text-loss" };

function Side({ title, side, note }: { title: string; side: BenchmarkSide; note: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-ink-800 p-3">
      <div className="text-xs text-ink-400">{title}</div>
      <div className="mt-1 text-xl font-semibold tabular-nums">{money(side.value_eur)}</div>
      <div className="text-sm">
        <Pct v={side.return_pct} /> <span className={cx("tabular-nums", signTone(side.profit_eur))}>({money(side.profit_eur)})</span>
      </div>
      <div className="mt-2 space-y-0.5 text-xs text-ink-400">
        <div>{note}</div>
        <div>Χρεώσεις {money(side.fees_eur)}</div>
        {side.max_drawdown_pct != null && <div>Μέγιστη πτώση {percent(side.max_drawdown_pct)}</div>}
        {side.avg_in_market_pct != null && <div>Κατά μέσο όρο {percent(side.avg_in_market_pct)} του ποσού ήταν σε κρυπτό</div>}
      </div>
    </div>
  );
}

function Plan({ c, onSaved }: { c: Comparison; onSaved: (r: BenchmarkResponse) => void }) {
  const [monthly, setMonthly] = useState(toAmountText(c.plan.monthly_eur));
  const [btc, setBtc] = useState(String(c.plan.btc_pct));
  const act = useAction();
  const save = () => {
    const amount = readAmount(monthly);
    const share = Number(btc);
    if (!amount) return act.setError("Γράψε το μηνιαίο ποσό, π.χ. 100");
    if (btc.trim() === "" || !Number.isInteger(share) || share < 0 || share > 100) return act.setError("Το μερίδιο του BTC είναι ένας ακέραιος από 0 έως 100");
    void act.run(async () => onSaved(await put<BenchmarkResponse>(PATH, { monthly_eur: amount, btc_pct: share })));
  };
  return (
    <details className="mt-4 text-sm">
      <summary className="cursor-pointer text-ink-300 hover:text-gold-300">Άλλαξε τη σταθερή αγορά</summary>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        <Field label="Κάθε μήνα (€)">
          <Input inputMode="decimal" value={monthly} onChange={(e) => setMonthly(e.target.value)} className="w-32" />
        </Field>
        <Field label="Μερίδιο BTC (%)">
          <Input inputMode="numeric" value={btc} onChange={(e) => setBtc(e.target.value)} className="w-32" />
        </Field>
        <Button disabled={act.busy} onClick={save}>Αποθήκευση</Button>
      </div>
      <p className="mt-2 text-xs text-ink-400">
        Διάλεξέ το μία φορά και άφησέ το. Αν το αλλάζεις αφού δεις το αποτέλεσμα, η σύγκριση δεν λέει τίποτα.
      </p>
      {act.error && <div className="mt-2"><Alert tone="critical">{act.error}</Alert></div>}
    </details>
  );
}

function Result({ c, kind, onSaved }: { c: Comparison; kind: "paper" | "portfolio"; onSaved: (r: BenchmarkResponse) => void }) {
  const mix = `${c.plan.btc_pct}% BTC, ${100 - c.plan.btc_pct}% ETH`;
  return (
    <>
      {!c.known || !c.mine || !c.simple || !c.verdict ? (
        <Alert tone="warning">{`Η σύγκριση δεν υπολογίστηκε. ${c.reason ?? ""}`}</Alert>
      ) : (
        <>
          <p className={cx("mb-4 text-sm", TONE[c.verdict.code] ?? "text-ink-200")}>{c.verdict.text}</p>
          <div className="mb-4 grid gap-3 sm:grid-cols-2">
            <Side title="Οι κινήσεις σου" side={c.mine} note={c.mine.trades === 1 ? "1 κίνηση" : `${c.mine.trades} κινήσεις`} />
            <Side
              title={`Σταθερή αγορά (${mix})`}
              side={c.simple}
              note={
                kind === "paper"
                  ? `${money(c.plan.monthly_eur)} τον μήνα: ${c.simple.purchases === 1 ? "1 αγορά" : `${c.simple.purchases} αγορές`} μέχρι τώρα, μένουν ${money(c.simple.cash_eur)}`
                  : "Τα ίδια ευρώ, τις ίδιες ημέρες"
              }
            />
          </div>
          <LineChart
            labels={(c.curve ?? []).map((p) => shortDay(p.day))}
            series={[
              { name: "Οι κινήσεις σου", color: "#e9c25a", values: (c.curve ?? []).map((p) => p.mine) },
              { name: "Σταθερή αγορά", color: "#5b9cf0", values: (c.curve ?? []).map((p) => p.simple), dashed: true },
            ]}
            height={200}
          />
        </>
      )}
      {kind === "paper" && <Plan key={`${c.plan.monthly_eur}:${c.plan.btc_pct}`} c={c} onSaved={onSaved} />}
    </>
  );
}

/** The owner's moves next to a fixed monthly purchase of BTC and ETH. Hidden when there is nothing to compare. */
export function BenchmarkCard({ kind }: { kind: "paper" | "portfolio" }) {
  const api = useApi<BenchmarkResponse>(PATH);
  if (api.data && !api.data[kind]) return null;
  return (
    <Card
      title="Αξίζει περισσότερο από μια σταθερή αγορά;"
      subtitle={
        kind === "paper"
          ? "Τα ίδια χρήματα, αλλά με ένα σταθερό ποσό σε Bitcoin και Ethereum κάθε μήνα. Ίδιες τιμές, ίδιες χρεώσεις."
          : "Τι θα είχες αν κάθε ευρώ που έβαλες πήγαινε την ίδια μέρα σε Bitcoin και Ethereum. Ίδιες χρεώσεις. Εδώ η πώληση υπολογίζεται με άμεση εντολή, οπότε το ποσό βγαίνει λίγο μικρότερο από των «μη πραγματοποιημένων», που υπολογίζονται με εντολή ορίου."
      }
      className="mb-6"
    >
      <DataState of={api}>
        {(d) => {
          const c = d[kind];
          return c && <Result c={c} kind={kind} onSaved={api.setData} />;
        }}
      </DataState>
    </Card>
  );
}
