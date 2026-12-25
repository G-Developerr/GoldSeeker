"use client";

import { Glossary } from "@/components/glossary";
import Link from "next/link";
import { useState } from "react";
import { GateCard } from "@/components/gate";
import { StatusBadge } from "@/components/market";
import { ScenarioPanel, ScoreBreakdown, SizingView, ValidationView, VerdictBadge, WatchButton, scoreTone } from "@/components/phase4";
import { LoadFailed, Stale } from "@/components/data-state";
import { Skeleton } from "@/components/motion";
import { Alert, Button, Card, PageHeader, cx } from "@/components/ui";
import { athens, change, price } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { OpportunitiesResponse, OpportunityItem } from "@/lib/types";

function OpportunityCard({ item }: { item: OpportunityItem }) {
  const [showScenarios, setShowScenarios] = useState(false);
  const a = item.asset;
  const t = a.technical;
  return (
    <Card
      title={
        <span className="flex flex-wrap items-center gap-2">
          <Link href={`/asset?id=${encodeURIComponent(a.coingecko_id)}`} className="hover:text-gold-300">
            {a.symbol} <span className="font-normal text-ink-400">· {a.name}</span>
          </Link>
          <StatusBadge s={a.status} reasons={a.reasons} />
        </span>
      }
      subtitle={
        <>
          Τιμή {price(a.price_eur)} · 24ω {change(a.change_24h_pct)} · τιμή από {athens(a.price_retrieved_at)}
        </>
      }
      actions={
        <div className="flex flex-col items-end gap-1">
          <span className={cx("text-2xl font-semibold tabular-nums", scoreTone(a.composite_score))}>{a.composite_score ?? "—"}</span>
          <VerdictBadge v={item.validation} />
        </div>
      }
    >
      <div className="grid gap-5 lg:grid-cols-3">
        <div>{item.evaluation ? <ScoreBreakdown ev={item.evaluation} /> : <p className="text-xs text-ink-400">Χωρίς αξιολόγηση πολλών παραγόντων (παλιός κύκλος).</p>}</div>
        <div className="space-y-3">
          <SizingView s={item.sizing} />
          <div className="rounded-lg border border-ink-700 p-2.5 text-xs text-ink-300">
            Στήριξη {price(t?.support_eur ?? null)} · πάνω όριο {price(t?.resistance_eur ?? null)} · κάτω όριο (stop){" "}
            {price(t?.invalidation_eur ?? null)}
          </div>
        </div>
        <ValidationView v={item.validation} />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-ink-800 pt-3">
        <Button variant="ghost" className="px-2.5 py-1 text-xs" onClick={() => setShowScenarios((s) => !s)}>
          {showScenarios ? "Κλείσιμο σεναρίων" : "Σενάρια κέρδους/ζημιάς"}
        </Button>
        <WatchButton coingeckoId={a.coingecko_id} watched={item.watched} />
        <Link href={`/check?coin=${encodeURIComponent(a.coingecko_id)}`} className="text-xs text-gold-300 hover:underline">
          Πριν αγοράσεις
        </Link>
        <Link href={`/paper?coin=${encodeURIComponent(a.coingecko_id)}`} className="text-xs text-gold-300 hover:underline">
          Δοκίμασέ το σε paper →
        </Link>
        <Link href={`/asset?id=${encodeURIComponent(a.coingecko_id)}`} className="text-xs text-ink-400 hover:text-gold-300">
          Γράφημα και θεμελιώδη →
        </Link>
      </div>
      {showScenarios && (
        <div className="mt-3">
          <ScenarioPanel coingeckoId={a.coingecko_id} />
        </div>
      )}
    </Card>
  );
}

export default function OpportunitiesPage() {
  const page = useApi<OpportunitiesResponse>("/api/opportunities");
  const { data, loading } = page;

  if (loading && !data) return <Skeleton />;
  if (!data) return <LoadFailed of={page} />;

  const ranked = [...data.items].sort((x, y) => (y.asset.composite_score ?? -1) - (x.asset.composite_score ?? -1));
  return (
    <>
      <Stale of={page} />
      <PageHeader
        title="Κορυφαίες Ευκαιρίες"
        subtitle="Οι υποψήφιοι της τελευταίας σάρωσης με σκορ πολλών παραγόντων, έλεγχο ρίσκου, μέγεθος θέσης από τα όριά σου και τελικό έλεγχο. Η αγορά γίνεται πάντα από εσένα."
      />
      <div className="mb-6 space-y-3">
        {!data.cycle && <Alert tone="info">Δεν έχει ολοκληρωθεί ακόμα σάρωση. Τρέξε μία από το Κέντρο Έρευνας.</Alert>}
        {data.cycle && data.has_profile === false && (
          <Alert tone="warning">
            Δεν υπάρχει εγκεκριμένο Οικονομικό Προφίλ, άρα δεν προτείνεται κανένα ποσό. <Link href="/finance" className="underline">Συμπλήρωσέ το</Link>.
          </Alert>
        )}
        {data.cycle && data.has_profile && !data.real_money_allowed && (
          <Alert tone="info">
            Τώρα χτίζεις το αποθεματικό έκτακτης ανάγκης: τα ποσά είναι €0 και η έρευνα είναι για μάθηση και paper trading. Τα σενάρια δείχνουν τι θα γινόταν με
            διάφορα ποσά.
          </Alert>
        )}
        {data.cycle && (
          <p className="text-xs text-ink-400">
            Σάρωση #{data.cycle.id} · {athens(data.cycle.started_at)} · {data.items.length} υποψήφιοι από {data.cycle.analysed} που αναλύθηκαν
          </p>
        )}
      </div>

      {data.cycle && ranked.length === 0 && (
        <Card className="mb-6">
          <p className="text-sm text-ink-300">
            {data.cycle.market.btc_trend?.state === "below"
              ? "Καμία ευκαιρία: το Bitcoin έκλεισε κάτω από τον μέσο όρο των 200 ημερών και ο κανόνας της εφαρμογής δεν βγάζει νέα σήματα μέχρι να ξανακλείσει πάνω του. Θα έρθει ειδοποίηση όταν αλλάξει."
              : data.cycle.market.btc_trend?.state === "unknown"
                ? "Καμία ευκαιρία: η τάση του Bitcoin ήταν άγνωστη σε αυτή τη σάρωση, και χωρίς αυτήν δεν βγαίνουν νέα σήματα."
                : "Καμία ευκαιρία σε αυτή τη σάρωση. Αυτό είναι συχνά το σωστό αποτέλεσμα: καλύτερα να περιμένεις παρά να αγοράσεις κάτι μέτριο."}
          </p>
        </Card>
      )}

      {data.cycle && ranked.length === 0 && <GateCard waiting={data.waiting ?? []} />}

      <div className="space-y-5">
        {ranked.map((it) => (
          <OpportunityCard key={it.asset.coingecko_id} item={it} />
        ))}
      </div>

      {data.vetoed.length > 0 && (
        <Card title="Κόπηκαν για σοβαρό ρίσκο" subtitle="Είχαν καλή τεχνική εικόνα, αλλά κάτι σοβαρό τα βγάζει εκτός, όποιο κι αν είναι το σκορ." className="mt-6">
          <ul className="space-y-2 text-sm">
            {data.vetoed.map((v) => (
              <li key={v.asset.coingecko_id} className="flex flex-wrap items-baseline gap-2">
                <Link href={`/asset?id=${encodeURIComponent(v.asset.coingecko_id)}`} className="font-medium hover:text-gold-300">
                  {v.asset.symbol}
                </Link>
                <span className="text-xs text-loss">{v.evaluation?.vetoes_el.join(" · ")}</span>
              </li>
            ))}
          </ul>
        </Card>
      )}

      <Card title="Σενάρια για οποιοδήποτε ποσό" subtitle="Τι κοστίζουν οι χρεώσεις της πλατφόρμας σου σε κάθε κίνηση τιμής, χωρίς συγκεκριμένο νόμισμα." className="mt-6">
        <ScenarioPanel />
      </Card>
      <Glossary terms={["veto", "stop", "high", "low", "spread", "riskoff"]} />
    </>
  );
}
