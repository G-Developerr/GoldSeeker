"use client";

import Link from "next/link";
import { type ReactNode, useState } from "react";
import { Alert, Button, cx, Field, Select } from "@/components/ui";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { JournalData, JournalPending } from "@/lib/types";

export interface Thought {
  reasons: string[];
  confidence: number;
  horizon_days: number;
  text: string | null;
  against: string | null;
}

export const EMPTY: Thought = { reasons: [], confidence: 2, horizon_days: 30, text: null, against: null };

const box = "w-full rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-400 focus:border-gold-500 focus:outline-none";

export function TextBox({ label, hint, value, onChange, placeholder }: { label: string; hint?: string; value: string; onChange: (v: string) => void; placeholder?: string }) {
  return (
    <Field label={label} hint={hint}>
      <textarea rows={3} maxLength={2000} className={box} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
    </Field>
  );
}

/** The thought behind a decision. The same boxes write a new one and correct a fresh one. */
export function ThoughtForm({
  options,
  start = EMPTY,
  before,
  ready = true,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  options: JournalData["options"];
  start?: Thought;
  before?: ReactNode;
  ready?: boolean;
  submitLabel: string;
  onSubmit: (t: Thought) => Promise<void>;
  onCancel?: () => void;
}) {
  const [t, setT] = useState<Thought>(start);
  const act = useAction();
  const toggle = (k: string) => setT((x) => ({ ...x, reasons: x.reasons.includes(k) ? x.reasons.filter((r) => r !== k) : [...x.reasons, k] }));
  const full = t.reasons.length >= options.max_reasons;
  return (
    <div className="space-y-4">
      {before}
      <fieldset>
        <legend className="mb-1.5 text-xs font-medium text-ink-300">Γιατί; (έως {options.max_reasons})</legend>
        <div className="flex flex-wrap gap-2">
          {Object.entries(options.reasons).map(([k, label]) => {
            const on = t.reasons.includes(k);
            return (
              <button
                key={k}
                type="button"
                aria-pressed={on}
                disabled={!on && full}
                onClick={() => toggle(k)}
                className={cx(
                  "rounded-full border px-3 py-1.5 text-xs transition-colors disabled:cursor-not-allowed disabled:opacity-40",
                  on ? "border-gold-500 bg-gold-500/15 text-gold-300" : "border-ink-600 text-ink-200 hover:border-gold-600",
                )}
              >
                {label}
              </button>
            );
          })}
        </div>
      </fieldset>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Σιγουριά">
          <Select value={t.confidence} onChange={(e) => setT({ ...t, confidence: Number(e.target.value) })}>
            {Object.entries(options.confidence).map(([k, v]) => (
              <option key={k} value={k}>{v}</option>
            ))}
          </Select>
        </Field>
        <Field label="Να κριθεί σε" hint="Μετράω και τα τρία διαστήματα. Στα στατιστικά μπαίνει αυτό που διαλέγεις.">
          <Select value={t.horizon_days} onChange={(e) => setT({ ...t, horizon_days: Number(e.target.value) })}>
            {options.horizons.map((h) => (
              <option key={h} value={h}>{h} ημέρες</option>
            ))}
          </Select>
        </Field>
        <TextBox label="Με δικά σου λόγια (προαιρετικό)" value={t.text ?? ""} onChange={(v) => setT({ ...t, text: v })} placeholder="Τι είδες και τι περιμένεις να γίνει;" />
        <TextBox label="Τι θα σου έδειχνε ότι έκανες λάθος; (προαιρετικό)" value={t.against ?? ""} onChange={(v) => setT({ ...t, against: v })} placeholder="π.χ. να κλείσει κάτω από την προηγούμενη χαμηλή τιμή" />
      </div>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={act.busy || !ready || t.reasons.length === 0} onClick={() => act.run(() => onSubmit(t))}>{submitLabel}</Button>
        {onCancel && <Button variant="ghost" onClick={onCancel}>Άκυρο</Button>}
      </div>
    </div>
  );
}

/** On the trade pages: a reminder to write why, while it still counts. `refresh` changes after every trade. */
export function JournalNudge({ source, refresh }: { source: "real" | "paper"; refresh: unknown }) {
  return <Nudge key={String(refresh)} source={source} />;
}

function Nudge({ source }: { source: "real" | "paper" }) {
  const { data } = useApi<JournalPending[]>("/api/journal/pending");
  const mine = (data ?? []).filter((p) => p.source === source);
  if (mine.length === 0) return null;
  const first = mine[0];
  return (
    <div className="mb-6">
      <Alert tone="info">
        {mine.length === 1 ? "Μία πρόσφατη κίνηση" : `${mine.length} πρόσφατες κινήσεις`} χωρίς σκεπτικό. Τελευταία ({athens(first.decided_at)}): {first.action === "buy" ? "αγορά" : "πώληση"} {first.symbol}.{" "}
        <Link href={`/journal?${source}=${first.trade_id}`} className="text-gold-300 hover:underline">Γράψε γιατί την έκανες</Link>
      </Alert>
    </div>
  );
}
