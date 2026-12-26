"use client";

import Link from "next/link";
import { useState } from "react";
import { Settling, Trouble } from "@/components/data-state";
import { PutAwayCard } from "@/components/put-away";
import { PushCard } from "@/components/push-card";
import { Reminders } from "@/components/reminders";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select, Spinner, cx } from "@/components/ui";
import { del, post, put } from "@/lib/api";
import { athens, count } from "@/lib/format";
import { NOTIFICATIONS_CHANGED, useAction, useApi } from "@/lib/hooks";
import { TimePick } from "@/components/when";
import type { Delivery, NotificationItem, NotificationSettings } from "@/lib/types";
import { PHONE } from "@/lib/where";

const changed = () => window.dispatchEvent(new Event(NOTIFICATIONS_CHANGED));

const SEVERITY: Record<NotificationItem["severity"], { label: string; tone: "default" | "warn" | "loss" }> = {
  info: { label: "Ενημέρωση", tone: "default" },
  warning: { label: "Προσοχή", tone: "warn" },
  critical: { label: "Κρίσιμο", tone: "loss" },
};

const DELIVERY: Record<Delivery, { label: string; tone: "default" | "gain" | "warn" | "loss" } | null> = {
  off: null,
  held: { label: "σε αναμονή", tone: "warn" },
  sent: { label: "στάλθηκε", tone: "gain" },
  failed: { label: "απέτυχε", tone: "loss" },
};
const CHANNEL_EL: Record<string, string> = { push: "Οθόνη κινητού", telegram: "Telegram", email: "Email" };

function Item({ n, onRead }: { n: NotificationItem; onRead: (id: number) => void }) {
  const sev = SEVERITY[n.severity];
  const sent = Object.entries(n.deliveries).filter(([, d]) => DELIVERY[d]);
  return (
    <li className={cx("rounded-xl border p-4", n.read ? "border-ink-800 bg-ink-900/50" : "border-gold-600/40 bg-ink-900")}>
      <div className="flex flex-wrap items-center gap-2">
        {!n.read && <span className="h-2 w-2 rounded-full bg-gold-400" aria-label="Αδιάβαστη" />}
        <Badge tone={sev.tone}>{sev.label}</Badge>
        <span className="text-xs text-ink-400">{n.kind_el}</span>
        <span className="ml-auto text-xs text-ink-400">{athens(n.created_at)}</span>
      </div>
      <div className="mt-2 font-medium text-ink-100">{n.title}</div>
      <p className="mt-1 whitespace-pre-line text-sm text-ink-300">{n.body}</p>
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
        {n.link && (
          <Link href={n.link} onClick={() => !n.read && onRead(n.id)} className="text-gold-300 hover:text-gold-200">
            Άνοιγμα →
          </Link>
        )}
        {!n.read && (
          <button onClick={() => onRead(n.id)} className="text-ink-400 hover:text-ink-100">
            Σήμανση ως διαβασμένη
          </button>
        )}
        <span className="ml-auto flex flex-wrap gap-1.5">
          {sent.map(([c, d]) => (
            <Badge key={c} tone={DELIVERY[d]!.tone}>
              {CHANNEL_EL[c] ?? c}: {DELIVERY[d]!.label}
            </Badge>
          ))}
        </span>
      </div>
      {n.delivery_error && <p className="mt-2 text-xs text-loss">{n.delivery_error}</p>}
    </li>
  );
}

function Inbox({ outside }: { outside: boolean }) {
  const [unreadOnly, setUnreadOnly] = useState(false);
  const page = useApi<{ items: NotificationItem[]; unread: number }>(`/api/notifications?limit=150${unreadOnly ? "&unread_only=true" : ""}`);
  const { data, loading, reload, setData } = page;
  const act = useAction();

  async function read(id: number) {
    const ok = await act.run(() => post(`/api/notifications/${id}/read`));
    if (ok === undefined || !data) return;
    setData((d) => d && { items: d.items.map((x) => (x.id === id ? { ...x, read: true } : x)), unread: Math.max(0, d.unread - 1) });
    changed();
  }

  async function readAll() {
    const ok = await act.run(() => post("/api/notifications/read-all"));
    if (ok !== undefined) {
      void reload();
      changed();
    }
  }

  return (
    <Card
      title={`Ειδοποιήσεις${data ? ` · ${count(data.unread, "αδιάβαστη", "αδιάβαστες")}` : ""}`}
      subtitle={outside ? "Όλες μένουν εδώ. Ό,τι επιλέξεις έρχεται και στην οθόνη του κινητού, στο Telegram ή στο email σου." : "Όλες μένουν εδώ. Οι νέες βγαίνουν και πάνω δεξιά, σε όποια σελίδα κι αν είσαι."}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <Select className="w-36" value={unreadOnly ? "unread" : "all"} onChange={(e) => setUnreadOnly(e.target.value === "unread")} aria-label="Φίλτρο">
            <option value="all">Όλες</option>
            <option value="unread">Αδιάβαστες</option>
          </Select>
          <Button variant="ghost" onClick={readAll} disabled={act.busy || !data?.unread}>
            Όλες διαβάστηκαν
          </Button>
        </div>
      }
    >
      {act.error && <Alert tone="warning">{act.error}</Alert>}
      {loading && !data ? <Spinner /> : <Trouble of={page} />}
      {data && data.items.length === 0 && (
        <p className="text-sm text-ink-300">
          {unreadOnly ? "Καμία αδιάβαστη ειδοποίηση." : "Καμία ειδοποίηση ακόμα. Θα εμφανιστούν εδώ μετά από κάθε κύκλο έρευνας, όταν κάτι χρειάζεται την προσοχή σου."}
        </p>
      )}
      {data && data.items.length > 0 && (
        <Settling of={page}>
          <ul className="space-y-3">
            {data.items.map((n) => (
              <Item key={n.id} n={n} onRead={read} />
            ))}
          </ul>
        </Settling>
      )}
    </Card>
  );
}

function ChannelActions({ channel, configured, onSaved }: { channel: "telegram" | "email"; configured: boolean; onSaved: (s: NotificationSettings) => void }) {
  const act = useAction();
  const [ok, setOk] = useState(false);
  async function test() {
    setOk(false);
    const r = await act.run(() => post(`/api/notifications/channels/${channel}/test`));
    if (r !== undefined) setOk(true);
  }
  async function remove() {
    if (!window.confirm(`Να αφαιρεθεί το ${CHANNEL_EL[channel]}; Θα χρειαστεί να βάλεις ξανά τα στοιχεία του.`)) return;
    const r = await act.run(() => del<NotificationSettings>(`/api/notifications/channels/${channel}`));
    if (r) onSaved(r);
  }
  if (!configured) return null;
  return (
    <div className="mt-3 space-y-2">
      <div className="flex flex-wrap gap-2">
        <Button variant="ghost" onClick={test} disabled={act.busy}>
          Στείλε δοκιμαστικό
        </Button>
        <Button variant="danger" onClick={remove} disabled={act.busy}>
          Αφαίρεση
        </Button>
      </div>
      {ok && <Alert tone="success">Στάλθηκε. Αν δεν το βλέπεις σε λίγα δευτερόλεπτα, έλεγξε τα στοιχεία.</Alert>}
      {act.error && <Alert tone="warning">{act.error}</Alert>}
    </div>
  );
}

function TelegramCard({ s, onSaved }: { s: NotificationSettings; onSaved: (s: NotificationSettings) => void }) {
  const [token, setToken] = useState("");
  const [chat, setChat] = useState("");
  const act = useAction();
  const st = s.channel_state.telegram;
  async function save() {
    const r = await act.run(() => put<NotificationSettings>("/api/notifications/channels/telegram", { bot_token: token.trim(), chat_id: chat.trim() }));
    if (r) {
      setToken("");
      setChat("");
      onSaved(r);
    }
  }
  return (
    <Card
      title="Telegram"
      subtitle={st.configured ? `Ρυθμισμένο · chat ${st.chat}` : "Δωρεάν, με δικό σου bot. Ο κωδικός αποθηκεύεται κρυπτογραφημένος."}
      actions={st.configured ? <Badge tone="gain">Ενεργό</Badge> : <Badge>Όχι ακόμα</Badge>}
    >
      <ol className="mb-4 list-decimal space-y-1 pl-5 text-xs text-ink-300">
        <li>
          Στο Telegram άνοιξε τον <span className="text-ink-100">@BotFather</span>, γράψε <code className="text-gold-300">/newbot</code> και δώσε ένα όνομα. Θα σου
          δώσει ένα token (μοιάζει με 123456:ABC…).
        </li>
        <li>
          Άνοιξε το νέο σου bot και πάτα <span className="text-ink-100">Start</span> (αλλιώς δεν μπορεί να σου γράψει).
        </li>
        <li>
          Για το chat id: γράψε στον <span className="text-ink-100">@userinfobot</span> και θα σου απαντήσει με τον αριθμό σου.
        </li>
      </ol>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Token του bot">
          <Input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder={st.configured ? "αποθηκευμένο · γράψε νέο για αλλαγή" : "123456:ABC…"} />
        </Field>
        <Field label="Chat id">
          <Input value={chat} onChange={(e) => setChat(e.target.value)} placeholder="π.χ. 123456789" inputMode="numeric" />
        </Field>
      </div>
      <div className="mt-3">
        <Button onClick={save} disabled={act.busy || !token.trim() || !chat.trim()}>
          Αποθήκευση
        </Button>
      </div>
      {act.error && (
        <div className="mt-2">
          <Alert tone="warning">{act.error}</Alert>
        </div>
      )}
      <ChannelActions channel="telegram" configured={st.configured} onSaved={onSaved} />
    </Card>
  );
}

function EmailCard({ s, onSaved }: { s: NotificationSettings; onSaved: (s: NotificationSettings) => void }) {
  const [f, setF] = useState({ host: "smtp.gmail.com", port: "587", security: "starttls", username: "", password: "", from_addr: "", to_addr: "" });
  const act = useAction();
  const st = s.channel_state.email;
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  async function save() {
    const r = await act.run(() =>
      put<NotificationSettings>("/api/notifications/channels/email", { ...f, port: Number(f.port), from_addr: f.from_addr || f.username }),
    );
    if (r) {
      setF({ ...f, password: "" });
      onSaved(r);
    }
  }
  return (
    <Card
      title="Email"
      subtitle={st.configured ? `Ρυθμισμένο · προς ${st.to} μέσω ${st.host}` : "Δωρεάν, από το δικό σου email (SMTP). Ο κωδικός αποθηκεύεται κρυπτογραφημένος."}
      actions={st.configured ? <Badge tone="gain">Ενεργό</Badge> : <Badge>Όχι ακόμα</Badge>}
    >
      <p className="mb-4 text-xs text-ink-300">
        Για Gmail: ενεργοποίησε την επαλήθευση 2 βημάτων στον λογαριασμό Google και φτιάξε έναν «Κωδικό εφαρμογής» (Λογαριασμός Google → Ασφάλεια →
        Κωδικοί εφαρμογών). Βάλε αυτόν εδώ, όχι τον κανονικό σου κωδικό.
      </p>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="Διακομιστής SMTP">
          <Input value={f.host} onChange={set("host")} />
        </Field>
        <Field label="Θύρα">
          <Input value={f.port} onChange={set("port")} inputMode="numeric" />
        </Field>
        <Field label="Ασφάλεια">
          <Select value={f.security} onChange={set("security")}>
            <option value="starttls">STARTTLS (587)</option>
            <option value="ssl">SSL (465)</option>
          </Select>
        </Field>
        <Field label="Όνομα χρήστη (email)">
          <Input value={f.username} onChange={set("username")} autoComplete="off" placeholder="εσύ@gmail.com" />
        </Field>
        <Field label="Κωδικός (εφαρμογής)">
          <Input type="password" value={f.password} onChange={set("password")} autoComplete="new-password" placeholder={st.configured ? "αποθηκευμένος · γράψε νέο για αλλαγή" : ""} />
        </Field>
        <Field label="Αποστολή προς" hint="Μπορεί να είναι το ίδιο email.">
          <Input value={f.to_addr} onChange={set("to_addr")} placeholder="εσύ@gmail.com" />
        </Field>
      </div>
      <div className="mt-3">
        <Button onClick={save} disabled={act.busy || !f.username || !f.password || !f.to_addr}>
          Αποθήκευση
        </Button>
      </div>
      {act.error && (
        <div className="mt-2">
          <Alert tone="warning">{act.error}</Alert>
        </div>
      )}
      <ChannelActions channel="email" configured={st.configured} onSaved={onSaved} />
    </Card>
  );
}

function Preferences({ s, outside, onSaved }: { s: NotificationSettings; outside: boolean; onSaved: (s: NotificationSettings) => void }) {
  const [draft, setDraft] = useState(s);
  const act = useAction();
  const [saved, setSaved] = useState(false);

  // Adding or removing a channel (cards below) can switch it on or off: follow that, keep the other unsaved choices.
  const [serverChannels, setServerChannels] = useState(s.channels);
  if (s.channels !== serverChannels) {
    const moved = Object.fromEntries(Object.entries(s.channels).filter(([c, on]) => on !== serverChannels[c as keyof typeof s.channels]));
    setServerChannels(s.channels);
    setDraft((d) => ({ ...d, channels: { ...d.channels, ...moved } }));
  }

  function change(next: NotificationSettings) {
    setSaved(false);
    setDraft(next);
  }

  async function save() {
    setSaved(false);
    const r = await act.run(() =>
      put<NotificationSettings>("/api/notifications/settings", {
        kinds: draft.kinds,
        channels: draft.channels,
        quiet: draft.quiet,
        critical_during_quiet: draft.critical_during_quiet,
        daily_report_hour: draft.daily_report_hour,
        weekly_review_hour: draft.weekly_review_hour,
      }),
    );
    if (r) {
      onSaved(r);
      setDraft(r);
      setSaved(true);
    }
  }

  return (
    <Card
      title={outside ? "Τι, πού και πότε" : "Τι και πότε"}
      subtitle={outside ? "Εδώ στη λίστα βλέπεις πάντα όλες τις ειδοποιήσεις. Εδώ διαλέγεις για ποιες σε ειδοποιώ, και πού." : "Στη λίστα μπαίνουν πάντα όλες. Εδώ διαλέγεις ποιες βγαίνουν μπροστά σου, πάνω δεξιά."}
    >
      <div className="grid gap-6 lg:grid-cols-2">
        <div>
          {outside && (
            <>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-400">Κανάλια</h3>
          {(["push", "telegram", "email"] as const).map((c) => (
            <label key={c} className="flex items-center gap-2 py-1 text-sm">
              <input
                type="checkbox"
                checked={draft.channels[c]}
                disabled={!s.channel_state[c].configured}
                onChange={(e) => change({ ...draft, channels: { ...draft.channels, [c]: e.target.checked } })}
              />
              <span className={s.channel_state[c].configured ? "text-ink-100" : "text-ink-400"}>
                {CHANNEL_EL[c]} {!s.channel_state[c].configured && "(ρύθμισέ το πρώτα παρακάτω)"}
              </span>
            </label>
          ))}
            </>
          )}
          <h3 className="mb-2 mt-5 text-xs font-semibold uppercase tracking-wider text-ink-400">{outside ? "Τι να σου στέλνω" : "Για ποια να σε ειδοποιώ"}</h3>
          {Object.entries(s.kind_labels).map(([k, label]) => (
            <label key={k} className="flex items-center gap-2 py-1 text-sm text-ink-200">
              <input type="checkbox" checked={draft.kinds[k] ?? false} onChange={(e) => change({ ...draft, kinds: { ...draft.kinds, [k]: e.target.checked } })} />
              {label}
            </label>
          ))}
        </div>
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-ink-400">Ώρες ησυχίας (ώρα Ελλάδας)</h3>
          <label className="flex items-center gap-2 py-1 text-sm text-ink-200">
            <input type="checkbox" checked={draft.quiet.enabled} onChange={(e) => change({ ...draft, quiet: { ...draft.quiet, enabled: e.target.checked } })} />
            Χωρίς μηνύματα αυτές τις ώρες
          </label>
          <div className="mt-2 flex flex-wrap items-end gap-3">
            <div>
              <span className="mb-1 block text-xs font-medium text-ink-300">Από</span>
              <TimePick label="Ώρες ησυχίας από" value={draft.quiet.start} onChange={(v) => change({ ...draft, quiet: { ...draft.quiet, start: v } })} />
            </div>
            <div>
              <span className="mb-1 block text-xs font-medium text-ink-300">Έως</span>
              <TimePick label="Ώρες ησυχίας έως" value={draft.quiet.end} onChange={(v) => change({ ...draft, quiet: { ...draft.quiet, end: v } })} />
            </div>
          </div>
          <p className="mt-2 text-xs text-ink-400">
            Ό,τι προκύψει τότε περιμένει και έρχεται μετά σε ένα συγκεντρωτικό μήνυμα.{s.in_quiet_hours && " Τώρα είναι ώρες ησυχίας."}
          </p>
          <label className="mt-3 flex items-center gap-2 py-1 text-sm text-ink-200">
            <input type="checkbox" checked={draft.critical_during_quiet} onChange={(e) => change({ ...draft, critical_during_quiet: e.target.checked })} />
            Τα κρίσιμα (π.χ. hack σε νόμισμα που έχεις) να έρχονται αμέσως, ακόμα και τη νύχτα
          </label>
          <h3 className="mb-2 mt-5 text-xs font-semibold uppercase tracking-wider text-ink-400">Ημερήσια σύνοψη</h3>
          <Field label="Ώρα" hint="Φτιάχνεται από τον πιο πρόσφατο κύκλο έρευνας. Αν το GoldSeeker είναι κλειστό εκείνη την ώρα, μόλις ανοίξει.">
            <Select className="w-32" value={draft.daily_report_hour} onChange={(e) => change({ ...draft, daily_report_hour: Number(e.target.value) })}>
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>
                  {String(h).padStart(2, "0")}:00
                </option>
              ))}
            </Select>
          </Field>
          <h3 className="mb-2 mt-5 text-xs font-semibold uppercase tracking-wider text-ink-400">Εβδομαδιαία ανασκόπηση</h3>
          <Field label="Κάθε Κυριακή στις" hint="Αν το GoldSeeker είναι κλειστό εκείνη την ώρα, γράφεται μόλις ανοίξει.">
            <Select className="w-32" value={draft.weekly_review_hour} onChange={(e) => change({ ...draft, weekly_review_hour: Number(e.target.value) })}>
              {Array.from({ length: 24 }, (_, h) => (
                <option key={h} value={h}>
                  {String(h).padStart(2, "0")}:00
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </div>
      <div className="mt-5 flex items-center gap-3">
        <Button onClick={save} disabled={act.busy}>
          Αποθήκευση ρυθμίσεων
        </Button>
        {saved && <span className="text-sm text-gain">Αποθηκεύτηκαν</span>}
      </div>
      {act.error && (
        <div className="mt-2">
          <Alert tone="warning">{act.error}</Alert>
        </div>
      )}
      <p className="mt-4 text-xs text-ink-400">
        {outside && "Τα μηνύματα εκτός εφαρμογής λένε μόνο τι συνέβη (π.χ. «νέα πιθανή ευκαιρία: SOL»). Δεν περιέχουν ποτέ ποσά από το οικονομικό σου προφίλ ή το χαρτοφυλάκιο. "}
        Το GoldSeeker δεν αγοράζει και δεν πουλάει ποτέ μόνο του.
      </p>
    </Card>
  );
}

/** Nothing leaves the app until the owner asks for it: the other ways are one line, not three forms. */
function InAppOnly({ onMore }: { onMore: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-ink-700 bg-ink-900/60 px-4 py-3 text-sm text-ink-300">
      <span>Οι ειδοποιήσεις έρχονται <b className="font-medium text-ink-100">μόνο μέσα στην εφαρμογή</b>. Κινητό, Telegram και email είναι κλειστά.</span>
      <Button variant="ghost" onClick={onMore}>Θέλω και έξω από αυτήν</Button>
    </div>
  );
}

export default function NotificationsPage() {
  const page = useApi<NotificationSettings>("/api/notifications/settings");
  const { data, setData } = page;
  const [more, setMore] = useState(false);
  const outside = more || (data !== null && Object.values(data.channel_state).some((c) => c.configured));
  return (
    <div>
      <PageHeader title="Ειδοποιήσεις" subtitle="Ό,τι χρειάζεται την προσοχή σου: νέες ευκαιρίες, όρια τιμής, κρίσιμες ειδήσεις, όρια ρίσκου, αιτήματα του Κανόνα #1." />
      <div className="space-y-6">
        <Reminders />
        <Inbox outside={outside} />
        <PutAwayCard />
        <Trouble of={page} />
        {data && (
          <>
            <Preferences s={data} outside={outside} onSaved={setData} />
            {!outside && !PHONE && <InAppOnly onMore={() => setMore(true)} />}
            {outside && <div className="grid gap-6 lg:grid-cols-2">
              <PushCard onChanged={() => void page.reload()} />
              <TelegramCard s={data} onSaved={setData} />
              <EmailCard s={data} onSaved={setData} />
            </div>}
          </>
        )}
      </div>
    </div>
  );
}
