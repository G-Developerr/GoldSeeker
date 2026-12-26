"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import { del, post, put } from "@/lib/api";
import { scrollStyle } from "@/lib/device";
import { athens, athensLocal, athensToIso } from "@/lib/format";
import { NOTIFICATIONS_CHANGED, useAction, useApi } from "@/lib/hooks";
import type { NotificationSettings, Reminder, Repeat, Wish } from "@/lib/types";
import { PHONE } from "@/lib/where";
import { Settling, Trouble } from "./data-state";
import { Alert, Badge, Button, Card, DrawnCheck, Field, Input, Select, Spinner, cx } from "./ui";
import { DateTimePick, inWords, partOfDay } from "./when";

const REPEAT: Record<Repeat, string> = { none: "Μία φορά", day: "Κάθε μέρα", week: "Κάθε εβδομάδα", month: "Κάθε μήνα" };
interface Draft { at: string; text: string; repeat: Repeat; outside: boolean }

/** Tomorrow at nine, Athens time. */
function tomorrow(): Draft {
  return { at: `${athensLocal(new Date(Date.now() + 86_400_000)).slice(0, 10)}T09:00`, text: "", repeat: "none", outside: false };
}

/** One press for the usual ones. */
function soon(now: Date): { label: string; at: string }[] {
  const local = (ms: number) => athensLocal(new Date(now.getTime() + ms));
  const at = local(3_600_000);
  const today = local(0);
  return [
    { label: "Σε 1 ώρα", at },
    ...(today.slice(11) < "19:30" ? [{ label: "Απόψε 20:00", at: `${today.slice(0, 10)}T20:00` }] : []),
    { label: "Αύριο 09:00", at: `${local(86_400_000).slice(0, 10)}T09:00` },
  ];
}

function ReminderForm({ start, id, messageId, label, onSaved, onCancel }: { start: Draft; id?: number; messageId?: number; label: string; onSaved: (r: Reminder) => void; onCancel?: () => void }) {
  const [d, setD] = useState(start);
  const act = useAction();
  const [noon, setNoon] = useState<string | null>(null); // the same time twelve hours later, when that was meant
  const outside = useApi<NotificationSettings>("/api/notifications/settings").data?.channels;
  const leaves = outside !== undefined && Object.values(outside).some(Boolean); // nothing leaves the app otherwise
  const put_ = (x: Partial<Draft>) => {
    act.setError(null);
    setNoon(null);
    setD({ ...d, ...x });
  };

  async function save(e: FormEvent) {
    e.preventDefault();
    const due = athensToIso(d.at);
    if (!d.text.trim()) return act.setError("Γράψε τι να σου θυμίσω.");
    if (!due) return act.setError("Διάλεξε μέρα και ώρα.");
    if (Date.parse(due) <= Date.now()) {
      const later = athensLocal(new Date(Date.parse(due) + 12 * 3_600_000));
      setNoon(later.slice(0, 10) === d.at.slice(0, 10) && Date.parse(athensToIso(later) ?? "") > Date.now() ? later : null);
      return act.setError(`${inWords(d.at) ?? "Αυτή η ώρα"}: έχει περάσει. Τώρα είναι ${athensLocal(new Date()).slice(11)}.`);
    }
    const body = { due_at: due, text: d.text.trim(), repeat: d.repeat, outside: d.outside, message_id: messageId };
    const r = await act.run(() => (id === undefined ? post<Reminder>("/api/reminders", body) : put<Reminder>(`/api/reminders/${id}`, body)));
    if (r) onSaved(r);
  }

  return (
    <form onSubmit={save} className="space-y-3">
      <Field label="Τι να σου θυμίσω">
        <Input value={d.text} maxLength={300} autoFocus={onCancel !== undefined} placeholder="π.χ. να δω τα stop μου" onChange={(e) => put_({ text: e.target.value })} />
      </Field>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="min-w-0">
          <DateTimePick label="Πότε (ώρα Ελλάδας)" value={d.at} onChange={(at) => put_({ at })} />
          <div className="mt-2 flex flex-wrap gap-1.5">
            {soon(new Date()).map((q) => (
              <button key={q.label} type="button" onClick={() => put_({ at: q.at })} className="rounded-full border border-ink-600 px-2.5 py-1 text-xs text-ink-200 hover:border-gold-500 hover:text-gold-300 pointer-coarse:py-2">{q.label}</button>
            ))}
          </div>
        </div>
        <Field label="Επανάληψη">
          <Select value={d.repeat} onChange={(e) => put_({ repeat: e.target.value as Repeat })}>
            {(Object.keys(REPEAT) as Repeat[]).map((k) => <option key={k} value={k}>{REPEAT[k]}</option>)}
          </Select>
        </Field>
      </div>
      {(leaves || d.outside) && <label className="flex items-start gap-2 text-xs text-ink-300">
        <input type="checkbox" className="mt-0.5" checked={d.outside} onChange={(e) => put_({ outside: e.target.checked })} />
        <span>Να φαίνονται τα λόγια μου και στο κινητό, στο Telegram ή στο email. Αλλιώς το μήνυμα γράφει μόνο ότι ήρθε η ώρα μιας υπενθύμισης.</span>
      </label>}
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      {noon && (
        <Button type="button" variant="ghost" onClick={() => { put_({ at: noon }); setNoon(null); }}>Εννοώ {noon.slice(11)}, {partOfDay(Number(noon.slice(11, 13)))}</Button>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={act.busy}>{act.busy ? "Μπαίνει…" : label}</Button>
        {onCancel && <Button type="button" variant="ghost" onClick={onCancel}>Άκυρο</Button>}
      </div>
    </form>
  );
}

function Row({ r, onChanged }: { r: Reminder; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  const edit = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (wasEditing.current && !editing) edit.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  const act = useAction();
  async function tell(f: () => Promise<unknown>) {
    if ((await act.run(f)) !== undefined) onChanged();
  }
  if (editing)
    return (
      <li className="min-w-0 rounded-xl border border-gold-600/40 bg-ink-900 p-4">
        <ReminderForm start={{ at: athensLocal(new Date(r.due_at)), text: r.text, repeat: r.repeat, outside: r.outside }} id={r.id} label="Αποθήκευση" onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); onChanged(); }} />
      </li>
    );
  return (
    <li className={cx("min-w-0 rounded-xl border p-4", r.waiting ? "border-gold-600/60 bg-gold-500/5" : "border-ink-800 bg-ink-900/50")}>
      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-400">
        {r.waiting && <Badge tone="gold">Ήρθε η ώρα</Badge>}
        <span className="tabular-nums">{athens(r.due_at)}</span>
        {r.repeat !== "none" && <span>· {r.repeat_el}</span>}
      </div>
      <p className="mt-1.5 break-words text-sm font-medium text-ink-100 [overflow-wrap:anywhere]">{r.text}</p>
      <div className="mt-3 flex flex-wrap gap-x-5 gap-y-2 text-xs">
        {r.waiting ? (
          <>
            <button type="button" disabled={act.busy} onClick={() => void tell(() => post(`/api/reminders/${r.id}/done`))} className="text-gold-300 hover:underline pointer-coarse:py-1.5">Έγινε</button>
            <button type="button" disabled={act.busy} onClick={() => void tell(() => post(`/api/reminders/${r.id}/tomorrow`))} className="text-gold-300 hover:underline pointer-coarse:py-1.5">Θύμισέ μου αύριο</button>
          </>
        ) : (
          <button ref={edit} type="button" onClick={() => setEditing(true)} className="text-gold-300 hover:underline pointer-coarse:py-1.5">Αλλαγή</button>
        )}
        <button
          type="button"
          disabled={act.busy}
          onClick={() => window.confirm("Να σβηστεί αυτή η υπενθύμιση;") && void tell(() => del(`/api/reminders/${r.id}`))}
          className="text-ink-400 hover:text-loss pointer-coarse:py-1.5"
        >
          Διαγραφή
        </button>
      </div>
      {act.error && <p className="mt-2 text-xs text-loss" role="alert">{act.error}</p>}
    </li>
  );
}

export function Reminders() {
  const own = useApi<{ items: Reminder[] }>("/api/reminders");
  const [adding, setAdding] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const ready = own.data !== null;
  const add = useRef<HTMLButtonElement>(null);
  const wasAdding = useRef(false);
  useEffect(() => {
    if (wasAdding.current && !adding) add.current?.focus(); // back to where the form was opened from
    wasAdding.current = adding;
  }, [adding]);
  useEffect(() => {
    // The card grows after the page has opened, so the browser's own jump lands too early.
    if (ready && window.location.hash === "#reminders") box.current?.scrollIntoView({ block: "start" });
  }, [ready]);
  const changed = () => {
    void own.reload();
    window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));
    window.setTimeout(() => add.current?.focus({ preventScroll: true }), 0); // the button that was pressed may be gone
  };
  return (
    <div id="reminders" ref={box} className="scroll-mt-20">
      <Card
        title="Υπενθυμίσεις"
        subtitle={`Τις βάζεις εδώ, ή τις λες στον βοηθό: «θύμισέ μου αύριο το πρωί να δω τα stop μου». ${PHONE ? "Στο κινητό έρχονται όσο είναι ανοιχτή η εφαρμογή." : "Έρχονται όσο η εφαρμογή δουλεύει, και με κλειστό παράθυρο."}`}
        actions={!adding && <Button ref={add} variant="ghost" className="shrink-0 whitespace-nowrap" onClick={() => setAdding(true)}>Νέα υπενθύμιση</Button>}
      >
        {adding && (
          <div className="mb-5 rounded-xl border border-ink-700 p-4">
            <ReminderForm start={tomorrow()} label="Βάλε την υπενθύμιση" onCancel={() => setAdding(false)} onSaved={() => { setAdding(false); changed(); }} />
          </div>
        )}
        {own.loading && !own.data ? <Spinner /> : <Trouble of={own} />}
        {own.data?.items.length === 0 && !adding && <p className="text-sm text-ink-300">Καμία υπενθύμιση ακόμα.</p>}
        {own.data && own.data.items.length > 0 && (
          <Settling of={own}>
            <ul className="grid grid-cols-1 gap-3 md:grid-cols-2">{own.data.items.map((r) => <Row key={`${r.id}-${r.due_at}`} r={r} onChanged={changed} />)}</ul>
          </Settling>
        )}
      </Card>
    </div>
  );
}

/** Under the assistant's answer: what it understood, for the owner to correct and save. */
export function ReminderDraft({ messageId, isNew }: { messageId: number; isNew: boolean }) {
  const act = useAction();
  const { run } = act;
  const [wish, setWish] = useState<Wish | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  useEffect(() => {
    let here = true;
    void run(() => post<Wish>("/api/reminders/read", { message_id: messageId })).then((w) => { if (here && w) setWish(w); });
    return () => { here = false; };
  }, [messageId, run]);
  const box = useRef<HTMLDivElement>(null);
  const shown = isNew && wish !== null;
  useEffect(() => {
    if (shown) box.current?.scrollIntoView({ block: "end", behavior: scrollStyle() }); // down to its button
  }, [shown]);
  if (saved || wish?.saved)
    return (
      <p className="mt-2 flex items-center gap-2 px-1 text-sm text-gain" role="status">
        <DrawnCheck /> {saved ? `Μπήκε για ${athens(saved)}` : "Αυτή η υπενθύμιση έχει μπει."}
      </p>
    );
  if (!wish) return act.error ? <p className="mt-2 px-1 text-xs text-loss">{act.error}</p> : null;
  const start = tomorrow();
  return (
    <div ref={box} className="mt-2 animate-rise scroll-mb-4 rounded-xl border border-gold-600/40 bg-ink-900 p-4">
      <ReminderForm
        start={{ ...start, at: wish.due_at && !wish.past ? athensLocal(new Date(wish.due_at)) : wish.past ? "" : start.at, text: wish.text, repeat: wish.repeat }}
        messageId={messageId}
        label="Βάλε την υπενθύμιση"
        onSaved={(r) => { setSaved(r.due_at); window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED)); }}
      />
    </div>
  );
}
