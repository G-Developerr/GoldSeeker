"use client";

import Link from "next/link";
import { useState } from "react";
import { Alert, Badge, Button, cx, Field, Input } from "@/components/ui";
import { del, patch, post } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import type { GitHubLink, Improvement } from "@/lib/types";
import { PHONE } from "@/lib/where";

const STATUS: Record<Improvement["status"], { label: string; tone: "default" | "gold" | "gain" | "warn" }> = {
  draft: { label: "Δεν στάλθηκε ακόμα", tone: "warn" },
  sent: { label: "Στάλθηκε", tone: "gold" },
  fixed: { label: "Έγινε", tone: "gain" },
  declined: { label: "Δεν θα γίνει", tone: "default" },
};

const linkButton =
  "inline-flex items-center justify-center rounded-lg border border-ink-600 px-3.5 py-2 pointer-coarse:min-h-10 text-sm font-medium text-ink-100 hover:border-gold-500 hover:text-gold-300";

/** One request: the exact text that would leave, and what may be done with it. Nothing goes before the owner presses. */
export function RequestCard({
  item,
  link,
  open: startsOpen,
  onChange,
  onRemoved,
}: {
  item: Improvement;
  link: GitHubLink;
  open: boolean;
  onChange: (i: Improvement) => void;
  onRemoved: () => void;
}) {
  const [open, setOpen] = useState(startsOpen);
  const [editing, setEditing] = useState<{ title: string; text: string } | null>(null);
  const [wentOut, setWentOut] = useState(false); // GitHub's own form was opened
  const [copied, setCopied] = useState(false);
  const action = useAction();
  const s = STATUS[item.status];
  const draft = item.status === "draft";
  const byHand = !PHONE && (!link.connected || link.refused);
  const path = `/api/improvements/${item.id}`;

  async function change(fn: () => Promise<Improvement>) {
    const r = await action.run(fn);
    if (r) onChange(r);
    return r;
  }

  async function save() {
    if (editing && (await change(() => patch<Improvement>(path, editing)))) setEditing(null);
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(`${item.title}\n\n${item.text}`);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      action.setError("Δεν μπόρεσα να το αντιγράψω. Διάλεξε το κείμενο με το ποντίκι.");
    }
  }

  async function remove() {
    if (!confirm(draft ? "Να διαγραφεί το αίτημα;" : "Να φύγει από τη λίστα; Στο GitHub μένει.")) return;
    if (await action.run(async () => (await del(path), true))) onRemoved();
  }

  return (
    <div className="rounded-xl border border-ink-700 bg-ink-850 p-4">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-start justify-between gap-3 text-left">
        <span className="min-w-0">
          <span className="block break-words font-medium text-ink-100">{item.title}</span>
          <span className="mt-1 flex flex-wrap items-center gap-2 text-xs text-ink-400">
            <Badge tone={s.tone}>{draft && item.lost ? "Δεν έφτασε" : item.fixed_in && item.status === "fixed" ? `${s.label} στην ${item.fixed_in}` : s.label}</Badge>
            {item.auto && <Badge>Το είδε μόνη της η εφαρμογή</Badge>}
            {item.count > 1 && <span>{item.count} φορές</span>}
            <span>{athens(item.last_at)}</span>
          </span>
        </span>
        <span className="shrink-0 text-xs text-gold-300">{open ? "Κλείσιμο" : "Δες το"}</span>
      </button>

      {draft && (item.lost || item.wanted) && (
        <p className="mt-2 text-xs text-ink-300">
          {item.lost && "Έγραφε «Στάλθηκε», αλλά στο GitHub δεν υπάρχει. "}
          {PHONE ? "Φεύγει μόλις πεις ναι στον υπολογιστή. " : link.refused ? "Λείπει μόνο η άδεια του κλειδιού. " : byHand ? "Θέλει μία σύνδεση, μία φορά. " : "Φεύγει μόνο του σε λίγα λεπτά. "}
          {byHand && <Link href="/improvements#connect" className="text-gold-300 underline">Δες πώς</Link>}
        </p>
      )}

      {item.reply && (
        <div className="mt-3 rounded-lg border border-gold-600/50 bg-gold-500/5 px-3.5 py-2.5 text-sm text-ink-100">
          <div className="mb-1 text-xs text-gold-300">Απάντηση{item.reply_at ? ` · ${athens(item.reply_at)}` : ""}</div>
          <p className="whitespace-pre-wrap break-words">{item.reply}</p>
          {item.fixed_in && item.installed === false && (
            <p className="mt-2 text-xs text-ink-300">
              Θέλει την έκδοση {item.fixed_in}. {PHONE ? "Στο κινητό έρχεται μόνη της." : <>Πώς τη βάζεις: <Link href="/health#upgrade-guide" className="text-gold-300 underline">οδηγός αναβάθμισης</Link></>}
            </p>
          )}
        </div>
      )}

      {action.error && <div className="mt-3"><Alert tone="critical">{action.error}</Alert></div>}

      {open && (
        <div className="mt-3 animate-fade space-y-3">
          {editing ? (
            <>
              <Field label="Τίτλος">
                <Input value={editing.title} maxLength={120} onChange={(e) => setEditing({ ...editing, title: e.target.value })} />
              </Field>
              <Field label="Κείμενο">
                <textarea
                  value={editing.text}
                  maxLength={6000}
                  rows={12}
                  onChange={(e) => setEditing({ ...editing, text: e.target.value })}
                  className="w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2 text-sm text-ink-100 focus:border-gold-500 focus:outline-none"
                />
              </Field>
              <div className="flex flex-wrap gap-2">
                <Button onClick={() => void save()} disabled={action.busy || editing.title.trim().length < 3 || editing.text.trim().length < 3}>Αποθήκευση</Button>
                <Button variant="ghost" onClick={() => setEditing(null)}>Άκυρο</Button>
              </div>
            </>
          ) : (
            <>
              <div className="max-h-96 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-ink-700 bg-ink-900 px-3.5 py-3 text-sm leading-relaxed text-ink-200">{item.text}</div>
              {draft && item.findings.length > 0 && (
                <Alert tone="warning">Το κείμενο περιέχει {item.findings.join(" και ")}. Σβήσ&apos; το πριν το στείλεις.</Alert>
              )}
              {draft && (
                <p className="text-xs text-ink-400">
                  Φεύγει ακριβώς αυτό το κείμενο. Όσο το αποθετήριο στο GitHub είναι δημόσιο, μπορεί να το διαβάσει οποιοσδήποτε.
                </p>
              )}
              <div className="flex flex-wrap items-center gap-2">
                {draft && (PHONE ? !item.wanted : link.connected) && (
                  <Button onClick={() => void change(() => post<Improvement>(`${path}/send`))} disabled={action.busy || item.findings.length > 0}>
                    {action.busy ? "Στέλνω…" : "Στείλ' το στο Claude"}
                  </Button>
                )}
                {draft && byHand && item.compose_url && item.findings.length === 0 && (
                  <a href={item.compose_url} target="_blank" rel="noopener noreferrer" onClick={() => setWentOut(true)} className={cx(linkButton, !wentOut && "border-gold-500 text-gold-300")}>
                    Άνοιγμα στο GitHub
                  </a>
                )}
                {draft && wentOut && byHand && (
                  <Button onClick={() => void change(() => post<Improvement>(`${path}/sent`))} disabled={action.busy}>Το έστειλα</Button>
                )}
                {item.url && (
                  <a href={item.url} target="_blank" rel="noopener noreferrer" className={linkButton}>Στο GitHub</a>
                )}
                {draft && <Button variant="ghost" onClick={() => setEditing({ title: item.title, text: item.text })}>Αλλαγή κειμένου</Button>}
                <Button variant="ghost" onClick={() => void copy()}>{copied ? "Αντιγράφηκε" : "Αντιγραφή"}</Button>
                <Button variant="danger" onClick={() => void remove()} disabled={action.busy}>Διαγραφή</Button>
              </div>
              {draft && wentOut && byHand && (
                <p className="text-xs text-ink-400">Στη σελίδα που άνοιξε πάτα το πράσινο κουμπί «Create». Μετά γύρισε εδώ και πάτα «Το έστειλα»: κοιτάζω αν έφτασε.</p>
              )}
            </>
          )}
        </div>
      )}
    </div>
  );
}
