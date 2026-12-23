"use client";

import Link from "next/link";
import { useState } from "react";
import { LivePulse } from "@/components/live-pulse";
import { Alert, Button, Card, cx } from "@/components/ui";
import { post } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import type { HealthStatus, SelfTest } from "@/lib/types";

const MARK: Record<HealthStatus, { sign: string; tone: string; word: string }> = {
  ok: { sign: "✓", tone: "text-gain", word: "Εντάξει" },
  warning: { sign: "!", tone: "text-warn", word: "Προσοχή" },
  critical: { sign: "✕", tone: "text-loss", word: "Πρόβλημα" },
  unknown: { sign: "–", tone: "text-ink-400", word: "Άγνωστο" },
};

/** The owner presses once and the app tries everything itself, now. */
export function SelfTestCard({ onDone }: { onDone: () => unknown }) {
  const act = useAction();
  const [result, setResult] = useState<SelfTest | null>(null);
  const start = () =>
    void act.run(async () => {
      setResult(await post<SelfTest>("/api/system/selftest"));
      void onDone();
    });

  return (
    <Card title="Δοκίμασέ τα όλα" subtitle="Η εφαρμογή δοκιμάζει τώρα κάθε λειτουργία και κάθε πηγή. Κρατάει λίγα δευτερόλεπτα, δεν αλλάζει τίποτα και δεν κοστίζει." className="mb-6">
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={start} disabled={act.busy}>
          {act.busy ? "Δοκιμάζω…" : result ? "Δοκίμασε ξανά" : "Δοκίμασε τώρα"}
        </Button>
        {result && !act.busy && (
          <p role="status" className="text-sm text-ink-200">
            <span className={cx("font-semibold", MARK[result.status].tone)}>
              {result.ok === result.total ? `Δουλεύουν και τα ${result.total}.` : `Δουλεύουν ${result.ok} από ${result.total}.`}
            </span>{" "}
            <span className="text-ink-400">{athens(result.at)}</span>
          </p>
        )}
      </div>
      {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
      {act.busy && <div className="mt-4"><LivePulse stage="Δοκιμάζω κάθε λειτουργία και κάθε πηγή…" compact /></div>}
      {result && (
        <div className={cx("mt-4 gap-8 lg:columns-2", act.busy && "opacity-50")}>
          {result.groups.filter((g) => g.items.length > 0).map((g) => (
            <section key={g.title} className="mb-5 break-inside-avoid">
              <h3 className="mb-1 text-xs font-medium text-ink-400">{g.title}</h3>
              <ul className="divide-y divide-ink-800">
                {g.items.map((i) => (
                  <li key={i.key} className="flex gap-3 py-2 text-sm">
                    <span className={cx("w-4 shrink-0 text-center font-bold", MARK[i.status].tone)} role="img" aria-label={MARK[i.status].word}>
                      {MARK[i.status].sign}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="font-medium">{i.title}</div>
                      <div className="text-ink-300">{i.detail}</div>
                      {i.link && i.link !== "/health" && i.status !== "ok" && (
                        <Link href={i.link} className="text-gold-300 underline">
                          Δες το
                        </Link>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </Card>
  );
}
