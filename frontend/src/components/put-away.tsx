"use client";

import Link from "next/link";
import { DataState } from "./data-state";
import { Alert, Button, Card } from "./ui";
import { post } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { PutAway } from "@/lib/types";

/** What was closed with the ✕ on the daily digest, with the way back. */
export function PutAwayCard() {
  const page = useApi<{ items: PutAway[] }>("/api/intelligence/digest/hidden");
  const act = useAction();
  async function back(marks: string[]) {
    const ok = await act.run(() => post("/api/intelligence/digest/hidden", { marks, hidden: false }));
    if (ok !== undefined) void page.reload();
  }
  const all = page.data?.items ?? [];
  return (
    <div id="hidden" className="scroll-mt-20">
      <Card
        title="Όσα έβγαλες από τη σύνοψη"
        subtitle="Με το μικρό ✕ της Ημερήσιας Σύνοψης. Κάτι γυρίζει μόνο του αν γίνει πιο σοβαρό ή αν ξαναγίνει μετά από μέρες."
        actions={all.length > 1 && <Button variant="ghost" disabled={act.busy} onClick={() => back(all.flatMap((x) => x.marks))}>Επαναφορά όλων</Button>}
      >
        {act.error && <Alert tone="warning">{act.error}</Alert>}
        <DataState of={page}>
          {(d) => d.items.length === 0 ? <p className="text-sm text-ink-300">Τίποτα. Ό,τι κλείσεις στη σύνοψη θα το βρίσκεις εδώ.</p> : (
            <ul className="divide-y divide-ink-800">
              {d.items.map((x) => (
                <li key={x.marks.join(" ")} className="flex items-center gap-4 py-2.5">
                  <span className="min-w-0 flex-1 text-sm">
                    {x.what === "news"
                      ? <a href={x.link} target="_blank" rel="noopener noreferrer nofollow" className="break-words text-ink-100 hover:text-gold-300">{x.title}</a>
                      : <Link href={x.link} className="break-words text-ink-100 hover:text-gold-300">{x.title}</Link>}
                    <span className="mt-0.5 block text-xs text-ink-400">{[x.text, `από ${athens(x.at)}`].filter(Boolean).join(" · ")}</span>
                  </span>
                  <Button variant="ghost" disabled={act.busy} onClick={() => back(x.marks)}>Επαναφορά</Button>
                </li>
              ))}
            </ul>
          )}
        </DataState>
      </Card>
    </div>
  );
}
