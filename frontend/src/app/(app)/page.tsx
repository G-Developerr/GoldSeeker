"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, type ReactNode, useState } from "react";
import { AgentAvatar } from "@/components/agent";
import { DataState } from "@/components/data-state";
import { Pct } from "@/components/learning";
import { ScanLive } from "@/components/scan-live";
import { Alert, Badge, Button, Card, cx, Spinner } from "@/components/ui";
import { Area, Ring, Segments } from "@/components/visual";
import { handOver } from "@/lib/ask";
import { athens, athensLocal, change, count, money, percent, price, spent } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { ASSET_STATUS, CAP_REASON, PHASE_LABEL } from "@/lib/labels";
import type { FinanceSummary, HealthReport, ResearchSchedule, SpendOverview, TodayCoin, TodayGoal, TodayOverview, TodayStep, Venue } from "@/lib/types";

const HEALTH: Record<string, { label: string; dot: string }> = {
  ok: { label: "Όλα εντάξει", dot: "bg-gain" },
  warning: { label: "Θέλει προσοχή", dot: "bg-warn" },
  critical: { label: "Πρόβλημα", dot: "bg-loss" },
  unknown: { label: "Λίγα στοιχεία ακόμα", dot: "bg-ink-500" },
};

const ASK = ["Τι να κάνω σήμερα;", "Πώς πάνε οι στόχοι μου;", "Γιατί κινήθηκε το BTC;"];

const COIN_STATE: Record<TodayCoin["state"], { ring: string; label: string }> = {
  alert: { ring: "border-loss", label: "ειδοποίηση" },
  warn: { ring: "border-warn", label: "προσοχή" },
  signal: { ring: "border-gold-500", label: "υποψήφιο της έρευνας" },
  calm: { ring: "border-ink-600", label: "τίποτα ιδιαίτερο" },
};
const COIN_KIND: Record<TodayCoin["kinds"][number], string> = { real: "το έχεις", paper: "εικονικό", watch: "στη λίστα σου", market: "αγορά" };

function greeting(now: string): string {
  const h = Number(athensLocal(new Date(now)).slice(11, 13));
  return h >= 5 && h < 13 ? "Καλημέρα" : "Καλησπέρα";
}

function AskBox() {
  const router = useRouter();
  const [text, setText] = useState("");
  const ask = (q: string) => {
    if (!q.trim()) return;
    handOver(q.trim());
    router.push("/agent");
  };
  return (
    <div className="enter rounded-xl border border-ink-700 bg-linear-to-br from-ink-850 to-ink-900 p-4">
      <form
        className="flex items-center gap-3"
        onSubmit={(e: FormEvent) => {
          e.preventDefault();
          ask(text);
        }}
      >
        <AgentAvatar size={36} />
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={2000}
          aria-label="Ερώτηση στον βοηθό"
          placeholder="Τι θέλεις να μάθεις σήμερα;"
          className="min-w-0 flex-1 bg-transparent py-2 text-sm text-ink-100 placeholder:text-ink-400 focus:outline-none"
        />
        <Button type="submit" disabled={!text.trim()}>Ρώτα</Button>
      </form>
      <div className="mt-3 flex flex-wrap gap-2">
        {ASK.map((q) => (
          <button key={q} type="button" onClick={() => ask(q)} className="rounded-full border border-ink-700 px-3 py-1 text-xs text-ink-300 hover:border-gold-500 hover:text-gold-300">
            {q}
          </button>
        ))}
      </div>
    </div>
  );
}

function Coins({ coins }: { coins: TodayCoin[] }) {
  if (coins.length === 0) return null;
  return (
    <ul className="enter flex gap-4 overflow-x-auto pb-2" aria-label="Τα νομίσματά σου">
      {coins.map((c) => {
        const st = COIN_STATE[c.state];
        const about = `${c.name}, ${c.kinds.map((k) => COIN_KIND[k]).join(", ")}. ${c.note ?? st.label}`;
        const body = (
          <>
            <span className={cx("mx-auto grid h-14 w-14 place-items-center rounded-full border-2 bg-ink-850 text-xs font-semibold", st.ring)}>{c.symbol.slice(0, 5)}</span>
            <span className="mt-1.5 block text-xs"><Pct v={c.change_24h_pct} /></span>
            <span className="block truncate text-[11px] text-ink-400">{c.note ? st.label : COIN_KIND[c.kinds[0]]}</span>
          </>
        );
        return (
          <li key={c.coingecko_id ?? c.symbol} className="w-20 shrink-0 text-center">
            {c.coingecko_id ? (
              <Link href={`/asset?id=${encodeURIComponent(c.coingecko_id)}`} title={about} aria-label={`${about}. 24 ώρες ${change(c.change_24h_pct)}`} className="block rounded-lg hover:opacity-80">{body}</Link>
            ) : (
              <span title={about}>{body}</span>
            )}
          </li>
        );
      })}
    </ul>
  );
}

const DOT: Record<TodayStep["level"], string> = { urgent: "bg-loss", todo: "bg-gold-500", info: "bg-ink-500" };

function Steps({ steps }: { steps: TodayStep[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? steps : steps.slice(0, 4);
  return (
    <Card title="Για σήμερα" subtitle={steps.some((s) => s.level !== "info") ? "Με σειρά σημασίας." : undefined}>
      {!steps.some((s) => s.level !== "info") && (
        <p className="mb-3 text-sm text-ink-200">Δεν χρειάζεται να κάνεις τίποτα. Και το να περιμένεις είναι απόφαση.</p>
      )}
      <ul className="space-y-3">
        {shown.map((s) => (
          <li key={s.text} className="flex items-start gap-3 text-sm">
            <span className={cx("mt-1.5 h-2 w-2 shrink-0 rounded-full", DOT[s.level])} aria-hidden />
            <span className="min-w-0 flex-1 break-words text-ink-200">{s.level === "urgent" && <b className="text-loss">Τώρα: </b>}{s.text}</span>
            <Link href={s.link} className="shrink-0 text-xs text-gold-300 hover:underline">{s.cta} →</Link>
          </li>
        ))}
      </ul>
      {steps.length > 4 && (
        <button type="button" onClick={() => setAll(!all)} className="mt-3 text-xs text-ink-400 hover:text-gold-300">
          {all ? "Λιγότερα" : `Ακόμα ${steps.length - 4}`}
        </button>
      )}
    </Card>
  );
}

function Goal({ g, wide }: { g: TodayGoal; wide: boolean }) {
  return (
    <Link href={g.link} className={cx("enter flex items-center gap-4 rounded-xl border border-ink-700 bg-linear-to-br from-gold-500/8 to-transparent p-4 hover:-translate-y-0.5 hover:border-gold-600", wide && "xl:col-span-2")}>
      <Ring pct={g.pct} label={g.label} size={72} />
      <span className="min-w-0 flex-1">
        <span className="block text-xs text-ink-400">{g.label}</span>
        <span className="block text-base font-semibold tabular-nums text-ink-100">
          {g.unit === "%" ? `${g.value}%` : `${g.value} από ${g.target}`}
          {g.unit !== "%" && g.key !== "safety" && <span className="text-xs font-normal text-ink-400"> {g.unit}</span>}
        </span>
        <span className="my-2 block"><Segments value={g.value} target={g.target} /></span>
        <span className="block text-xs text-ink-300">{g.text}</span>
      </span>
    </Link>
  );
}

function Tile({ href, label, value, hint, children }: { href: string; label: string; value: ReactNode; hint: ReactNode; children?: ReactNode }) {
  return (
    <Link href={href} className="enter flex min-w-0 flex-col rounded-xl border border-ink-700 bg-linear-to-b from-ink-850 to-ink-900 p-4 hover:-translate-y-0.5 hover:border-gold-600">
      <span className="text-[11px] uppercase tracking-wider text-ink-400">{label}</span>
      <span className="mt-1 break-words text-base font-semibold tabular-nums text-ink-100 min-[360px]:text-xl">{value}</span>
      <span className="mt-0.5 text-xs text-ink-400">{hint}</span>
      <span className="mt-auto block pt-2">{children}</span>
    </Link>
  );
}

const tone = (v: number | null | undefined) => (v === null || v === undefined || Math.abs(v) < 0.05 ? "gold" : v > 0 ? "gain" : "loss");

function Tiles({ t }: { t: TodayOverview }) {
  const { paper, portfolio, btc } = t.cards;
  const s = t.streak;
  return (
    <div className="grid grid-cols-2 gap-3">
      <Tile
        href="/journal"
        label="Σερί πειθαρχίας"
        value={s.days === null ? "—" : `${s.days} ${s.days === 1 ? "ημέρα" : "ημέρες"}`}
        hint={s.best !== null && s.days !== null && s.best > s.days ? `Το καλύτερό σου: ${s.best}. ${s.text}` : s.text}
      />
      <Tile
        href="/asset?id=bitcoin"
        label="Bitcoin"
        value={btc ? price(btc.price_eur) : "—"}
        hint={btc ? <><Pct v={btc.change_7d_pct} /> σε 7 ημέρες{btc.trend === "below" ? " · πτωτική τάση" : btc.trend === "above" ? " · ανοδική τάση" : ""}</> : "Θα φανεί μετά την πρώτη σάρωση"}
      >
        {btc && <Area points={btc.series} tone={tone(btc.change_7d_pct)} />}
      </Tile>
      <Tile
        href="/paper"
        label="Paper trading"
        value={paper ? money(paper.equity_eur) : "Δεν ξεκίνησε"}
        hint={paper ? <><Pct v={paper.return_pct} /> από την αρχή · {paper.updated_at ? athens(paper.updated_at) : "χωρίς τιμή ακόμα"}</> : "Ψεύτικα χρήματα, αληθινές τιμές"}
      >
        {paper && <Area points={paper.series} tone={tone(paper.return_pct)} />}
      </Tile>
      <Tile
        href="/portfolio"
        label="Χαρτοφυλάκιο"
        value={portfolio ? money(portfolio.value_eur) : "Κενό"}
        hint={portfolio ? <><Pct v={portfolio.unrealized_pct} /> στις ανοιχτές θέσεις{portfolio.stale && " · παλιές τιμές"}</> : "Οι αληθινές σου κινήσεις"}
      >
        {portfolio && <Area points={portfolio.series} tone={tone(portfolio.series.length > 1 ? (portfolio.series[portfolio.series.length - 1] / portfolio.series[0] - 1) * 100 : null)} />}
      </Tile>
    </div>
  );
}

function Moved({ moved, isNew }: { moved: number | null; isNew: boolean }) {
  if (isNew) return <span className="text-xs text-gold-300">νέο</span>;
  if (moved === null) return null;
  if (moved === 0) return <span className="text-xs text-ink-400" aria-label="ίδια θέση">=</span>;
  return (
    <span className={cx("text-xs tabular-nums", moved > 0 ? "text-gain" : "text-loss")} aria-label={moved > 0 ? `ανέβηκε ${count(moved, "θέση", "θέσεις")}` : `έπεσε ${count(-moved, "θέση", "θέσεις")}`}>
      {moved > 0 ? "▲" : "▼"} {Math.abs(moved)}
    </span>
  );
}

function Ranking({ r }: { r: TodayOverview["ranking"] }) {
  return (
    <Card title="Κατάταξη της έρευνας" subtitle={r.compared_at ? `Σε σχέση με ${athens(r.compared_at)}` : "Τα υψηλότερα τεχνικά σκορ τώρα"} actions={<Link href="/research" className="text-xs text-gold-400 hover:underline">Όλα</Link>}>
      {r.rows.length === 0 ? (
        <p className="text-sm text-ink-400">Θα γεμίσει μετά την πρώτη ολοκληρωμένη σάρωση.</p>
      ) : (
        <>
          <ol className="space-y-1">
            {r.rows.map((x) => (
              <li key={x.coingecko_id}>
                <Link href={`/asset?id=${encodeURIComponent(x.coingecko_id)}`} className={cx("flex items-center gap-3 rounded-lg px-2 py-1.5 text-sm hover:bg-ink-800", x.place === 1 && "bg-gold-500/10")}>
                  <span className={cx("grid h-6 w-6 shrink-0 place-items-center rounded-full border text-xs", x.place <= 3 ? "border-gold-500 text-gold-300" : "border-ink-600 text-ink-300")}>{x.place}</span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{x.symbol} <Moved moved={x.moved} isNew={x.is_new} /></span>
                    <span className="block truncate text-xs text-ink-400">{x.status ? ASSET_STATUS[x.status]?.label ?? x.status : x.name}</span>
                  </span>
                  <span className="text-right">
                    <span className="block font-semibold tabular-nums text-gold-300">{x.score}</span>
                    <span className="block text-xs"><Pct v={x.change_7d_pct} /></span>
                  </span>
                </Link>
              </li>
            ))}
          </ol>
          <p className="mt-3 text-xs text-ink-400">Τεχνικό σκορ από 0 έως 100 και κίνηση 7 ημερών. Πρώτη θέση δεν σημαίνει «αγόρασε».</p>
        </>
      )}
    </Card>
  );
}

function Limits({ s }: { s: FinanceSummary }) {
  const rows: [string, ReactNode, string][] = [
    ["Όριο κρυπτό / μήνα", money(s.crypto_monthly_cap), CAP_REASON[s.crypto_cap_reason] ?? s.crypto_cap_reason],
    ["Μέγιστη ζημιά / μήνα", money(s.max_monthly_loss), "Σκληρό όριο, δεν παρακάμπτεται"],
    ["Περίσσευμα μήνα", money(s.disposable_income), `Αποταμίευση ${money(s.savings_monthly)}`],
    ["Πάγωμα νέων θέσεων", percent(s.limits.drawdown_freeze_pct, true), `Σε πτώση. Έως ${s.limits.max_open_positions} θέσεις, ρίσκο ${percent(s.limits.max_risk_per_position_pct, true)} η καθεμία`],
  ];
  return (
    <Card title="Τα όριά σου" actions={<Badge tone={PHASE_LABEL[s.phase].tone}>{PHASE_LABEL[s.phase].label}</Badge>}>
      <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
        {rows.map(([k, v, hint]) => (
          <div key={k}>
            <dt className="text-xs text-ink-400">{k}</dt>
            <dd className="mt-0.5 text-lg font-semibold tabular-nums">{v}</dd>
            <dd className="text-xs text-ink-400">{hint}</dd>
          </div>
        ))}
      </dl>
      {s.warnings.length > 0 && (
        <div className="mt-4 space-y-2">
          {s.warnings.map((w) => <Alert key={w.code} tone={w.severity}>{w.message_el}</Alert>)}
        </div>
      )}
    </Card>
  );
}

function SystemStrip() {
  const health = useApi<HealthReport>("/api/system/health-report");
  const spend = useApi<SpendOverview>("/api/spend/overview");
  const schedule = useApi<ResearchSchedule>("/api/research/schedule");
  const venues = useApi<{ mode: string; venues: Venue[] }>("/api/venues");
  const h = health.data;
  const item = "flex min-w-0 flex-col rounded-lg px-2 py-1 hover:bg-ink-800";
  const show = (of: { error: string | null; loading: boolean }, v: ReactNode) => (v !== undefined && v !== null ? v : of.error ? "Δεν φορτώθηκε" : of.loading ? "…" : "—");
  return (
    <Card>
      <div className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <Link href="/health" className={item}>
          <span className="text-xs text-ink-400">Υγεία συστήματος</span>
          <span className="flex items-center gap-2">{h && <span className={cx("h-2 w-2 rounded-full", HEALTH[h.status].dot)} aria-hidden />}{show(health, h && HEALTH[h.status].label)}</span>
        </Link>
        <Link href="/research" className={item}>
          <span className="text-xs text-ink-400">Επόμενη σάρωση</span>
          <span>{show(schedule, schedule.data && (schedule.data.enabled ? athens(schedule.data.next_run_at) : "Μόνο με το χέρι"))}</span>
        </Link>
        <Link href="/rule-1" className={item}>
          <span className="text-xs text-ink-400">Έξοδα του μήνα</span>
          <span>{show(spend, spend.data && <>{spent(spend.data.total_spent_this_month_eur)}{spend.data.pending_requests.length > 0 && ` · ${spend.data.pending_requests.length} σε αναμονή`}</>)}</span>
        </Link>
        <Link href="/venues" className={item}>
          <span className="text-xs text-ink-400">Πλατφόρμα</span>
          <span className="truncate">{show(venues, venues.data && (venues.data.venues.find((v) => v.is_active)?.name ?? "Καμία ενεργή"))}</span>
        </Link>
      </div>
    </Card>
  );
}

export default function OverviewPage() {
  const today = useApi<TodayOverview>("/api/today");
  const summary = useApi<FinanceSummary | null>("/api/finance/summary");
  if (today.loading && !today.data) return <div className="flex justify-center py-20"><Spinner /></div>;
  const t = today.data;
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold text-ink-100">{t ? greeting(t.generated_at) : "Επισκόπηση"}</h1>
      <AskBox />
      <ScanLive onFinished={today.reload} />
      <DataState of={today}>
        {(d) => (
          <>
            <Coins coins={d.coins} />
            <div className="mt-6 grid gap-6 lg:grid-cols-5">
              <div className="min-w-0 space-y-6 lg:col-span-3">
                <Steps steps={d.steps} />
                <section aria-label="Οι στόχοι σου" className="grid gap-3 xl:grid-cols-2">
                  {d.goals.map((g, i) => <Goal key={g.key} g={g} wide={d.goals.length % 2 === 1 && i === d.goals.length - 1} />)}
                </section>
              </div>
              <div className="min-w-0 space-y-6 lg:col-span-2">
                <Tiles t={d} />
                <Ranking r={d.ranking} />
              </div>
            </div>
          </>
        )}
      </DataState>
      <DataState of={summary}>{(s) => <Limits s={s} />}</DataState>
      <SystemStrip />
    </div>
  );
}
