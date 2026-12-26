"use client";

import { useState } from "react";
import { Changes, Report, dayLabel } from "@/components/daily-report";
import { DataState, Settling, Trouble } from "@/components/data-state";
import { Accuracy, Ahead, Market, Money, MyCoins, News, Safety, System } from "@/components/digest";
import { Entry } from "@/components/entry";
import { Glance, Parts, Top } from "@/components/digest-top";
import { Glossary } from "@/components/glossary";
import { Since } from "@/components/since-visit";
import { Closable, Tucks } from "@/components/tuck";
import { PhoneAsk } from "@/components/phone-link";
import { ScanLive } from "@/components/scan-live";
import { Badge, Card, PageHeader, Select, Spinner } from "@/components/ui";
import { athens } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { DailyResponse, Digest, ResearchSchedule } from "@/lib/types";
import { PHONE } from "@/lib/where";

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
          {!PHONE && <PhoneAsk />}
          <ScanLive onFinished={now.reload} />
          <DataState of={now}>
            {(d) => (
              <Tucks closed={d.closed} onChange={now.reload}>
                <Parts closed={d.closed} />
                <div className="mt-6 space-y-8">
                  <div id="entry" className="scroll-mt-32"><Entry d={d} next={s?.enabled ? s.next_run_at : null} /></div>
                  <Top d={d} />
                  <Since />
                  <Glance d={d} />
                  <div id="coins" className="scroll-mt-32"><MyCoins d={d} /></div>
                  {/* Two columns that fill by themselves, so that a short card leaves no hole next to a tall one. */}
                  <div className="gap-6 lg:columns-2 [&>*]:mb-6 [&>*]:scroll-mt-32 [&>*]:break-inside-avoid">
                    <Closable id="money" card="money" title="Τα χρήματά σου"><Money m={d.money} /></Closable>
                    <Closable id="ahead" card="ahead" title="Τι έρχεται"><Ahead a={d.ahead} /></Closable>
                    <Closable card="changes" title="Τι άλλαξε στην έρευνα"><Card title="Τι άλλαξε στην έρευνα" subtitle={kept.data?.report ? `Στη σύνοψη της ημέρας ${dayLabel(kept.data.report.day, true)}, σε σχέση με την προηγούμενη` : undefined}>
                      <DataState of={kept}>
                        {(k) => (k.report ? <Changes diff={k.report.diff} labels={k.report.status_labels} /> : <p className="text-sm text-ink-300">Θα φανεί με την πρώτη σύνοψη: {athens(k.next_at)}</p>)}
                      </DataState>
                    </Card></Closable>
                    <Closable card="accuracy" title="Πόσο σωστή ήταν η εφαρμογή"><Accuracy a={d.accuracy} /></Closable>
                    <Closable id="market" card="market" title="Η αγορά">{d.market ? <Market m={d.market} /> : <Card title="Η αγορά"><p className="text-sm text-ink-300">Θα φανεί μετά την πρώτη ολοκληρωμένη σάρωση.</p></Card>}</Closable>
                    <Closable id="news" card="news" title="Άλλες ειδήσεις που αξίζουν"><News d={d} /></Closable>
                    <Closable id="system" card="system" title="Το σύστημα"><System d={d} next={s ? (s.enabled ? athens(s.next_run_at) : "Μόνο με το χέρι") : "—"} /></Closable>
                    {!PHONE && <Closable card="account" title="Ο λογαριασμός σου"><Card title="Ο λογαριασμός σου" actions={<Badge tone={d.system.safety.done === d.system.safety.of ? "gain" : "warn"}>{`${d.system.safety.done} από ${d.system.safety.of}`}</Badge>}>
                      <Safety s={d.system.safety} />
                    </Card></Closable>}
                  </div>
                  <Glossary terms={["low", "high", "stop", "score", "mean200", "spread", "drawdown"]} />
                </div>
              </Tucks>
            )}
          </DataState>
        </div>
      )}
    </div>
  );
}
