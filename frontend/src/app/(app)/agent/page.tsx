"use client";

import Link from "next/link";
import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { AGENT_RENAMED, AgentAvatar, BRAIN_LABEL } from "@/components/agent";
import { Trouble } from "@/components/data-state";
import { RequestCard } from "@/components/improvement";
import { OnComputer } from "@/components/on-computer";
import { ReminderDraft } from "@/components/reminders";
import { Alert, Badge, Button, Card, cx, DrawnCheck, Field, Input, Select, Spinner } from "@/components/ui";
import { Slider } from "@/components/motion";
import { del, get, post, put } from "@/lib/api";
import { ASK_EVENT, takeOver } from "@/lib/ask";
import { athens, money, spent } from "@/lib/format";
import { scrollStyle } from "@/lib/device";
import { useAction, useApi } from "@/lib/hooks";
import { QUESTIONS } from "@/lib/questions";
import type { AgentBrain, AgentMessage, AgentStatus, GitHubLink, Improvement, Improvements, OllamaModels } from "@/lib/types";

const BRAIN_OPTIONS: { value: AgentBrain; label: string }[] = [
  { value: "auto", label: "Αυτόματα (Claude αν έχει εγκεκριμένο όριο, αλλιώς δωρεάν· Ollama όταν δεν είμαι σίγουρος)" },
  { value: "local", label: "Μόνο δωρεάν απαντήσεις" },
  { value: "ollama", label: "Ollama (τοπικό μοντέλο στον υπολογιστή σου)" },
  { value: "claude", label: "Claude (μόνο με κλειδί και όριο στον Κανόνα #1)" },
];

function brainTone(b: AgentMessage["brain"]): "gold" | "gain" | "default" {
  return b === "claude" ? "gold" : b === "ollama" ? "gain" : "default";
}

function Chips({ items, onPick, disabled }: { items: string[]; onPick: (q: string) => void; disabled?: boolean }) {
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((s) => (
        <button
          key={s}
          type="button"
          disabled={disabled}
          onClick={() => onPick(s)}
          className="rounded-full border border-ink-700 px-3 py-1 text-xs text-ink-300 hover:border-gold-500 hover:text-gold-300 disabled:opacity-50"
        >
          {s}
        </button>
      ))}
    </div>
  );
}

/** Ready questions by topic, one topic at a time so that they fit on a phone. */
function Ideas({ onPick }: { onPick: (q: string) => void }) {
  const [at, setAt] = useState(0);
  return (
    <div id="ideas" className="mb-3 animate-rise">
      <div className="relative mb-2 flex flex-wrap gap-1" role="group" aria-label="Θέμα">
        <Slider at={at} />
        {QUESTIONS.map((g, i) => (
          <button key={g.topic} type="button" aria-pressed={i === at} data-on={i === at || undefined} onClick={() => setAt(i)} className={cx("rounded-md px-2.5 py-1 text-xs pointer-coarse:py-2", i === at ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}>
            {g.topic}
          </button>
        ))}
      </div>
      <div key={at} className="animate-rise"><Chips items={QUESTIONS[at].items} onPick={onPick} /></div>
    </div>
  );
}

type Made = { item: Improvement; link: GitHubLink };

/** The request an answer is about, with its state now. */
function RequestOf({ id, isNew }: { id: number; isNew: boolean }) {
  const all = useApi<Improvements>("/api/improvements");
  const item = all.data?.items.find((i) => i.id === id);
  const box = useRef<HTMLDivElement>(null);
  const shown = isNew && item !== undefined;
  useEffect(() => {
    if (shown) box.current?.scrollIntoView({ block: "nearest", behavior: scrollStyle() });
  }, [shown]);
  if (!all.data || !item) return null;
  const items = (fn: (x: Improvement[]) => Improvement[]) => all.setData((d) => d && { ...d, items: fn(d.items) });
  return (
    <div ref={box} className="mt-2 animate-rise">
      <RequestCard
        key={item.status}
        item={item}
        link={all.data}
        open={item.status === "draft"}
        onChange={(n) => items((x) => x.map((i) => (i.id === n.id ? n : i)))}
        onRemoved={() => items((x) => x.filter((i) => i.id !== id))}
      />
    </div>
  );
}

/** An answer that did not help, or something broken: one press writes the request and sends it to the developer. */
function AskForIt({ m }: { m: AgentMessage }) {
  const [made, setMade] = useState<Made | null>(null);
  const [asking, setAsking] = useState(false);
  const action = useAction();
  const card = useRef<HTMLDivElement>(null);
  const id = made?.item.id;
  useEffect(() => {
    if (id) card.current?.scrollIntoView({ block: "nearest", behavior: scrollStyle() }); // the send button too
  }, [id]);

  const body = { kind: m.offer ?? "missing", message_id: m.id };

  async function send() {
    const r = await action.run(() => post<GitHubLink & { item: Improvement; problem: string | null }>("/api/improvements/send", body));
    if (!r) return;
    setMade({ item: r.item, link: r });
    if (r.problem) action.setError(r.problem);
  }

  async function write() {
    const r = await action.run(async () => {
      const item = await post<Improvement>("/api/improvements", body);
      return { item, link: await get<Improvements>("/api/improvements") };
    });
    if (r) setMade(r);
  }

  if (made) {
    return (
      <div ref={card} className="mt-2 animate-rise space-y-2">
        {action.error && made.item.status === "draft" && <Alert tone="warning">Δεν έφυγε ακόμα. {action.error}</Alert>}
        {made.item.status === "sent" && <p role="status" className="flex items-center gap-2 px-1 text-sm text-gain"><DrawnCheck /> Στάλθηκε. Μόλις έρθει απάντηση, σε ειδοποιώ.</p>}
        <RequestCard key={made.item.status} item={made.item} link={made.link} open={made.item.status === "draft"} onChange={(item) => setMade({ ...made, item })} onRemoved={() => setMade(null)} />
      </div>
    );
  }
  return (
    <div className="mt-2 px-1">
      {m.offer || asking ? (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => void send()} disabled={action.busy}>{action.busy ? "Στέλνω…" : "Στείλ' το στο Claude"}</Button>
          <Button variant="ghost" onClick={() => void write()} disabled={action.busy}>Δες πρώτα τι γράφει</Button>
          <p className="basis-full text-[11px] text-ink-400">Φεύγει χωρίς ποσά και προσωπικά. Όσο το GitHub είναι δημόσιο, το βλέπει ο καθένας.</p>
        </div>
      ) : (
        <button type="button" onClick={() => setAsking(true)} className="py-1 text-[11px] text-ink-400 underline-offset-2 hover:text-gold-300 hover:underline">
          Δεν με κάλυψε
        </button>
      )}
      {action.error && <div className="mt-2"><Alert tone="critical">{action.error}</Alert></div>}
    </div>
  );
}

function Bubble({ m, name, isNew, draft, onAsk }: { m: AgentMessage; name: string; isNew: boolean; draft: boolean; onAsk?: (q: string) => void }) {
  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl rounded-br-md bg-gold-500/15 px-4 py-2.5 text-sm text-ink-100">
          {m.content}
        </div>
      </div>
    );
  }
  return (
    <div className={cx("flex items-start gap-3", isNew && "animate-rise")}>
      <AgentAvatar size={32} still={!isNew} glad={isNew} />
      <div className="min-w-0 max-w-[85%]">
        <div className="whitespace-pre-wrap break-words rounded-2xl rounded-tl-md border border-ink-700 bg-ink-850 px-4 py-2.5 text-sm leading-relaxed text-ink-100">
          {m.content}
          {m.links.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-t border-ink-700 pt-2 text-xs">
              {m.links.map((l) => (
                <Link key={l.href} href={l.href} className="text-gold-300 hover:underline">
                  {l.label} →
                </Link>
              ))}
            </div>
          )}
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-2 px-1 text-[11px] text-ink-400">
          <span>{name}</span>
          {m.private && <Badge tone="gain">Ιδιωτικό: έμεινε στη συσκευή σου</Badge>}
          {m.brain && <Badge tone={brainTone(m.brain)}>{BRAIN_LABEL[m.brain] ?? m.brain}</Badge>}
          {m.cost_eur && Number(m.cost_eur) > 0 && <span>κόστος {spent(m.cost_eur)}</span>}
          {m.created_at && <span>{athens(m.created_at)}</span>}
        </div>
        {m.sources.length > 0 && <div className="mt-1 px-1 text-[11px] text-ink-400">Πηγές: {m.sources.join(" · ")}</div>}
        {m.note && <div className="mt-1 px-1 text-[11px] text-warn">{m.note}</div>}
        {draft && <ReminderDraft messageId={m.id} isNew={isNew} />}
        {m.request ? (onAsk || isNew ? <RequestOf id={m.request} isNew={isNew} /> : null) : (m.offer || onAsk) && <AskForIt m={m} />}
        {onAsk && m.ask.length > 0 && (
          <div className="mt-2 px-1">
            <Chips items={m.ask} onPick={onAsk} />
          </div>
        )}
      </div>
    </div>
  );
}

function LocalModel({ onChanged }: { onChanged: () => void }) {
  const ollama = useApi<OllamaModels>("/api/agent/ollama");
  const action = useAction();
  const o = ollama.data;

  async function choose(model: string) {
    if (await action.run(() => put("/api/agent/settings", { ollama_model: model }))) {
      void ollama.reload();
      onChanged();
    }
  }

  return (
    <Card title="Τοπικό μοντέλο (Ollama)" subtitle="Δωρεάν · τρέχει στον υπολογιστή σου, τα δεδομένα δεν φεύγουν από αυτόν">
      {action.error && <Alert tone="critical">{action.error}</Alert>}
      {!o && ollama.loading ? <Spinner /> : <Trouble of={ollama} />}
      {o && !o.running && (
        <div className="space-y-2 text-sm text-ink-300">
          <p>Δεν βρήκα το Ollama να τρέχει σε αυτόν τον υπολογιστή. Είναι προαιρετικό: βοηθάει σε ελεύθερες ερωτήσεις.</p>
          <ol className="ml-5 list-decimal space-y-1">
            <li>Εγκατέστησε το Ollama από το ollama.com.</li>
            <li>Κατέβασε από εκεί ένα μοντέλο που χωράει στη μνήμη σου (με 8 GB μνήμη, έως περίπου 4 δισ. παραμέτρους).</li>
            <li>Γύρισε εδώ και πάτα «Έλεγχος ξανά».</li>
          </ol>
          <Button variant="ghost" onClick={() => void ollama.reload()}>
            Έλεγχος ξανά
          </Button>
        </div>
      )}
      {o?.running && (
        <Field label="Μοντέλο" hint="Τα μοντέλα «cloud» του Ollama δεν εμφανίζονται: τρέχουν αλλού και μπορεί να χρεώνουν.">
          <Select value={o.selected ?? ""} onChange={(e) => void choose(e.target.value)} disabled={action.busy}>
            <option value="">Κανένα</option>
            {o.selected && !o.models.includes(o.selected) && <option value={o.selected}>{o.selected} (δεν βρέθηκε)</option>}
            {o.models.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
        </Field>
      )}
    </Card>
  );
}

function Settings({ status, onChanged }: { status: AgentStatus; onChanged: () => void }) {
  const [name, setName] = useState(status.name);
  const [key, setKey] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const action = useAction();
  const c = status.claude;

  async function saveName(e: FormEvent) {
    e.preventDefault();
    const r = await action.run(() => put<{ name: string }>("/api/agent/settings", { name }));
    if (r) {
      window.dispatchEvent(new CustomEvent(AGENT_RENAMED, { detail: r.name }));
      setSaved("Το όνομα αποθηκεύτηκε.");
      onChanged();
    }
  }

  async function saveBrain(brain: AgentBrain) {
    if (await action.run(() => put("/api/agent/settings", { brain }))) onChanged();
  }

  async function saveKey(e: FormEvent) {
    e.preventDefault();
    if (await action.run(() => put("/api/agent/claude-key", { api_key: key.trim() }))) {
      setKey("");
      setSaved("Το κλειδί αποθηκεύτηκε κρυπτογραφημένο.");
      onChanged();
    }
  }

  async function removeKey() {
    if (!confirm("Να διαγραφεί το κλειδί του Claude API;")) return;
    if (await action.run(() => del("/api/agent/claude-key"))) onChanged();
  }

  async function clearHistory() {
    if (!confirm("Να διαγραφεί όλη η συνομιλία;")) return;
    if (await action.run(() => del("/api/agent/messages"))) onChanged();
  }

  return (
    <div className="space-y-4">
      {action.error && <Alert tone="critical">{action.error}</Alert>}
      {saved && <Alert tone="success">{saved}</Alert>}
      <OnComputer what="Το όνομα του βοηθού, ο τρόπος που απαντάει και το κλειδί του Claude αλλάζουν στον υπολογιστή.">
      <Card title="Όνομα και τρόπος απάντησης">
        <form onSubmit={saveName} className="flex flex-wrap items-end gap-3">
          <div className="min-w-48 flex-1">
            <Field label="Όνομα βοηθού" hint={`Προεπιλογή: ${status.default_name}`}>
              <Input value={name} maxLength={24} onChange={(e) => setName(e.target.value)} />
            </Field>
          </div>
          <Button type="submit" disabled={action.busy || !name.trim() || name.trim() === status.name}>
            Αποθήκευση
          </Button>
        </form>
        <div className="mt-4">
          <Field label="Ποιος απαντάει">
            <Select value={status.brain} onChange={(e) => void saveBrain(e.target.value as AgentBrain)} disabled={action.busy}>
              {BRAIN_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </Select>
          </Field>
          <p className="mt-2 text-xs text-ink-400">
            Οι δωρεάν απαντήσεις βγαίνουν από τα δεδομένα της εφαρμογής και από δημόσιες πηγές. Ερωτήσεις για το
            χαρτοφυλάκιο και το paper trading απαντιούνται πάντα εδώ και δεν στέλνονται ποτέ σε AI.
          </p>
        </div>
      </Card>

      <LocalModel onChanged={onChanged} />

      <Card title="Σύνδεση με Claude" subtitle="Πληρωμή ανά χρήση · μόνο με το δικό σου ΟΚ (Κανόνας #1)">
        <div className="space-y-2 text-sm text-ink-300">
          <p>
            Για ελεύθερη συζήτηση ο βοηθός μπορεί να ρωτάει το Claude. Χρειάζονται δύο πράγματα, και τα δύο από εσένα:
          </p>
          <ol className="ml-5 list-decimal space-y-1">
            <li>
              Κλειδί <b>Claude API</b> από το console.anthropic.com (λογαριασμός Console, χωριστός από το claude.ai). Η
              συνδρομή claude.ai δεν μπορεί να χρησιμοποιηθεί από εφαρμογές.
            </li>
            <li>
              Μηνιαίο όριο για το «Claude API» στη σελίδα{" "}
              <Link href="/rule-1" className="text-gold-300 underline">
                Κανόνας #1
              </Link>
              . Χωρίς όριο δεν γίνεται καμία κλήση. Με όριο, δεν ξεπερνιέται ποτέ.
            </li>
          </ol>
          <p className="text-xs text-ink-400">
            Ένα μήνυμα κοστίζει συνήθως λίγα λεπτά του ευρώ. Πριν από κάθε κλήση δεσμεύεται το χειρότερο δυνατό κόστος,
            οπότε στο τέλος του ορίου σταματάει λίγο νωρίτερα. Στο Claude στέλνονται μόνο τα δεδομένα έρευνας και τα
            υπολογισμένα όριά σου, ποτέ μισθός, έξοδα ή αποταμιεύσεις.
          </p>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-ink-700 p-3 text-sm">
            <div className="text-xs text-ink-400">Κλειδί</div>
            <div className={c.key_saved ? "text-gain" : "text-ink-300"}>{c.key_saved ? "Αποθηκευμένο" : "Δεν υπάρχει"}</div>
          </div>
          <div className="rounded-lg border border-ink-700 p-3 text-sm">
            <div className="text-xs text-ink-400">Μηνιαίο όριο</div>
            <div className={c.budget_eur ? "text-ink-100" : "text-warn"}>{c.budget_eur ? money(c.budget_eur) : "Κλειδωμένο"}</div>
          </div>
          <div className="rounded-lg border border-ink-700 p-3 text-sm">
            <div className="text-xs text-ink-400">Ξοδεύτηκαν αυτόν τον μήνα</div>
            <div className="text-ink-100">
              {spent(c.spent_this_month_eur)}
              {c.remaining_eur !== null && <span className="text-xs text-ink-400"> · απομένουν {money(c.remaining_eur)}</span>}
            </div>
          </div>
        </div>
        <form onSubmit={saveKey} className="mt-4 flex flex-wrap items-end gap-3">
          <div className="min-w-56 flex-1">
            <Field label={c.key_saved ? "Αντικατάσταση κλειδιού" : "Κλειδί Claude API"} hint="Ξεκινάει με sk-ant-. Αποθηκεύεται κρυπτογραφημένο και δεν εμφανίζεται ξανά.">
              <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder="sk-ant-..." />
            </Field>
          </div>
          <Button type="submit" disabled={action.busy || !key.trim().startsWith("sk-ant-")}>
            Αποθήκευση κλειδιού
          </Button>
          {c.key_saved && (
            <Button type="button" variant="danger" onClick={() => void removeKey()} disabled={action.busy}>
              Διαγραφή
            </Button>
          )}
        </form>
        <p className="mt-3 text-xs text-ink-400">
          Κατάσταση: {status.claude_ready ? "έτοιμο — το Claude απαντάει μέσα στο όριο που ενέκρινες." : "ανενεργό — απαντάω δωρεάν με τα δεδομένα της εφαρμογής."}
        </p>
      </Card>
      </OnComputer>

      <Card title="Ιστορικό">
        <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-ink-300">
          <span>Μηνύματα: {status.message_count}</span>
          <Button variant="danger" onClick={() => void clearHistory()} disabled={action.busy || status.message_count === 0}>
            Διαγραφή συνομιλίας
          </Button>
        </div>
      </Card>
    </div>
  );
}

export default function AgentPage() {
  const status = useApi<AgentStatus>("/api/agent");
  const history = useApi<AgentMessage[]>("/api/agent/messages?limit=200");
  const [text, setText] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [next, setNext] = useState<string[]>([]); // asked from the search box while an answer was on its way
  const [ideas, setIdeas] = useState<boolean | null>(null); // null: open only while nothing has been asked yet
  const [tab, setTab] = useState<"chat" | "settings">("chat");
  const [answered, setAnswered] = useState<AgentMessage["id"] | null>(null); // the answer that just came
  const action = useAction();
  const boxRef = useRef<HTMLDivElement>(null);
  const opened = useRef(false);
  const name = status.data?.name ?? "Τζίνι";
  const messages = history.data ?? [];
  const lastWish = messages.slice(-6).findLast((m) => m.remind)?.id; // its form stays, also after another question or two
  const showIdeas = ideas ?? (history.data !== null && messages.length === 0);

  // The newest message is always in view: at once when the page opens, gliding afterwards.
  const loaded = Boolean(status.data && history.data);
  useEffect(() => {
    const box = boxRef.current;
    if (tab !== "chat") opened.current = false;
    if (!box || !loaded || tab !== "chat") return;
    box.scrollTo({ top: box.scrollHeight, behavior: opened.current ? scrollStyle() : "instant" });
    opened.current = true;
  }, [messages.length, pending, loaded, tab]);

  async function send(question: string) {
    const q = question.trim();
    if (!q || pending) return;
    setText((t) => (t.trim() === q ? "" : t)); // a suggestion was pressed: what is half written stays
    setPending(q);
    const r = await action.run(() => post<{ question: AgentMessage; answer: AgentMessage }>("/api/agent/chat", { message: q }));
    setPending(null);
    if (r) {
      setAnswered(r.answer.id);
      const isNew = (m: AgentMessage) => m.id !== r.question.id && m.id !== r.answer.id;
      // Asked before the conversation was here: load all of it, with these two in it.
      if (history.data === null) void history.reload();
      else history.setData((old) => [...(old ?? []).filter(isNew), r.question, r.answer]);
      void status.reload(); // message count and Claude spend in the settings tab
    } else {
      setText((t) => (t.trim() ? `${t.trimEnd()}\n${q}` : q)); // keep the question so it can be sent again
    }
  }

  // A question typed in the search box or on the first screen: sent once the conversation is here.
  const ready = history.data !== null;
  const sendLatest = useRef(send);
  const busy = useRef(false);
  useEffect(() => {
    sendLatest.current = send;
    busy.current = pending !== null;
  });
  useEffect(() => {
    if (pending !== null || next.length === 0) return;
    if (action.error) {
      // The one before it was not answered: these wait in the box too, instead of failing one by one.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setText((t) => [t.trimEnd(), ...next].filter(Boolean).join("\n"));
      setNext([]);
      return;
    }
    setNext(next.slice(1));
    void sendLatest.current(next[0]);
  }, [pending, next, action.error]);
  useEffect(() => {
    if (!ready) return;
    const take = () => {
      const q = takeOver();
      if (!q) return;
      setTab("chat");
      if (busy.current) setNext((n) => [...n, q]);
      else void sendLatest.current(q);
    };
    take();
    window.addEventListener(ASK_EVENT, take);
    return () => window.removeEventListener(ASK_EVENT, take);
  }, [ready]);

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(text);
    }
  }

  function refreshAll() {
    void status.reload();
    void history.reload();
  }

  const brainNow = status.data
    ? status.data.brain === "local"
      ? "Δωρεάν απαντήσεις"
      : status.data.claude_ready && (status.data.brain === "auto" || status.data.brain === "claude")
        ? "Claude (μέσα στο όριό σου)"
        : status.data.ollama.configured && status.data.brain !== "claude"
          ? "Δωρεάν, με Ollama για ελεύθερες ερωτήσεις"
          : "Δωρεάν απαντήσεις"
    : "";

  return (
    <div className="flex flex-col">
      <div className="mb-3 flex items-center justify-between gap-3 lg:mb-5">
        <div className="flex items-center gap-3">
          <AgentAvatar size={48} pulse thinking={!!pending} />
          <div>
            <h1 className="text-xl font-semibold text-ink-100">{name}</h1>
            <p className="hidden text-sm text-ink-400 sm:block">Ο βοηθός έρευνας του GoldSeeker{brainNow && ` · απαντάει: ${brainNow}`}</p>
          </div>
        </div>
        <div className="relative flex shrink-0 rounded-lg border border-ink-700 p-0.5 text-sm">
          <Slider at={tab} />
          {(["chat", "settings"] as const).map((t) => (
            <button
              key={t}
              aria-pressed={tab === t}
              data-on={tab === t || undefined}
              onClick={() => setTab(t)}
              className={cx("rounded-md px-2.5 py-1.5 sm:px-3", tab === t ? "text-gold-300" : "text-ink-300 hover:text-ink-100")}
            >
              {t === "chat" ? "Συνομιλία" : "Ρυθμίσεις"}
            </button>
          ))}
        </div>
      </div>

      {!status.loading && <Trouble of={status} />}

      {tab === "settings" && status.data && <Settings status={status.data} onChanged={refreshAll} />}

      {tab === "chat" && (
        <Card className="flex h-[calc(100dvh-13.5rem-env(safe-area-inset-top)-env(safe-area-inset-bottom))] min-h-72 flex-col p-0! lg:h-[calc(100dvh-11rem)]">
          <div ref={boxRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-4 sm:p-5">
            {(history.loading || status.loading) && !history.data && (
              <div className="grid place-items-center py-10">
                <Spinner />
              </div>
            )}
            {!history.loading && <Trouble of={history} />}
            {status.data && history.data && (
              <div className="flex items-start gap-3">
                <AgentAvatar size={32} still={messages.length > 0} />
                <div className="max-w-[85%] whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl rounded-tl-md border border-ink-700 bg-ink-850 px-4 py-2.5 text-sm leading-relaxed text-ink-100">
                  {status.data.welcome}
                </div>
              </div>
            )}
            {messages.map((m, i) => (
              <Bubble key={m.id} m={m} name={name} isNew={m.id === answered} draft={m.id === lastWish} onAsk={i === messages.length - 1 && !pending ? (q) => void send(q) : undefined} />
            ))}
            {pending && (
              <>
                <div className="flex animate-rise justify-end">
                  <div className="max-w-[85%] whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl rounded-br-md bg-gold-500/15 px-4 py-2.5 text-sm text-ink-100">{pending}</div>
                </div>
                <div className="flex animate-rise items-center gap-3 text-sm text-ink-400" role="status">
                  <AgentAvatar size={32} thinking />
                  <span>{name}: ψάχνω παντού</span>
                  <span className="flex gap-1" aria-hidden>
                    {[0, 1, 2].map((i) => (
                      <span key={i} className="h-1.5 w-1.5 animate-dot rounded-full bg-gold-500" style={{ animationDelay: `${i * 0.15}s` }} />
                    ))}
                  </span>
                </div>
                {next.map((q, i) => (
                  <div key={i} className="flex animate-rise justify-end">
                    <div className="max-w-[85%] whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl rounded-br-md bg-gold-500/5 px-4 py-2.5 text-sm text-ink-300">
                      {q}
                      <span className="mt-1 block text-[11px] text-ink-400">Στη σειρά</span>
                    </div>
                  </div>
                ))}
              </>
            )}
          </div>

          <div className="border-t border-ink-800 p-3 sm:p-4">
            {action.error && (
              <div className="mb-2">
                <Alert tone="critical">{action.error}</Alert>
              </div>
            )}
            {showIdeas && !pending && (
              <Ideas onPick={(q) => { setIdeas(false); void send(q); }} />
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void send(text);
              }}
              className="flex items-end gap-2"
            >
              <textarea
                aria-label={`Ερώτηση προς ${name}`}
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onKey}
                rows={2}
                maxLength={2000}
                placeholder="Γράψε την ερώτησή σου…"
                title="Enter για αποστολή, Shift+Enter για νέα γραμμή"
                className="min-h-[44px] flex-1 resize-none rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-400 focus:border-gold-500 focus:outline-none"
              />
              <Button type="submit" disabled={!text.trim() || !!pending}>
                Αποστολή
              </Button>
            </form>
            <button type="button" aria-expanded={showIdeas} aria-controls="ideas" onClick={() => setIdeas(!showIdeas)} className="mt-2 text-xs text-gold-300 hover:underline pointer-coarse:py-1.5">
              {showIdeas ? "Κλείσε τις έτοιμες ερωτήσεις" : "Τι να ρωτήσω;"}
            </button>
            <p className="mt-1 text-[11px] text-ink-400">
              Ο βοηθός εξηγεί την έρευνα της εφαρμογής· δεν δίνει εντολές αγοράς και δεν αγοράζει ποτέ μόνος του.
            </p>
          </div>
        </Card>
      )}
    </div>
  );
}
