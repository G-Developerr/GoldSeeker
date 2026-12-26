"use client";

import Link from "next/link";
import { useState } from "react";
import { DataState } from "@/components/data-state";
import { Alert, Button, Card, PageHeader, Select } from "@/components/ui";
import { get } from "@/lib/api";
import { athens, shortDay } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { WeeklyReviewData, WeeklyResponse } from "@/lib/types";

function Review({ r, title }: { r: WeeklyReviewData; title: string }) {
  return (
    <div className="space-y-6">
      <Card title={title} subtitle={`${athens(r.start)} έως ${athens(r.end)}`}>
        <p className="text-lg text-ink-100">{r.headline}</p>
      </Card>
      <Card title="Για την επόμενη εβδομάδα">
        {r.todo.length === 0 ? (
          <p className="text-sm text-ink-300">Τίποτα που να θέλει δική σου ενέργεια.</p>
        ) : (
          <ul className="space-y-2 text-sm">
            {r.todo.map((t) => (
              <li key={t.text} className="flex gap-2">
                <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-gold-500" />
                <span className="min-w-0 text-ink-200">
                  {t.text}{" "}
                  <Link href={t.link} className="text-gold-300 hover:underline">
                    Άνοιγμα
                  </Link>
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <div className="grid gap-6 lg:grid-cols-2">
        {r.sections.map((s) => (
          <Card key={s.key} title={s.title} actions={<Link href={s.link} className="text-xs text-gold-400 hover:underline">Άνοιγμα</Link>}>
            <ul className="space-y-1.5 text-sm text-ink-200">
              {s.lines.map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
          </Card>
        ))}
      </div>
    </div>
  );
}

export default function WeeklyPage() {
  const [week, setWeek] = useState("");
  const [preview, setPreview] = useState<WeeklyReviewData | null>(null);
  const api = useApi<WeeklyResponse>(week ? `/api/weekly?week=${week}` : "/api/weekly");
  const act = useAction();
  const showPreview = () => act.run(async () => setPreview(await get<WeeklyReviewData>("/api/weekly/preview")));
  const d = api.data;
  return (
    <>
      <PageHeader
        title="Η εβδομάδα σου"
        subtitle="Κάθε Κυριακή, τι έδειξε στ' αλήθεια η εβδομάδα και τι μένει να κάνεις. Μένει κρυπτογραφημένη στις δικές σου συσκευές και δεν πάει ποτέ σε AI."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {d && d.weeks.length > 1 && (
              <Select
                className="w-44"
                aria-label="Εβδομάδα"
                value={week || d.weeks[0]}
                onChange={(e) => {
                  setPreview(null);
                  setWeek(e.target.value);
                }}
              >
                {d.weeks.map((w) => (
                  <option key={w} value={w}>
                    έως {shortDay(w)}
                  </option>
                ))}
              </Select>
            )}
            {preview ? (
              <Button variant="ghost" onClick={() => setPreview(null)}>Πίσω στην ανασκόπηση</Button>
            ) : (
              <Button variant="ghost" disabled={act.busy} onClick={() => void showPreview()}>
                {act.busy ? "Υπολογίζω…" : "Οι τελευταίες 7 ημέρες"}
              </Button>
            )}
          </div>
        }
      />
      {act.error && <div className="mb-4"><Alert tone="critical">{act.error}</Alert></div>}
      {preview ? (
        <Review r={preview} title="Οι τελευταίες 7 ημέρες μέχρι τώρα" />
      ) : (
        <DataState of={api}>
          {(x) =>
            x.review ? (
              <Review r={x.review} title={`Εβδομάδα έως Κυριακή ${shortDay(x.review.week_end)}`} />
            ) : (
              <Card title="Δεν έχει γραφτεί ακόμα ανασκόπηση">
                <p className="text-sm text-ink-300">Η πρώτη θα γραφτεί στις {athens(x.next_at)} και μέχρι τότε μπορείς να δεις τις τελευταίες 7 ημέρες.</p>
              </Card>
            )
          }
        </DataState>
      )}
      {d && (
        <p className="mt-6 text-xs text-ink-400">
          Επόμενη ανασκόπηση: {athens(d.next_at)} · Αν ο υπολογιστής είναι κλειστός εκείνη την ώρα, γράφεται μόλις ανοίξει.{" "}
          <Link href="/notifications" className="underline">Αλλαγή ώρας</Link>
        </p>
      )}
    </>
  );
}
