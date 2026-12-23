"use client";

import { athens, change, number1, shortDay } from "@/lib/format";
import type { Fundamentals, NewsItem, RedFlag, SupplyYear } from "@/lib/types";
import { Alert, Badge, Card, cx } from "./ui";

const usd = new Intl.NumberFormat("el-GR", { style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 2 });
const eurCompact = new Intl.NumberFormat("el-GR", { style: "currency", currency: "EUR", notation: "compact", maximumFractionDigits: 2 });
const qty = new Intl.NumberFormat("el-GR", { notation: "compact", maximumFractionDigits: 2 });

const fmt = {
  usd: (v: number | null | undefined) => (v == null ? "—" : usd.format(v)),
  eur: (v: number | null | undefined) => (v == null ? "—" : eurCompact.format(v)),
  qty: (v: number | null | undefined) => (v == null ? "—" : qty.format(v)),
};

function Supply({ s }: { s: SupplyYear }) {
  const last = s.jumps.at(-1);
  return (
    <>
      <Row k={s.days >= 360 ? "Νέα νομίσματα σε έναν χρόνο" : `Νέα νομίσματα σε ${s.days} ημέρες`} v={s.recount ? "Άλλαξε ο τρόπος μέτρησης" : change(s.change_1y_pct)} hint="Όσο πιο γρήγορα μεγαλώνει η προσφορά, τόσο περισσότερη ζήτηση χρειάζεται για να μείνει η τιμή ίδια" />
      {last && <Row k="Τελευταία απότομη αύξηση" v={`${change(last.pct)} στις ${shortDay(last.day)}`} />}
      {s.next_day && <Row k="Επόμενη, αν κρατήσει ο ρυθμός" v={`γύρω στις ${shortDay(s.next_day)}, περίπου ${change(s.next_pct)}`} hint={`Εκτίμηση: μέχρι τώρα γίνεται κάθε ${s.every_days} ημέρες. Δεν είναι ανακοίνωση`} />}
    </>
  );
}

export function RedFlags({ flags }: { flags: RedFlag[] }) {
  if (flags.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {flags.map((f) => (
        <Badge key={f.code} tone={f.severity === "critical" ? "loss" : "warn"}>
          {f.label}
        </Badge>
      ))}
    </div>
  );
}

function Row({ k, v, hint }: { k: string; v: string; hint?: string }) {
  return (
    <div className="flex justify-between gap-3 border-b border-ink-800 py-1.5 text-sm last:border-0">
      <dt className="text-ink-400" title={hint}>
        {k}
      </dt>
      <dd className="text-right tabular-nums">{v}</dd>
    </div>
  );
}

/** Breaches on record for the project itself (never for something that only has a similar name). */
function Hacks({ hacks }: { hacks: Fundamentals["hacks"] }) {
  if (!hacks) return <Row k="Παραβιάσεις ασφάλειας" v="Δεν απάντησε η πηγή" />;
  if (hacks.length === 0) return <Row k="Παραβιάσεις ασφάλειας" v="Καμία καταγεγραμμένη" />;
  return (
    <>
      {hacks.map((h) => (
        <div key={h.day + h.name} className="flex justify-between gap-3 border-b border-ink-800 py-1.5 text-sm last:border-0">
          <dt className="min-w-0 text-ink-400">
            Παραβίαση {shortDay(h.day)}
            <span className="block break-words text-xs">{h.name}</span>
          </dt>
          <dd className="shrink-0 text-right tabular-nums">{h.amount_usd == null ? "Άγνωστο ποσό" : fmt.usd(h.amount_usd)}</dd>
        </div>
      ))}
    </>
  );
}

export function FundamentalsView({ f }: { f: Fundamentals }) {
  const t = f.tokenomics;
  return (
    <div className="space-y-4">
      {f.red_flags.length > 0 && (
        <Card title="Κόκκινες σημαίες" subtitle="Μετράνε στο σκορ: οι προσοχές το χαμηλώνουν και οι κρίσιμες μπλοκάρουν την αναβάθμιση του νομίσματος.">
          <ul className="space-y-1.5 text-sm">
            {f.red_flags.map((r) => (
              <li key={r.code} className="flex gap-2.5">
                <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", r.severity === "critical" ? "bg-loss" : "bg-warn")} />
                <span>{r.label}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Tokenomics" subtitle="Προσφορά νομισμάτων και πιθανή «αραίωση».">
          <dl>
            <Row k="Σε κυκλοφορία" v={fmt.qty(t.circulating)} />
            <Row k="Συνολική προσφορά" v={fmt.qty(t.total)} />
            <Row k="Μέγιστη προσφορά" v={t.max == null ? "Χωρίς όριο / άγνωστη" : fmt.qty(t.max)} />
            <Row k="Κεφαλαιοποίηση" v={fmt.eur(t.market_cap_eur)} />
            <Row k="Πλήρως αραιωμένη αξία (FDV)" v={fmt.eur(t.fdv_eur)} hint="Αξία αν κυκλοφορούσαν όλα τα νομίσματα" />
            <Row k="FDV / Κεφαλαιοποίηση" v={t.fdv_to_mcap == null ? "—" : `${number1(t.fdv_to_mcap)}×`} hint="Από 3× και πάνω: πολλά νομίσματα θα κυκλοφορήσουν αργότερα (κόκκινη σημαία)" />
            <Row k="Κυκλοφορεί από το μέγιστο" v={t.circulating_pct_of_max == null ? "—" : `${number1(t.circulating_pct_of_max)}%`} />
            <Row
              k="Μεταβολή προσφοράς 30 ημ."
              v={
                t.supply_change_30d_pct != null
                  ? change(t.supply_change_30d_pct)
                  : t.supply_history_days >= 28
                    ? "Λείπει μέτρηση πριν από ~30 ημ."
                    : `Χρειάζεται ιστορικό (${t.supply_history_days}/30 ημ.)`
              }
              hint={f.supply ? "Από έναν χρόνο ημερήσιων στοιχείων του CoinGecko" : "Από δικές μας ημερήσιες μετρήσεις"}
            />
            {f.supply && <Supply s={f.supply} />}
          </dl>
          <p className="mt-2 text-[11px] text-ink-400">Επίσημο ημερολόγιο ξεκλειδωμάτων (unlocks) δεν υπάρχει δωρεάν. Δείχνουμε τι μπήκε ήδη στην κυκλοφορία και, όταν ο ρυθμός είναι σταθερός, πότε μάλλον ακολουθεί.</p>
        </Card>
        <Card title="DeFi δραστηριότητα" subtitle="DeFiLlama · ποσά σε δολάρια">
          {f.defi ? (
            <dl>
              <Row k={f.defi.kind === "chain" ? "Blockchain" : "Πρωτόκολλο"} v={f.defi.name} />
              <Row k="Κλειδωμένη αξία (TVL)" v={fmt.usd(f.defi.tvl_usd)} />
              <Row k="TVL 7 ημ." v={change(f.defi.tvl_change_7d_pct)} />
              <Row k="TVL 30 ημ." v={change(f.defi.tvl_change_30d_pct)} />
              <Row k="Χρεώσεις χρηστών 30 ημ." v={fmt.usd(f.defi.fees_30d_usd)} />
              <Row k="Έσοδα πρωτοκόλλου 30 ημ." v={fmt.usd(f.defi.revenue_30d_usd)} />
              <Hacks hacks={f.hacks} />
            </dl>
          ) : (
            <p className="text-sm text-ink-400">Δεν βρέθηκε στο DeFiLlama. Δεν είναι κακό σημάδι: πολλά νομίσματα (π.χ. πληρωμών) δεν έχουν TVL.</p>
          )}
        </Card>
        <Card title="Ανάπτυξη κώδικα" subtitle="Δημόσιο αποθετήριο GitHub">
          {f.github ? (
            <dl>
              <Row k="Αποθετήριο" v={f.github.repo} />
              <Row k="Τελευταία αλλαγή" v={athens(f.github.pushed_at)} />
              <Row k="Commits 4 εβδομάδες" v={f.github.commits_4w == null ? "—" : String(f.github.commits_4w)} />
              <Row k="Commits 12 μήνες" v={f.github.commits_52w == null ? "—" : String(f.github.commits_52w)} />
              <Row k="Αστέρια" v={fmt.qty(f.github.stars)} />
              {f.github.archived && <Row k="Κατάσταση" v="Αρχειοθετημένο" />}
            </dl>
          ) : f.github_repo ? (
            <p className="text-sm text-ink-400">
              Αποθετήριο {f.github_repo}: το GitHub δεν απάντησε αυτή τη φορά (δωρεάν όριο 60 ερωτήσεων/ώρα). Θα ξαναδοκιμάσει στην επόμενη ενημέρωση.
            </p>
          ) : (
            <p className="text-sm text-ink-400">Δεν δηλώνεται δημόσιο αποθετήριο κώδικα.</p>
          )}
        </Card>
      </div>
      {(f.description || f.categories.length > 0) && (
        <Card title="Τι είναι">
          {f.categories.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-1.5">
              {f.categories.slice(0, 8).map((c) => (
                <Badge key={c}>{c}</Badge>
              ))}
            </div>
          )}
          {f.description && <p className="text-sm leading-relaxed text-ink-300">{f.description}</p>}
          <p className="mt-2 text-[11px] text-ink-400">Περιγραφή από το CoinGecko, στα αγγλικά.</p>
        </Card>
      )}
      {f.errors.length > 0 && <Alert tone="warning">{`Κάποιες πηγές δεν απάντησαν: ${f.errors.join(", ")}. Τα αντίστοιχα στοιχεία λείπουν.`}</Alert>}
      <p className="text-[11px] text-ink-400">
        Ενημέρωση {athens(f.retrieved_at)}
        {f.stale ? " · παλιά στοιχεία" : ""} · Όταν μια πηγή δεν έχει στοιχείο, γράφουμε «—», ποτέ εκτίμηση.
      </p>
    </div>
  );
}

const TRUST_TONE = { official: "gain", several: "gain", single: "default", unconfirmed: "warn", opinion: "default", sponsored: "warn" } as const;

export function NewsList({ items, compact }: { items: NewsItem[]; compact?: boolean }) {
  if (items.length === 0) return <p className="text-sm text-ink-400">Καμία είδηση.</p>;
  return (
    <ul className="divide-y divide-ink-800">
      {items.map((n) => (
        <li key={n.id} className="py-3 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-center gap-2 text-[11px] text-ink-400">
            <span className="font-medium text-ink-300">{n.source_label}</span>
            <span>{athens(n.published_at)}</span>
            {n.trust.code !== "single" && (
              <span title={n.trust.also.length ? `Το ίδιο θέμα: ${n.trust.also.join(", ")}` : undefined}>
                <Badge tone={TRUST_TONE[n.trust.code]}>
                  {n.trust.code === "several" ? `Το γράφει και ${n.trust.also.join(", ")}` : n.trust.label}
                </Badge>
              </span>
            )}
            {n.symbols.map((s) => (
              <span key={s} className="rounded bg-ink-800 px-1.5 py-px text-ink-200">
                {s}
              </span>
            ))}
            {n.flags.map((f) => (
              <Badge key={f.code} tone="loss">
                {f.label}
              </Badge>
            ))}
          </div>
          <a href={n.url} target="_blank" rel="noopener noreferrer nofollow" className="mt-1 block font-medium text-ink-100 hover:text-gold-300">
            {n.title}
          </a>
          {!compact && n.summary && <p className="mt-1 line-clamp-2 text-sm text-ink-400">{n.summary}</p>}
        </li>
      ))}
    </ul>
  );
}
