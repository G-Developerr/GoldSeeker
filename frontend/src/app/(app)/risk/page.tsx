"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useState } from "react";
import { LoadFailed, Stale } from "@/components/data-state";
import { Alert, Badge, Button, Card, Input, PageHeader, ProgressBar, Spinner, Stat, cx } from "@/components/ui";
import { put } from "@/lib/api";
import { money, number1, percent } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { PHASE_LABEL, RISK_STATE } from "@/lib/labels";
import type { RiskCheck, RiskOverview } from "@/lib/types";

const FACTORS = ["technical", "liquidity", "fundamentals", "news", "regime"];

function fmt(v: number | null, unit: RiskCheck["unit"]): string {
  if (v === null) return "—";
  return unit === "eur" ? money(v) : unit === "pct" ? percent(v) : number1(v);
}

function CheckRow({ c }: { c: RiskCheck }) {
  const st = RISK_STATE[c.state] ?? RISK_STATE.unknown;
  return (
    <div className="rounded-lg border border-ink-700 p-3">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="text-sm font-medium">{c.label}</span>
        <Badge tone={st.tone}>{st.label}</Badge>
      </div>
      <div className="mb-1.5 flex justify-between text-xs text-ink-300">
        <span>Τώρα {fmt(c.used, c.unit)}</span>
        <span>Όριο {fmt(c.limit, c.unit)}</span>
      </div>
      {c.used !== null && c.limit !== null && <ProgressBar value={c.used} max={c.limit} label={c.label} />}
      <p className="mt-1.5 text-xs text-ink-400">{c.text}</p>
    </div>
  );
}

function WeightsEditor({ r, onSaved }: { r: RiskOverview; onSaved: () => void }) {
  const act = useAction();
  const [w, setW] = useState<Record<string, string>>(Object.fromEntries(FACTORS.map((k) => [k, String(r.weights[k] ?? 0)])));
  const [msg, setMsg] = useState<string | null>(null);
  const total = FACTORS.reduce((s, k) => s + (Number(w[k]) || 0), 0);

  async function save(values: Record<string, string>) {
    setMsg(null);
    const body = Object.fromEntries(FACTORS.map((k) => [k, Math.round(Number(values[k]) || 0)]));
    const res = await act.run(() => put<{ note: string }>("/api/risk/weights", body));
    if (res) {
      setMsg(res.note);
      onSaved();
    }
  }

  return (
    <Card
      title="Βάρη του σκορ πολλών παραγόντων"
      subtitle="Πόσο μετράει κάθε παράγοντας. Αθροίζουν 100, κανένα πάνω από 60, η τεχνική εικόνα τουλάχιστον 10. Τα veto ρίσκου δεν παρακάμπτονται ποτέ."
    >
      <div className="grid gap-3 sm:grid-cols-5">
        {FACTORS.map((k) => (
          <label key={k} className="block text-xs">
            <span className="mb-1 block text-ink-300">{r.factor_labels[k] ?? k}</span>
            <Input inputMode="numeric" value={w[k]} onChange={(e) => setW({ ...w, [k]: e.target.value.replace(/[^0-9]/g, "") })} />
          </label>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <span className={cx("text-sm tabular-nums", total === 100 ? "text-gain" : "text-warn")}>Σύνολο {total}/100</span>
        <Button onClick={() => save(w)} disabled={act.busy || total !== 100}>
          Αποθήκευση
        </Button>
        <Button
          variant="ghost"
          onClick={() => {
            const d = Object.fromEntries(FACTORS.map((k) => [k, String(r.default_weights[k])]));
            setW(d);
            void save(d);
          }}
          disabled={act.busy}
        >
          Επαναφορά προεπιλογών
        </Button>
      </div>
      {msg && (
        <div className="mt-3">
          <Alert tone="success">{msg}</Alert>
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

export default function RiskPage() {
  const page = useApi<RiskOverview>("/api/risk");
  const { data, loading, reload } = page;
  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!data) return <LoadFailed of={page} />;
  const r = data;
  const phase = r.phase ? PHASE_LABEL[r.phase] : null;

  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Διαχείριση Ρίσκου"
        subtitle="Όλα τα όρια προστασίας σε μία οθόνη. Υπολογίζονται σε κώδικα από το εγκεκριμένο προφίλ σου· κανένα AI και κανένα «σίγουρο» σήμα δεν τα ανεβάζει."
      />
      {!r.has_profile && (
        <div className="mb-6">
          <Alert tone="warning">
            Δεν υπάρχει εγκεκριμένο Οικονομικό Προφίλ: όλα τα όρια είναι στο μηδέν. <Link href="/finance" className="underline">Συμπλήρωσέ το</Link>.
          </Alert>
        </div>
      )}
      {r.has_profile && (
        <div className="mb-6 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label="Φάση" value={phase?.label ?? r.phase ?? "—"} tone={phase?.tone ?? "default"} hint={r.real_money_allowed ? "Επιτρέπονται πραγματικά χρήματα" : "Μόνο paper trading"} />
          <Stat label="Υπόλοιπο μήνα" value={money(r.budget_left_eur)} hint="Για νέες αγορές κρυπτό" />
          <Stat label="Μέγιστο ρίσκο ανά θέση" value={money(r.max_risk_per_position_eur)} hint={`Πόσα μπορείς να χάσεις αν χτυπήσει το stop (${percent(r.limits?.max_risk_per_position_pct, true)} του κεφαλαίου)`} />
          <Stat label="Υπόλοιπο ορίου ζημιάς" value={money(r.monthly_loss_left_eur)} hint="Αυτόν τον μήνα" />
        </div>
      )}

      {r.checks.length > 0 && (
        <div className="mb-6 grid gap-3 md:grid-cols-2">
          {r.checks.map((c) => (
            <CheckRow key={c.code} c={c} />
          ))}
        </div>
      )}

      {r.correlations.length > 0 && (
        <Card title="Συσχέτιση θέσεων" subtitle="Από τις ημερήσιες αποδόσεις των τελευταίων ~120 ημερών. Πάνω από 0,8 σημαίνει ότι κινούνται σχεδόν μαζί." className="mb-6">
          <ul className="grid gap-1.5 text-sm sm:grid-cols-2">
            {r.correlations.map((p) => (
              <li key={`${p.a}-${p.b}`} className="flex justify-between rounded border border-ink-800 px-2.5 py-1">
                <span>
                  {p.a} ↔ {p.b}
                </span>
                <span className={cx("tabular-nums", p.correlation === null ? "text-ink-400" : p.correlation >= 0.8 ? "text-warn" : "text-ink-200")}>
                  {p.correlation === null ? "άγνωστη" : p.correlation.toFixed(2).replace(".", ",")}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}

      {r.fund && (
        <Card title="Ταμείο Ευκαιριών" className="mb-6" actions={<Link href="/portfolio" className="text-xs text-gold-300 hover:underline">Διαχείριση →</Link>}>
          <p className="text-sm text-ink-300">
            Διαθέσιμο {money(r.fund.balance_eur)} από ανώτατο {money(r.fund.hard_cap_eur)}. Χρησιμοποιείται μόνο με δική σου έγκριση ανά νόμισμα και δεν αλλάζει κανένα όριο
            ρίσκου.
          </p>
        </Card>
      )}

      <WeightsEditor r={r} onSaved={reload} />
      <Glossary terms={["drawdown", "stop"]} />
    </>
  );
}
