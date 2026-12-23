"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { EMPTY, TextBox, type Thought, ThoughtForm } from "@/components/journal";
import { Pct } from "@/components/learning";
import { LoadFailed, Stale } from "@/components/data-state";
import { Alert, Badge, Button, Card, cx, Field, PageHeader, Select, Spinner, Stat } from "@/components/ui";
import { del, patch, post } from "@/lib/api";
import { athens, change, percent } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { CycleDetail, JournalData, JournalEntry, JournalGroup, JournalPending, JournalResult } from "@/lib/types";

export default function Page() {
  return (
    <Suspense fallback={<div className="flex justify-center py-20"><Spinner /></div>}>
      <JournalPage />
    </Suspense>
  );
}

const PAGE = 10;

type Draft = { trade: JournalPending } | "idea" | null;

const STATE: Record<JournalGroup["state"], { label: string; tone: "default" | "gain" | "loss" | "warn" }> = {
  early: { label: "νωρίς", tone: "default" },
  good: { label: "σου βγαίνει", tone: "gain" },
  bad: { label: "δεν σου βγαίνει", tone: "loss" },
  mixed: { label: "μισά μισά", tone: "warn" },
};
const VERDICT = { right: { label: "σωστή", tone: "gain" }, wrong: { label: "λάθος", tone: "loss" }, even: { label: "στάσιμη", tone: "default" } } as const;
const STATUS: Record<string, string> = {
  "WAIT FOR CONFIRMATION": "αναμονή επιβεβαίωσης",
  "POTENTIAL OPPORTUNITY": "πιθανή ευκαιρία",
  "STRONG RESEARCH CANDIDATE": "ισχυρός υποψήφιος",
  "HOLD / MONITOR": "παρακολούθηση",
  AVOID: "αποφυγή",
  "HIGH RISK": "υψηλό ρίσκο",
  "INSUFFICIENT DATA": "ανεπαρκή δεδομένα",
};

const actionTone = (a: string) => (a === "buy" ? "gain" : a === "sell" ? "warn" : "default");

function IdeaForm({ options, start, onSave, onCancel }: { options: JournalData["options"]; start: string; onSave: (body: object) => Promise<void>; onCancel: () => void }) {
  const latest = useApi<CycleDetail | null>("/api/research/cycles/latest");
  const assets = [...(latest.data?.candidates_list ?? []), ...(latest.data?.analysed_list ?? [])].filter((a) => a.candle_pair).sort((a, b) => a.symbol.localeCompare(b.symbol));
  const [action, setAction] = useState("skip");
  const [coin, setCoin] = useState(start);
  // Opened from a coin the latest research did not analyse: it cannot be measured, so it is not picked in silence.
  const missing = latest.data !== null && coin !== "" && !assets.some((a) => a.coingecko_id === coin);
  return (
    <ThoughtForm
      options={options}
      ready={coin !== "" && latest.data !== null && !missing}
      submitLabel="Αποθήκευση"
      onCancel={onCancel}
      onSubmit={(t) => onSave({ ...t, source: "idea", action, coingecko_id: coin })}
      before={
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Τι αποφάσισες;">
            <Select value={action} onChange={(e) => setAction(e.target.value)}>
              <option value="skip">Να μην αγοράσω</option>
              <option value="hold">Να κρατήσω αυτό που έχω</option>
            </Select>
          </Field>
          <Field label="Νόμισμα" hint={latest.error ?? (latest.data !== null || latest.loading ? "Όσα ανέλυσε η τελευταία έρευνα, για να μπορούν να μετρηθούν." : "Τρέξε πρώτα μια έρευνα.")}>
            <Select value={coin} onChange={(e) => setCoin(e.target.value)}>
              <option value="">Διάλεξε νόμισμα</option>
              {coin && !assets.some((a) => a.coingecko_id === coin) && <option value={coin}>{coin}{missing && " (δεν το ανέλυσε η τελευταία έρευνα)"}</option>}
              {assets.map((a) => (
                <option key={a.coingecko_id} value={a.coingecko_id}>{a.symbol} · {a.name}</option>
              ))}
            </Select>
          </Field>
        </div>
      }
    />
  );
}

function Result({ r, own }: { r: JournalResult; own: boolean }) {
  return (
    <div className={cx("min-w-0 rounded-lg border p-3", own ? "border-gold-600/60" : "border-ink-700")}>
      <div className="flex flex-wrap items-center justify-between gap-1 text-xs text-ink-400">
        <span>{r.days} ημέρες</span>
        {r.verdict && <Badge tone={VERDICT[r.verdict].tone}>{VERDICT[r.verdict].label}</Badge>}
      </div>
      {r.status === "done" ? (
        <>
          <div className="mt-1 text-lg font-semibold"><Pct v={r.return_pct} /></div>
          <div className="text-xs text-ink-400">{r.btc_pct === null || r.btc_pct === undefined ? "η τιμή, σε ευρώ" : <>BTC στο ίδιο διάστημα {change(r.btc_pct)}</>}</div>
        </>
      ) : (
        <div className="mt-1 text-sm text-ink-300">{r.status === "waiting" ? <>στις {athens(r.due_at)}</> : <>Άγνωστο. {r.reason}</>}</div>
      )}
    </div>
  );
}

function Entry({ e, options, onChanged }: { e: JournalEntry; options: JournalData["options"]; onChanged: () => void }) {
  const [mode, setMode] = useState<"edit" | "lesson" | null>(null);
  const [lesson, setLesson] = useState(e.lesson ?? "");
  const act = useAction();
  const save = async (body: object) => {
    await patch(`/api/journal/${e.id}`, body);
    setMode(null);
    onChanged();
  };
  const start: Thought = { reasons: e.reasons, confidence: e.confidence, horizon_days: e.horizon_days, text: e.text, against: e.against };
  return (
    <li className="border-t border-ink-800 py-4 first:border-t-0 first:pt-0">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={actionTone(e.action)}>{options.actions[e.action]}</Badge>
        <span className="font-medium">
          {e.coingecko_id ? <Link href={`/asset?id=${encodeURIComponent(e.coingecko_id)}`} className="hover:text-gold-300">{e.symbol}</Link> : e.symbol}
        </span>
        {e.source === "paper" && <Badge>εικονική</Badge>}
        <span className="text-xs text-ink-400">{athens(e.decided_at)} · σιγουριά {options.confidence[e.confidence].toLowerCase()}</span>
      </div>
      <div className="mt-2 text-sm text-ink-200">{e.reasons.map((r) => options.reasons[r]).join(" · ")}</div>
      {e.text && <p className="mt-1 whitespace-pre-line break-words text-sm text-ink-100">{e.text}</p>}
      {e.against && <p className="mt-1 whitespace-pre-line break-words text-sm text-ink-300"><span className="text-ink-400">Θα ήταν λάθος αν: </span>{e.against}</p>}
      {e.system?.status && (
        <p className="mt-1 text-xs text-ink-400">
          Η έρευνα εκείνη τη στιγμή: {STATUS[e.system.status] ?? e.system.status}{e.system.score !== null && `, σκορ ${e.system.score}`}
          {e.system.btc_trend === "below" && ", Bitcoin κάτω από τον EMA200"}{e.system.btc_trend === "above" && ", Bitcoin πάνω από τον EMA200"}.
        </p>
      )}
      <div className="mt-3 grid gap-2 sm:grid-cols-3">
        {e.results.map((r) => <Result key={r.days} r={r} own={r.days === e.horizon_days} />)}
      </div>
      {e.lesson && mode !== "lesson" && <p className="mt-3 whitespace-pre-line break-words border-l-2 border-gold-600 pl-3 text-sm text-ink-100">{e.lesson}</p>}
      {(e.not_counted || e.trade_deleted) && (
        <p className="mt-2 text-xs text-warn">
          {e.trade_deleted && "Η κίνηση διαγράφηκε, η σκέψη έμεινε. "}
          {e.not_counted && `Δεν μπαίνει στα στατιστικά: ${e.not_counted}`}
        </p>
      )}
      {mode === "edit" && (
        <div className="mt-4 rounded-lg border border-ink-700 p-4">
          <ThoughtForm options={options} start={start} submitLabel="Αποθήκευση" onSubmit={save} onCancel={() => setMode(null)} />
        </div>
      )}
      {mode === "lesson" && (
        <div className="mt-4 space-y-3 rounded-lg border border-ink-700 p-4">
          <TextBox label="Τι έμαθες;" value={lesson} onChange={setLesson} placeholder="Μια πρόταση που θα ήθελες να θυμάσαι την επόμενη φορά" />
          <div className="flex gap-2">
            <Button disabled={act.busy} onClick={() => act.run(() => save({ lesson }))}>Αποθήκευση</Button>
            <Button variant="ghost" onClick={() => { setMode(null); setLesson(e.lesson ?? ""); act.setError(null); }}>Άκυρο</Button>
          </div>
        </div>
      )}
      {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
      {mode === null && (
        <div className="mt-3 flex flex-wrap gap-2">
          <Button variant="ghost" className="px-2.5 py-1 text-xs" onClick={() => setMode("lesson")}>{e.lesson ? "Αλλαγή του τι έμαθες" : "Τι έμαθες;"}</Button>
          {e.editable && <Button variant="ghost" className="px-2.5 py-1 text-xs" onClick={() => setMode("edit")}>Διόρθωση</Button>}
          <Button
            variant="danger"
            className="px-2.5 py-1 text-xs"
            disabled={act.busy}
            onClick={() => {
              if (window.confirm("Να διαγραφεί η σκέψη σου για αυτή την απόφαση; Η κίνηση στο χαρτοφυλάκιο δεν αλλάζει.")) void act.run(async () => { await del(`/api/journal/${e.id}`); onChanged(); });
            }}
          >
            Διαγραφή
          </Button>
        </div>
      )}
    </li>
  );
}

function Groups({ rows, names }: { rows: JournalGroup[]; names: Record<string, string> }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[520px] text-sm">
        <thead className="text-xs text-ink-400">
          <tr className="text-left">
            <th className="py-1.5 pr-3 font-medium">Λόγος</th>
            <th className="py-1.5 pr-3 text-right font-medium">Σωστές</th>
            <th className="py-1.5 pr-3 text-right font-medium">Λάθος</th>
            <th className="py-1.5 pr-3 text-right font-medium">Μέση κίνηση</th>
            <th className="py-1.5 pr-3 text-right font-medium">Σε σχέση με BTC</th>
            <th className="py-1.5 text-right font-medium">Μέχρι τώρα</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((g) => (
            <tr key={g.key} className="border-t border-ink-800">
              <td className="py-1.5 pr-3">{names[g.key]}</td>
              <td className="py-1.5 pr-3 text-right tabular-nums">{g.right}</td>
              <td className="py-1.5 pr-3 text-right tabular-nums">{g.wrong}</td>
              <td className="py-1.5 pr-3 text-right"><Pct v={g.avg_move_pct} /></td>
              <td className="py-1.5 pr-3 text-right"><Pct v={g.avg_vs_btc_pct} /></td>
              <td className="py-1.5 text-right"><Badge tone={STATE[g.state].tone}>{STATE[g.state].label}</Badge></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function JournalPage() {
  const params = useSearchParams();
  const page = useApi<JournalData>("/api/journal");
  const { data, loading, reload } = page;
  const [draft, setDraft] = useState<Draft | undefined>(undefined);
  const [show, setShow] = useState("all");
  const [limit, setLimit] = useState(PAGE);
  const [saved, setSaved] = useState(false);

  if (loading && !data) return <div className="flex justify-center py-20"><Spinner /></div>;
  if (!data) return <LoadFailed of={page} />;
  const { options, stats: s, pending } = data;
  // Opened from a trade page: that trade is already picked, until the owner picks something else.
  const linked = pending.find((p) => String(p.trade_id) === params.get(p.source));
  const idea = params.get("skip") ?? "";
  const open: Draft = draft === undefined ? (linked ? { trade: linked } : idea ? "idea" : null) : draft;
  const entries = data.entries.filter((e) => show === "all" || e.source === show);

  const save = async (body: object) => {
    await post("/api/journal", body);
    setSaved(true);
    setDraft(null);
    await reload();
  };
  const pick = (d: Draft) => {
    setSaved(false);
    setDraft(d);
  };

  return (
    <>
      <PageHeader
        title="Ημερολόγιο αποφάσεων"
        subtitle="Γράφεις γιατί αγόρασες, πούλησες ή έμεινες έξω. Μετά από 7, 30 και 90 ημέρες βλέπεις ποιες σκέψεις σου βγήκαν σωστές."
        actions={<Button variant="ghost" onClick={() => pick("idea")}>Αποφάσισα να μην κάνω κίνηση</Button>}
      />
      <Stale of={page} />
      {saved && <div className="mb-4"><Alert tone="success">Αποθηκεύτηκε. Μπορείς να το διορθώσεις για 24 ώρες, μετά κλειδώνει.</Alert></div>}

      {open !== null && (
        <Card
          className="mb-6"
          title={open === "idea" ? "Απόφαση χωρίς κίνηση" : `${options.actions[open.trade.action]} ${open.trade.symbol}${open.trade.source === "paper" ? " (εικονική)" : ""}`}
          subtitle={open === "idea" ? "Και αυτές μετράνε: δείχνουν αν καλά έκανες και περίμενες." : athens(open.trade.decided_at)}
        >
          {open === "idea" ? (
            <IdeaForm options={options} start={idea} onSave={save} onCancel={() => pick(null)} />
          ) : (
            <ThoughtForm
              key={`${open.trade.source}:${open.trade.trade_id}`}
              options={options}
              start={EMPTY}
              submitLabel="Αποθήκευση"
              onCancel={() => pick(null)}
              onSubmit={(t) => save({ ...t, source: open.trade.source, trade_id: open.trade.trade_id })}
            />
          )}
        </Card>
      )}

      {pending.length > 0 && (
        <Card className="mb-6" title="Κινήσεις χωρίς σκεπτικό" subtitle="Μετράει στα στατιστικά μόνο αν γραφτεί μέσα σε 48 ώρες, πριν φανεί πού πάει η τιμή.">
          <ul className="space-y-2 text-sm">
            {pending.map((p) => {
              const late = p.counts_until < new Date().toISOString();
              return (
                <li key={`${p.source}:${p.trade_id}`} className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  <Badge tone={actionTone(p.action)}>{options.actions[p.action]}</Badge>
                  <span className="font-medium">{p.symbol}</span>
                  <span className="text-xs text-ink-400">
                    {athens(p.decided_at)}{p.source === "paper" && " · εικονική"} · {late ? "πέρασαν οι 48 ώρες, γράφεται μόνο για να το θυμάσαι" : `μετράει έως ${athens(p.counts_until)}`}
                  </span>
                  <Button variant="ghost" className="ml-auto px-2.5 py-1 text-xs" onClick={() => pick({ trade: p })}>Γράψε γιατί</Button>
                </li>
              );
            })}
          </ul>
        </Card>
      )}

      {data.entries.length === 0 ? (
        <Card title="Πώς δουλεύει">
          <ul className="space-y-2 text-sm text-ink-300">
            <li>Μετά από κάθε αγορά ή πώληση, αληθινή ή εικονική, διαλέγεις τον λόγο και πόσο σίγουρη ήταν η σκέψη.</li>
            <li>Το πρώτο 24ωρο διορθώνεται. Μετά κλειδώνει, ώστε να μην αλλάζει αφού φανεί το αποτέλεσμα.</li>
            <li>Στη μέρα που διάλεξες βλέπεις τι έκανε η τιμή σε ευρώ, δίπλα στο Bitcoin, και σημειώνεις τι έμαθες.</li>
            <li>Με τον καιρό φαίνεται ποιοι λόγοι σου βγαίνουν και ποιοι όχι.</li>
          </ul>
          <p className="mt-3 text-xs text-ink-400">Όλα μένουν κρυπτογραφημένα στον υπολογιστή σου και δεν στέλνονται σε AI.</p>
        </Card>
      ) : (
        <>
          <Card className="mb-6" title="Τι δείχνουν μέχρι τώρα">
            <div className="mb-4 space-y-1.5 text-sm text-ink-100">{s.lines.map((l) => <p key={l}>{l}</p>)}</div>
            <div className="mb-4 grid gap-3 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
              <Stat label="Σωστές" value={percent(s.total.right_pct)} hint={`${s.total.right} ${s.total.right === 1 ? "σωστή" : "σωστές"}, ${s.total.wrong} λάθος, ${s.total.even} ${s.total.even === 1 ? "στάσιμη" : "στάσιμες"}`} tone="gold" />
              <Stat label="Μέση κίνηση" value={<Pct v={s.total.avg_move_pct} />} hint="Προς τη μεριά της απόφασης, σε ευρώ" />
              <Stat label="Σε σχέση με BTC" value={<Pct v={s.total.avg_vs_btc_pct} />} hint="Πάνω από 0: η επιλογή νομίσματος βοήθησε" />
              <Stat label="Περιμένουν" value={s.waiting} hint={s.next_at ? `Η επόμενη ${athens(s.next_at)}` : "Καμία σε αναμονή"} />
            </div>
            {s.by_reason.length > 0 && <Groups rows={s.by_reason} names={options.reasons} />}
            <p className="mt-3 text-xs text-ink-400">
              Σωστή: η τιμή ανέβηκε μετά από αγορά ή έπεσε μετά από πώληση, πάνω από {change(options.even_pct).replace("+", "")}. Μια καλή σκέψη μπορεί να βγει λάθος και μια κακή σωστή,
              γι&apos; αυτό δεν βγαίνει συμπέρασμα πριν από {s.min_n} αποφάσεις ανά λόγο.
              {s.not_counted > 0 && ` Εκτός στατιστικών: ${s.not_counted}.`}
            </p>
          </Card>
          <Card
            title="Οι αποφάσεις σου"
            actions={
              <Select className="w-40" value={show} onChange={(e) => { setShow(e.target.value); setLimit(PAGE); }} aria-label="Ποιες να φαίνονται">
                <option value="all">Όλες</option>
                <option value="real">Αληθινές</option>
                <option value="paper">Εικονικές</option>
                <option value="idea">Χωρίς κίνηση</option>
              </Select>
            }
          >
            {entries.length === 0 ? (
              <p className="text-sm text-ink-400">Καμία τέτοια απόφαση ακόμα.</p>
            ) : (
              <>
                <ul>{entries.slice(0, limit).map((e) => <Entry key={e.id} e={e} options={options} onChanged={reload} />)}</ul>
                {entries.length > limit && (
                  <Button variant="ghost" onClick={() => setLimit(limit + PAGE)}>Παλιότερες ({entries.length - limit})</Button>
                )}
              </>
            )}
          </Card>
        </>
      )}
      <p className="mt-4 text-xs text-ink-400">Το ημερολόγιο δεν προτείνει αγορές και δεν αλλάζει κανένα όριο προστασίας.</p>
    </>
  );
}
