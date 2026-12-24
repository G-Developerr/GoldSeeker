"use client";

import { useState } from "react";
import { Changes, Report, dayLabel } from "@/components/daily-report";
import { DataState, Settling, Trouble } from "@/components/data-state";
import { Ahead, Candidates, Market, Money, MyCoins, News, Safety, System, Top } from "@/components/digest";
import { ScanLive } from "@/components/scan-live";
import { Badge, Card, PageHeader, Select, Spinner } from "@/components/ui";
import { athens } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { DailyResponse, Digest, ResearchSchedule } from "@/lib/types";

/** The one page: everything important from the whole app, as it is now. Earlier days show the report kept for them. */
export default function DigestPage() {
  const [day, setDay] = useState("");
  const now = useApi<Digest>("/api/intelligence/digest");
  const kept = useApi<DailyResponse>(day ? `/api/intelligence/daily?day=${day}` : "/api/intelligence/daily");
  const schedule = useApi<ResearchSchedule>("/api/research/schedule");
  const days = kept.data?.days.filter((d) => d !== kept.data?.today) ?? [];
  const s = schedule.data;
  return (
    <div>
      <PageHeader
        title="Ημερήσια Σύνοψη"
        subtitle={day ? `Η σύνοψη που κρατήθηκε για ${dayLabel(day)}.` : now.data ? `Ό,τι σημαντικό από όλη την εφαρμογή, όπως είναι τώρα: ${athens(now.data.generated_at)}` : "Ό,τι σημαντικό από όλη την εφαρμογή."}
        actions={days.length > 0 && (
          <Select className="w-48" value={day} onChange={(e) => setDay(e.target.value)} aria-label="Ημέρα">
            <option value="">Τώρα</option>
            {days.map((d) => <option key={d} value={d}>{dayLabel(d, true)}</option>)}
          </Select>
        )}
      />
      {day ? (
        <>
          {kept.loading && !kept.data ? <Spinner /> : <Trouble of={kept} />}
          {kept.data?.report && <Settling of={kept}><Report r={kept.data.report} /></Settling>}
        </>
      ) : (
        <div className="space-y-6">
          <ScanLive onFinished={now.reload} />
          <DataState of={now}>
            {(d) => (
              <div className="space-y-8">
                <Top d={d} />
                <MyCoins d={d} />
                <div className="grid items-start gap-6 lg:grid-cols-2">
                  <div className="min-w-0 space-y-6">
                    <Money m={d.money} />
                    <Candidates d={d} />
                    <Card title="Τι άλλαξε στην έρευνα" subtitle={kept.data?.report ? `Στη σύνοψη της ημέρας ${dayLabel(kept.data.report.day, true)}, σε σχέση με την προηγούμενη` : undefined}>
                      <DataState of={kept}>
                        {(k) => (k.report ? <Changes diff={k.report.diff} labels={k.report.status_labels} /> : <p className="text-sm text-ink-300">Θα φανεί με την πρώτη σύνοψη: {athens(k.next_at)}</p>)}
                      </DataState>
                    </Card>
                  </div>
                  <div className="min-w-0 space-y-6">
                    <Ahead a={d.ahead} />
                    {d.market ? <Market m={d.market} /> : <Card title="Η αγορά"><p className="text-sm text-ink-300">Θα φανεί μετά την πρώτη ολοκληρωμένη σάρωση.</p></Card>}
                    <News d={d} />
                  </div>
                </div>
                <div className="grid items-start gap-6 lg:grid-cols-2">
                  <Card title="Ο λογαριασμός σου" actions={<Badge tone={d.system.safety.done === d.system.safety.of ? "gain" : "warn"}>{`${d.system.safety.done} από ${d.system.safety.of}`}</Badge>}>
                    <Safety s={d.system.safety} />
                  </Card>
                  <System d={d} next={s ? (s.enabled ? athens(s.next_run_at) : "Μόνο με το χέρι") : "—"} />
                </div>
              </div>
            )}
          </DataState>
        </div>
      )}
    </div>
  );
}
