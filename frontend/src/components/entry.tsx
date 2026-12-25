"use client";

import Link from "next/link";
import { athens } from "@/lib/format";
import type { Digest, DigestEntry } from "@/lib/types";
import { Criteria } from "./criteria";
import { Pct } from "./learning";
import { StatusBadge } from "./market";
import { Card, cx } from "./ui";

const LIST: Record<DigestEntry["kind"], string> = {
  ready: "Πέρασαν όλους τους ελέγχους",
  confirm: "Έχουν καλή εικόνα στην τιμή και περιμένουν τους υπόλοιπους ελέγχους",
  waiting: "Τα κριτήριά μας, ένα ένα, για όσα έχουν καλή εικόνα στην τιμή",
  nearest: "Τα πιο κοντά στο όριο, μόνο για παρακολούθηση",
  old: "",
};

const LINK = "rounded-lg border border-ink-700 px-3 py-1.5 text-gold-300 hover:border-gold-600 pointer-coarse:py-2.5";

/** «Σε ποιο να μπω;»: one clear answer with names, also on the days when it is «σε κανένα». */
export function Entry({ d, next }: { d: Digest; next: string | null }) {
  const e = d.entry;
  if (!e) return null;
  const go = e.kind === "ready";
  return (
    <Card
      title="Σε ποιο να μπω;"
      subtitle={`Έλεγχος: ${athens(e.at)}${next ? ` · Επόμενος: ${athens(next)}` : ""} · Έρχεται ειδοποίηση μετά από κάθε έλεγχο. Την αγορά την αποφασίζεις και την κάνεις πάντα εσύ.`}
      actions={<Link href="/opportunities" className="shrink-0 text-xs text-gold-300 hover:underline">Ευκαιρίες →</Link>}
    >
      <p className={cx("text-lg font-semibold", go ? "text-gain" : "text-ink-100")}>{e.answer}</p>
      <p className="mt-1 text-sm text-ink-200">{e.why}</p>

      {e.coins.length > 0 && (
        <div className="mt-4">
          <p className="mb-2 text-xs text-ink-400">{LIST[e.kind]}</p>
          <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {e.coins.map((c) => (
              <li key={c.coingecko_id} className="min-w-0">
                <Link href={go ? `/check?coin=${encodeURIComponent(c.coingecko_id)}` : `/asset?id=${encodeURIComponent(c.coingecko_id)}`} className="lit block h-full rounded-lg border border-ink-700 p-3 hover:border-gold-600">
                  <span className="flex items-center justify-between gap-2">
                    <span className="min-w-0 truncate font-semibold">{c.symbol} <span className="text-xs font-normal text-ink-400">{c.name}</span></span>
                    <StatusBadge s={c.status} waitsForBtc={e.kind === "waiting"} />
                  </span>
                  <span className="mt-1.5 flex justify-between gap-2 text-xs text-ink-400">
                    <span>Εικόνα τιμής <b className="tabular-nums text-ink-100">{c.technical_score ?? "—"}</b>, θέλει {e.min_score}</span>
                    <span><Pct v={c.change_7d_pct} /> 7 ημ.</span>
                  </span>
                  {c.passes && !go && <span className="mt-1.5 block text-xs font-medium text-gold-300">Περνά όλα τα άλλα κριτήρια</span>}
                  {c.checks.length > 0 && <Criteria checks={c.checks} />}
                  {c.warnings_el.length > 0 && <span className="mt-2 block text-xs text-warn">{c.warnings_el.join(" · ")}</span>}
                </Link>
              </li>
            ))}
          </ul>
          {e.more > 0 && <p className="mt-2 text-xs text-ink-400">Και άλλα {e.more} στις Ευκαιρίες.</p>}
          {!go && <p className="mt-2 text-xs text-warn">Δεν είναι πρόταση για αγορά. Το ότι είναι εδώ δεν σημαίνει ότι θα ανέβουν.</p>}
        </div>
      )}

      {e.avoid > 0 && !go && (
        <p className="mt-4 text-sm text-ink-300">
          «Αποφυγή» έχουν {e.avoid} από τα {e.analysed} που αναλύθηκαν: πτωτική τάση ή αδύναμη εικόνα τώρα. Αλλάζει μόνο του όταν γυρίσει η τιμή.
        </p>
      )}
      {!go && e.kind !== "old" && (
        <div className="mt-4 flex flex-wrap items-center gap-2 text-sm">
          <span className="text-ink-300">Μέχρι τότε:</span>
          <Link href="/paper" className={LINK}>Εξάσκηση με εικονικά χρήματα</Link>
          {d.money.real_money_allowed && <Link href="/plan" className={LINK}>Μηνιαίο πλάνο σε δόσεις</Link>}
        </div>
      )}
    </Card>
  );
}
