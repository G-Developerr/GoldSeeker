"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { LivePulse } from "@/components/live-pulse";
import { useApi } from "@/lib/hooks";
import type { ResearchSchedule } from "@/lib/types";

const STAGE: Record<NonNullable<ResearchSchedule["progress"]>["stage"], string> = {
  market: "Διαβάζω τη συνολική αγορά",
  coins: "Φέρνω τα νομίσματα της αγοράς",
  filters: "Βγάζω όσα δεν περνούν τα φίλτρα ασφάλειας",
  candles: "Αναλύω τις τιμές",
  own: "Κοιτάζω ειδικά τα δικά σου νομίσματα",
  scoring: "Βαθμολογώ και ελέγχω τη ρευστότητα",
  summary: "Γράφω τη σύνοψη",
};

export function ScanPulse({ progress, compact }: { progress: ResearchSchedule["progress"]; compact?: boolean }) {
  const stage = progress ? STAGE[progress.stage] + (progress.detail ? `: ${progress.detail}` : "…") : "Η σάρωση τρέχει…";
  return <LivePulse stage={stage} pct={progress?.pct} compact={compact} label="Πρόοδος σάρωσης" />;
}

/** On the overview: appears by itself when a scan runs, also one the app started on its own, and goes when it ends. */
export function ScanLive({ onFinished }: { onFinished: () => unknown }) {
  const { data, reload } = useApi<ResearchSchedule>("/api/research/schedule");
  const running = data?.running_cycle_id ?? null;
  useEffect(() => {
    const t = window.setInterval(() => void reload(), running ? 2500 : 60_000);
    return () => window.clearInterval(t);
  }, [running, reload]);
  const before = useRef<number | null>(null);
  useEffect(() => {
    if (before.current && !running) void onFinished();
    before.current = running;
  }, [running, onFinished]);
  if (!data || !running) return null;
  return (
    <Link href="/research" className="lit block rounded-xl border border-ink-700 bg-ink-900/80 p-4 hover:border-gold-600" aria-label="Σάρωση σε εξέλιξη. Άνοιγμα του Κέντρου Έρευνας">
      <ScanPulse progress={data.progress} compact />
    </Link>
  );
}
