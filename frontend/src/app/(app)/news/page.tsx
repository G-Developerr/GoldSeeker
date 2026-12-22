"use client";

import { useState } from "react";
import { NewsList } from "@/components/fundamentals";
import { Alert, Badge, Button, Card, Input, PageHeader, Spinner, cx } from "@/components/ui";
import { post } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { NewsResponse } from "@/lib/types";

export default function NewsPage() {
  const [flagged, setFlagged] = useState(false);
  const [symbol, setSymbol] = useState("");
  const market = useApi<{ assets: { symbol: string; name: string }[] }>("/api/market/overview");
  const typed = symbol.trim();
  // "Bitcoin" finds BTC: the headlines are filed under the symbol.
  const named = market.data?.assets.find((a) => a.name.toLowerCase() === typed.toLowerCase());
  const clean = named?.symbol ?? typed.toUpperCase();
  const valid = /^[A-Z0-9._-]{1,30}$/.test(clean);
  const path = `/api/news?limit=100${flagged ? "&flagged=true" : ""}${valid ? `&symbol=${encodeURIComponent(clean)}` : ""}`;
  const { data, error, loading, reload } = useApi<NewsResponse>(path);
  const action = useAction();

  async function refresh() {
    // Then reload with the current filters and list size (the refresh reply is a fixed list).
    if (await action.run(() => post<{ added: number }>("/api/news/refresh"))) await reload();
  }

  return (
    <>
      <PageHeader
        title="Ειδήσεις"
        subtitle="Τίτλοι από επίσημα RSS γνωστών ειδησεογραφικών sites, ανανέωση κάθε 30 λεπτά. Τα νομίσματα και οι σημαίες κινδύνου μπαίνουν αυτόματα με λέξεις-κλειδιά."
        actions={
          <Button variant="ghost" onClick={refresh} disabled={action.busy}>
            {action.busy ? "Ανανέωση…" : "Ανανέωση τώρα"}
          </Button>
        }
      />
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="flex rounded-lg border border-ink-700 p-0.5 text-xs">
          {[
            [false, "Όλες"],
            [true, "Μόνο με σημαία κινδύνου"],
          ].map(([v, label]) => (
            <button
              key={String(v)}
              aria-pressed={flagged === v}
              onClick={() => setFlagged(v as boolean)}
              className={cx("rounded-md px-2.5 py-1", flagged === v ? "bg-gold-500/15 text-gold-300" : "text-ink-300 hover:text-ink-100")}
            >
              {label as string}
            </button>
          ))}
        </div>
        <div className="w-44">
          <Input aria-label="Φίλτρο ανά νόμισμα" placeholder="Νόμισμα, BTC ή Bitcoin" value={symbol} onChange={(e) => setSymbol(e.target.value)} />
        </div>
        {data?.refreshed_at && <span className="text-xs text-ink-400">Τελευταία λήψη {athens(data.refreshed_at)}</span>}
      </div>
      {typed && !valid && <div className="mb-4"><Alert tone="warning">Γράψε το σύμβολο ή το όνομα με λατινικά γράμματα, π.χ. BTC ή Bitcoin. Προς το παρόν βλέπεις όλες τις ειδήσεις.</Alert></div>}
      {action.error && <Alert tone="critical">{action.error}</Alert>}
      <div className="grid gap-4 lg:grid-cols-4">
        <Card className="lg:col-span-3">
          {error ? (
            <Alert tone="warning">{error}</Alert>
          ) : loading && !data ? (
            <div className="flex justify-center py-10">
              <Spinner />
            </div>
          ) : data ? (
            <NewsList items={data.items} />
          ) : null}
        </Card>
        <div className="space-y-4">
          <Card title="Πηγές">
            <ul className="space-y-2 text-sm">
              {(data?.sources ?? []).map((s) => (
                <li key={s.key} className="flex items-center justify-between gap-2">
                  <span className="text-ink-200">{s.label}</span>
                  {s.ok === null ? (
                    <Badge>—</Badge>
                  ) : s.ok ? (
                    <Badge tone="gain">OK</Badge>
                  ) : (
                    <span title={s.last_error ?? undefined}>
                      <Badge tone="warn">Δεν απαντά</Badge>
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </Card>
          <Card title="Πώς διαβάζεται">
            <ul className="space-y-2 text-xs text-ink-300">
              <li>Οι τίτλοι είναι στα αγγλικά, όπως τους δημοσιεύει η πηγή. Πάτα για να ανοίξει το άρθρο.</li>
              <li>Η κόκκινη σημαία (π.χ. «Hack», «Νομικά») σημαίνει «διάβασέ το πριν κάνεις οτιδήποτε», όχι ότι το νόμισμα είναι κακό.</li>
              <li>Σημαίες για νόμισμα των τελευταίων 72 ωρών εμφανίζονται και στη σελίδα του νομίσματος.</li>
              <li>Οι ειδήσεις δεν δίνονται ποτέ σε AI ως εντολές και κρατιούνται 90 ημέρες.</li>
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}
