"use client";

import Link from "next/link";
import { DataState } from "@/components/data-state";
import { StopStairs } from "@/components/guard";
import { Pct } from "@/components/learning";
import { Alert, Badge, Card, cx, PageHeader, Stat } from "@/components/ui";
import { athens, money, percent, price, shortDay } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Guard, GuardCoin } from "@/lib/types";

const STATE: Record<GuardCoin["state"], { label: string; tone: "gain" | "warn" | "loss" | "default" }> = {
  ok: { label: "Πάνω από το stop", tone: "gain" },
  near: { label: "Κοντά στο stop", tone: "warn" },
  broken: { label: "Έσπασε το stop", tone: "loss" },
  stale: { label: "Παλιά τιμή", tone: "warn" },
  stable: { label: "Σταθερό νόμισμα", tone: "default" },
  unknown: { label: "Χωρίς stop ακόμα", tone: "default" },
};

function Coin({ c }: { c: GuardCoin }) {
  const s = STATE[c.state];
  return (
    <article className={cx("enter lit min-w-0 rounded-xl border bg-ink-900/80 p-4", c.state === "broken" ? "border-loss/50" : c.state === "near" || c.state === "stale" ? "border-warn/50" : "border-ink-700")} aria-label={c.symbol}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-semibold text-ink-100">{c.coingecko_id ? <Link href={`/asset?id=${encodeURIComponent(c.coingecko_id)}`} className="hover:text-gold-300">{c.symbol}</Link> : c.symbol}</h3>
          <p className="mt-0.5 text-xs text-ink-400">{c.since ? `Από ${shortDay(c.since)}` : "Αγορασμένο"}</p>
        </div>
        <Badge tone={s.tone}>{s.label}</Badge>
      </div>
      {c.stop_eur !== null ? (
        <>
          <div className="mt-3"><StopStairs c={c} /></div>
          <dl className="mt-3 grid grid-cols-3 gap-3 text-sm">
            <div><dt className="text-[11px] text-ink-400">Τιμή</dt><dd className="font-semibold tabular-nums">{price(c.price_eur)}</dd></div>
            <div><dt className="text-[11px] text-ink-400">{c.broken_at ? "Stop που έσπασε" : "Stop τώρα"}</dt><dd className="font-semibold tabular-nums">{price(c.stop_eur)}</dd></div>
            <div><dt className="text-[11px] text-ink-400">{c.state === "broken" ? "Αποτέλεσμα τώρα" : "Αν βγεις στο stop"}</dt><dd className="font-semibold"><Pct v={c.state === "broken" ? c.unrealized_pct : c.result_at_stop_pct} /></dd></div>
          </dl>
          <p className="mt-3 text-sm text-ink-200">
            {c.broken_at ? `Ο κανόνας της εφαρμογής θα είχε βγει στις ${shortDay(c.broken_at)}.${c.price_eur !== null && !c.price_stale && Math.abs(c.price_eur / c.stop_eur - 1) >= 0.01 ? ` Από τότε η τιμή είναι ${percent(Math.abs(c.price_eur / c.stop_eur - 1) * 100)} ${c.price_eur < c.stop_eur ? "πιο κάτω" : "πιο πάνω"} από το stop.` : ""} Τώρα είσαι χωρίς δίχτυ: αποφάσισε αν το κρατάς και γιατί.`
              : c.state === "broken" ? "Η τιμή είναι τώρα κάτω από το stop. Ο κανόνας της εφαρμογής βγαίνει εδώ."
                : c.locked ? "Το stop είναι πάνω από όσα πλήρωσες: ακόμα και αν χτυπήσει, μένει κέρδος."
                  : c.room_pct !== null ? `Η τιμή έχει ${percent(c.room_pct)} περιθώριο μέχρι το stop.` : "Η τελευταία τιμή είναι παλιά, δεν μετριέται το περιθώριο."}
          </p>
          <p className="mt-2 text-[11px] text-ink-400">{c.start === "again" && c.leg ? `Το προηγούμενο stop είχε σπάσει και το κράτησες. Η τιμή ξαναγύρισε πάνω του, οπότε ξεκίνησε καινούριο στις ${shortDay(c.leg)}.` : c.start === "research" ? "Ξεκίνησε από το επίπεδο ακύρωσης που είχε η έρευνα όταν αγόρασες." : "Δεν υπήρχε έρευνα όταν αγόρασες: ξεκίνησε 3 συνηθισμένες ημερήσιες κινήσεις κάτω από την τιμή σου."}</p>
          {(c.broken_at || c.state === "broken") && <Link href={`/check?sell=${encodeURIComponent(c.symbol)}`} className="mt-2 inline-block text-xs text-gold-300 hover:underline pointer-coarse:py-2">Τι μένει αν το πουλήσεις →</Link>}
        </>
      ) : (
        <p className="mt-3 text-sm text-ink-300">{c.state === "stable" ? "Ακολουθεί το δολάριο ή το ευρώ, άρα δεν χρειάζεται stop. Αλλάζει μόνο με την ισοτιμία." : "Θα υπολογιστεί στον επόμενο ωριαίο έλεγχο. Αν μείνει έτσι, το νόμισμα δεν έχει αρκετό ιστορικό στη Binance."}</p>
      )}
    </article>
  );
}

/** One bar for each fall of Bitcoin, next to the limit where buying freezes. */
function Falls({ g }: { g: Guard }) {
  if (g.falls.length === 0) return <p className="text-sm text-ink-300">Λείπει κάποια τιμή, οπότε δεν βγαίνει σύνολο που να ισχύει.</p>;
  const unknown = g.coins.filter((c) => c.beta === null).map((c) => c.symbol);
  const most = Math.max(...g.falls.map((f) => -f.portfolio_pct), 1);
  return (
    <>
      <ul className="space-y-3">
        {g.falls.map((f, i) => (
          <li key={f.btc_pct} className="text-sm">
            <div className="flex items-baseline justify-between gap-3">
              <span className="text-ink-300">Bitcoin {percent(f.btc_pct)}</span>
              <span className="tabular-nums"><b className="text-loss">{percent(f.portfolio_pct)}</b> <span className="text-ink-400">({money(-f.loss_eur)})</span></span>
            </div>
            <div aria-hidden className="mt-1.5 h-2 overflow-hidden rounded-full bg-ink-800">
              <div className="h-full origin-left animate-grow rounded-full bg-linear-to-r from-warn/70 to-loss" style={{ width: `${(-f.portfolio_pct / most) * 100}%`, animationDelay: `${i * 90}ms` }} />
            </div>
          </li>
        ))}
      </ul>
      {g.freezes_at_btc_pct !== null && g.freeze_pct !== null && (
        <p className="mt-4 text-sm text-ink-200">
          {g.freezes_at_btc_pct === 0 ? `Η πτώση σου έχει ήδη φτάσει το όριο ${percent(g.freeze_pct)}: οι νέες αγορές είναι παγωμένες.` : `Αν το Bitcoin πέσει περίπου ${percent(g.freezes_at_btc_pct)}, φτάνεις το όριο πτώσης ${percent(g.freeze_pct)} και παγώνουν οι νέες αγορές.`}
        </p>
      )}
      <p className="mt-2 text-xs text-ink-400">Εκτίμηση από το πόσο ακολουθεί το Bitcoin κάθε νόμισμα τις τελευταίες 90 ημέρες.{unknown.length > 0 && ` Για ${unknown.join(", ")} δεν υπάρχει αρκετό ιστορικό, οπότε μετράει σαν να πέφτει διπλά.`} Σε μεγάλη πτώση μπορεί να είναι χειρότερα.</p>
    </>
  );
}

export default function GuardPage() {
  const page = useApi<Guard>("/api/portfolio/guard");
  return (
    <>
      <PageHeader title="Φύλακας" subtitle="Προσέχει μόνος του όσα έχεις αγοράσει: ανεβάζει το stop όσο ανεβαίνει η τιμή και σε ειδοποιεί αν σπάσει. Δεν πουλάει ποτέ μόνος του." />
      <DataState of={page} page>
        {(g) => (
          <div className="space-y-6">
            {g.pause_until && <Alert tone="warning">{g.losses_in_a_row} πωλήσεις με ζημιά στη σειρά. Κάνε παύση από νέες αγορές μέχρι {athens(g.pause_until)}: μετά από ζημιές παίρνονται οι χειρότερες αποφάσεις.</Alert>}
            {g.at_stops.over && <Alert tone="critical">Αν χτυπούσαν όλα τα stop μαζί, η ζημιά θα ξεπερνούσε το μηνιαίο σου όριο{g.at_stops.known ? "" : ", και αυτό χωρίς να μετράω όσα δεν έχουν τιμή"}. Μην προσθέσεις τίποτα πριν μικρύνει.</Alert>}
            {g.coins.length === 0 ? (
              <Card>
                <p className="text-sm text-ink-200">Δεν έχεις γράψει κάποια αγορά. Μόλις τη βάλεις στο Χαρτοφυλάκιο, ο Φύλακας αρχίζει να την προσέχει.</p>
                <Link href="/portfolio" className="mt-3 inline-block text-sm text-gold-300 hover:underline">Γράψε τις αγορές σου →</Link>
              </Card>
            ) : (
              <>
                <div className="grid gap-3 sm:grid-cols-3">
                  <Stat label={g.coins.every((c) => c.state === "broken" || c.state === "stable") ? "Ζημιά αν πουλούσες τώρα" : "Ζημιά αν χτυπήσουν όλα τα stop"} value={g.at_stops.loss_eur === null ? "Άγνωστη" : money(g.at_stops.loss_eur)} tone={g.at_stops.over ? "loss" : "default"} hint={g.at_stops.loss_eur === null ? "Λείπει κάποια τιμή ή χρέωση" : "Μαζί με τα έξοδα πώλησης. Όπου το stop έσπασε ή δεν υπάρχει, μετράει η τιμή τώρα."} />
                  <Stat label="Περιθώριο ζημιάς του μήνα" value={g.at_stops.loss_left_eur === null ? "—" : money(g.at_stops.loss_left_eur)} hint={g.at_stops.loss_left_eur === null ? "Συμπλήρωσε το Οικονομικό Προφίλ" : "Όσο απομένει από το όριό σου"} />
                  <Stat label="Πτώση από το καλύτερο σημείο" value={g.drawdown_pct === null ? "Άγνωστη" : percent(g.drawdown_pct)} tone={g.freeze_pct !== null && g.drawdown_pct !== null && g.drawdown_pct >= g.freeze_pct ? "loss" : "default"} hint={g.freeze_pct === null ? undefined : `Στο ${percent(g.freeze_pct)} παγώνουν οι αγορές`} />
                </div>
                <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{g.coins.map((c) => <Coin key={c.coingecko_id ?? c.symbol} c={c} />)}</div>
                <Card title="Αν πέσει το Bitcoin" subtitle="Τι θα πάθαιναν μαζί όλα όσα έχεις.">
                  <Falls g={g} />
                </Card>
              </>
            )}
            <p className="text-xs text-ink-400">{g.waiting ? "Τα stop ελέγχονται τώρα, σε ένα λεπτό θα φαίνονται εδώ · " : g.checked_at ? `Τελευταίος έλεγχος: ${athens(g.checked_at)} · ` : ""}Το stop εδώ δεν είναι εντολή στην πλατφόρμα σου: για να δουλεύει και χωρίς εσένα, βάλε το ίδιο επίπεδο ως εντολή stop εκεί, αν το υποστηρίζει.</p>
          </div>
        )}
      </DataState>
    </>
  );
}
