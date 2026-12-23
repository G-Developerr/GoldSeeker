"use client";

import Link from "next/link";
import { useState } from "react";
import { StatusBadge, changeTone } from "@/components/market";
import { scoreTone } from "@/components/phase4";
import { Settling, Trouble } from "@/components/data-state";
import { Alert, Badge, Button, Card, PageHeader, Select, Spinner, Stat, cx } from "@/components/ui";
import { post } from "@/lib/api";
import { athens, change, count, price } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { REGIME_LABEL, warningLabel } from "@/lib/labels";
import type { DailyReport, DailyResponse, ReportDiff } from "@/lib/types";

const dayFmt = new Intl.DateTimeFormat("el-GR", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const shortFmt = new Intl.DateTimeFormat("el-GR", { weekday: "short", day: "numeric", month: "numeric", year: "numeric", timeZone: "UTC" });

function dayLabel(day: string, short = false): string {
  const [y, m, d] = day.split("-").map(Number);
  return (short ? shortFmt : dayFmt).format(new Date(Date.UTC(y, m - 1, d)));
}

function AssetLink({ id, symbol }: { id: string; symbol: string }) {
  return (
    <Link href={`/asset?id=${encodeURIComponent(id)}`} className="font-medium text-ink-100 hover:text-gold-300">
      {symbol}
    </Link>
  );
}

function Changes({ diff, labels }: { diff: ReportDiff; labels: Record<string, string> }) {
  if (diff.first) {
    return <p className="text-sm text-ink-300">Αυτή είναι η πρώτη σύνοψη. Από την επόμενη θα βλέπεις εδώ τι άλλαξε από μέρα σε μέρα.</p>;
  }
  const st = (s: string | null) => (s ? (labels[s] ?? s) : "—");
  const rows: { label: string; content: React.ReactNode }[] = [];
  if (diff.new?.length)
    rows.push({
      label: "Νέοι υποψήφιοι",
      content: diff.new.map((x, i) => (
        <span key={x.coingecko_id}>
          {i > 0 && ", "}
          <AssetLink id={x.coingecko_id} symbol={x.symbol} /> <span className={scoreTone(x.composite_score)}>{x.composite_score ?? "—"}</span>
        </span>
      )),
    });
  if (diff.dropped?.length)
    rows.push({
      label: "Έφυγαν από τη λίστα",
      content: diff.dropped.map((x, i) => (
        <span key={x.coingecko_id}>
          {i > 0 && ", "}
          <AssetLink id={x.coingecko_id} symbol={x.symbol} />
          {x.now_status && <span className="text-ink-400"> (τώρα: {st(x.now_status)})</span>}
        </span>
      )),
    });
  diff.status_changes?.forEach((x) =>
    rows.push({
      label: "Αλλαγή κατάστασης",
      content: (
        <span>
          <AssetLink id={x.coingecko_id} symbol={x.symbol} />: {st(x.from)} → <span className="text-gold-300">{st(x.to)}</span>
        </span>
      ),
    }),
  );
  if (diff.score_changes?.length)
    rows.push({
      label: "Μεγάλες αλλαγές σκορ",
      content: diff.score_changes.map((x, i) => (
        <span key={x.coingecko_id}>
          {i > 0 && ", "}
          {x.symbol} {x.from} → <span className={x.delta > 0 ? "text-gain" : "text-loss"}>{x.to}</span>
        </span>
      )),
    });
  if (diff.invalidated?.length)
    rows.push({
      label: "Έσπασαν το επίπεδο ακύρωσης",
      content: (
        <span className="text-loss">
          {diff.invalidated.map((x) => `${x.symbol} (${price(x.price_eur)} ≤ ${price(x.invalidation_eur)})`).join(", ")}
        </span>
      ),
    });
  if (diff.regime)
    rows.push({
      label: "Κλίμα αγοράς",
      content: `${REGIME_LABEL[diff.regime.from ?? "unknown"]?.label ?? "—"} → ${REGIME_LABEL[diff.regime.to ?? "unknown"]?.label ?? "—"}`,
    });
  if (diff.price_moves?.length)
    rows.push({
      label: "Τιμές από την προηγούμενη σύνοψη",
      content: diff.price_moves.slice(0, 6).map((x, i) => (
        <span key={x.coingecko_id}>
          {i > 0 && ", "}
          {x.symbol} <span className={changeTone(x.pct)}>{change(x.pct)}</span>
        </span>
      )),
    });
  if (!rows.length) return <p className="text-sm text-ink-300">Καμία ουσιαστική αλλαγή από την προηγούμενη σύνοψη.</p>;
  return (
    <dl className="divide-y divide-ink-800 text-sm">
      {rows.map((r, i) => (
        <div key={i} className="grid gap-1 py-2 sm:grid-cols-[200px_1fr]">
          <dt className="text-ink-400">{r.label}</dt>
          <dd className="text-ink-200">{r.content}</dd>
        </div>
      ))}
    </dl>
  );
}

function Report({ r }: { r: DailyReport }) {
  const regime = REGIME_LABEL[r.cycle.regime ?? "unknown"] ?? REGIME_LABEL.unknown;
  return (
    <div className="space-y-6">
      <Card title={`Σύνοψη · ${dayLabel(r.day)}`} subtitle={`Φτιάχτηκε ${athens(r.created_at)} από τον κύκλο έρευνας #${r.cycle.id}`}>
        <ul className="space-y-2 text-sm">
          {r.headlines.map((h, i) => (
            <li key={i} className="flex gap-2">
              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-gold-500" />
              <span className="text-ink-200">{h}</span>
            </li>
          ))}
        </ul>
      </Card>

      <div className="grid gap-4 grid-cols-2 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Υποψήφιοι" value={r.candidates.length} hint={`από ${r.cycle.universe_size} νομίσματα της σάρωσης`} />
        <Stat
          label="Με αναβάθμιση"
          value={(r.statuses["POTENTIAL OPPORTUNITY"] ?? 0) + (r.statuses["STRONG RESEARCH CANDIDATE"] ?? 0)}
          tone="gain"
          hint="Πιθανές ευκαιρίες και ισχυροί υποψήφιοι"
        />
        <Stat label="Κλίμα αγοράς" value={<span className="text-lg">{regime.label}</span>} tone={regime.tone === "default" ? "default" : regime.tone} />
        <Stat
          label="Κύκλοι 24ώρου"
          value={`${r.cycles_24h.completed + r.cycles_24h.partial}/${r.cycles_24h.total}`}
          tone={r.cycles_24h.failed ? "warn" : "default"}
          hint={r.cycles_24h.failed ? count(r.cycles_24h.failed, "απέτυχε", "απέτυχαν") : r.cycles_24h.total ? "Όλοι ολοκληρώθηκαν" : "Δεν έγινε καμία σάρωση"}
        />
      </div>

      <Card title="Τι άλλαξε από την προηγούμενη σύνοψη">
        <Changes diff={r.diff} labels={r.status_labels} />
      </Card>

      <Card title="Υποψήφιοι για έρευνα" subtitle="Ταξινομημένοι κατά σκορ πολλών παραγόντων. Αποτελέσματα έρευνας, όχι εντολές αγοράς.">
        {r.candidates.length === 0 ? (
          <p className="text-sm text-ink-300">Κανένας υποψήφιος σε αυτόν τον κύκλο.</p>
        ) : (
          <div className="-mx-5 overflow-x-auto px-5">
            <table className="w-full min-w-[640px] text-sm">
              <thead className="text-left text-xs text-ink-400">
                <tr className="border-b border-ink-800">
                  <th className="py-2 pr-3 font-medium">Νόμισμα</th>
                  <th className="py-2 pr-3 font-medium">Κατάσταση</th>
                  <th className="py-2 pr-3 text-right font-medium">Σκορ</th>
                  <th className="py-2 pr-3 text-right font-medium">Τιμή</th>
                  <th className="py-2 pr-3 text-right font-medium">24ω</th>
                  <th className="py-2 text-right font-medium">Ακύρωση κάτω από</th>
                </tr>
              </thead>
              <tbody>
                {r.candidates.map((c) => (
                  <tr key={c.coingecko_id} className="border-b border-ink-800/60">
                    <td className="py-2 pr-3">
                      <AssetLink id={c.coingecko_id} symbol={c.symbol} /> <span className="text-xs text-ink-400">{c.name}</span>
                    </td>
                    <td className="py-2 pr-3">
                      <StatusBadge s={c.status} />
                    </td>
                    <td className={cx("py-2 pr-3 text-right font-semibold tabular-nums", scoreTone(c.composite_score))}>{c.composite_score ?? "—"}</td>
                    <td className="py-2 pr-3 text-right tabular-nums">{price(c.price_eur)}</td>
                    <td className={cx("py-2 pr-3 text-right tabular-nums", changeTone(c.change_24h_pct))}>{change(c.change_24h_pct)}</td>
                    <td className="py-2 text-right tabular-nums text-ink-300">{price(c.invalidation_eur)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {r.vetoed.length > 0 && (
          <p className="mt-3 text-xs text-ink-400">
            Αποκλείστηκαν από veto ρίσκου: {r.vetoed.map((v) => `${v.symbol} (${v.vetoes_el.join(", ")})`).join(" · ")}
          </p>
        )}
      </Card>

      <Card title="Κόκκινες σημαίες στις ειδήσεις" subtitle="Το τελευταίο 24ωρο, από επίσημα RSS. Οι τίτλοι είναι όπως δημοσιεύτηκαν.">
        {r.red_flags.length === 0 ? (
          <p className="text-sm text-ink-300">Καμία είδηση με σημαία κινδύνου.</p>
        ) : (
          <ul className="space-y-4 text-sm sm:space-y-2">
            {r.red_flags.map((f) => (
              <li key={f.id} className="flex flex-wrap items-start gap-2">
                <Badge tone={f.severity === "critical" ? "loss" : "warn"}>{f.flags_el.join(", ")}</Badge>
                {f.symbols.length > 0 && <span className="text-xs font-medium text-gold-300">{f.symbols.join(", ")}</span>}
                <a href={f.url} target="_blank" rel="noopener noreferrer nofollow" className="min-w-0 basis-full break-words text-ink-200 hover:text-gold-300 sm:flex-1 sm:basis-0">
                  {f.title}
                </a>
                <span className="text-xs text-ink-400">
                  {f.source} · {athens(f.published_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>

      {r.cycle.data_warnings.length > 0 && <Alert tone="warning">{`Προειδοποιήσεις δεδομένων στον κύκλο:\n${r.cycle.data_warnings.map(warningLabel).join("\n")}`}</Alert>}
    </div>
  );
}

export default function IntelligencePage() {
  const [day, setDay] = useState<string>("");
  const page = useApi<DailyResponse>(day ? `/api/intelligence/daily?day=${day}` : "/api/intelligence/daily");
  const { data, loading, reload } = page;
  const act = useAction();

  async function makeNow() {
    const ok = await act.run(() => post("/api/intelligence/daily"));
    if (ok !== undefined) {
      setDay("");
      void reload();
    }
  }

  const hasToday = data?.days.includes(data.today) ?? false;
  const shown = data?.report?.day ?? "";

  return (
    <div>
      <PageHeader
        title="Ημερήσια Σύνοψη"
        subtitle={`Κάθε μέρα στις ${String(data?.report_hour ?? 8).padStart(2, "0")}:00: τι βρήκε η έρευνα και τι άλλαξε από χθες. Ρυθμίζεται στις Ειδοποιήσεις.`}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            {data && data.days.length > 0 && (
              <Select className="w-48" value={shown} onChange={(e) => setDay(e.target.value === data.days[0] ? "" : e.target.value)} aria-label="Ημέρα">
                {data.days.map((d) => (
                  <option key={d} value={d}>
                    {dayLabel(d, true)}
                  </option>
                ))}
              </Select>
            )}
            {data && !hasToday && (
              <Button onClick={makeNow} disabled={act.busy}>
                Φτιάξε τη σημερινή τώρα
              </Button>
            )}
          </div>
        }
      />
      {act.error && (
        <div className="mb-4">
          <Alert tone="warning">{act.error}</Alert>
        </div>
      )}
      {loading && !data ? <Spinner /> : <Trouble of={page} />}
      {data && (
        <div className="space-y-6">
          {data.personal && data.personal.lines.length > 0 && (
            <Card title="Για σένα" subtitle="Υπολογίζεται τώρα από το εγκεκριμένο προφίλ σου. Δεν αποθηκεύεται στη σύνοψη και δεν στέλνεται πουθενά.">
              <ul className="space-y-1.5 text-sm text-ink-200">
                {data.personal.lines.map((l, i) => (
                  <li key={i}>{l}</li>
                ))}
              </ul>
              <Link href="/risk" className="mt-3 inline-block text-xs text-gold-300 hover:text-gold-200">
                Όλα τα όρια στη Διαχείριση Ρίσκου →
              </Link>
            </Card>
          )}
          {data.report ? (
            <Settling of={page}><Report r={data.report} /></Settling>
          ) : (
            <Card title="Δεν υπάρχει σύνοψη ακόμα">
              <p className="text-sm text-ink-300">
                Η πρώτη σύνοψη φτιάχνεται αυτόματα {athens(data.next_at)}, αρκεί να έχει ολοκληρωθεί έστω ένας κύκλος έρευνας και ο υπολογιστής να είναι
                ανοιχτός. Μπορείς και να τη φτιάξεις τώρα.
              </p>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
