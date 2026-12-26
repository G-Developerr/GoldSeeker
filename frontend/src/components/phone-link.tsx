"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Alert, Badge, Button, Card, Field, Input, Spinner } from "@/components/ui";
import { post } from "@/lib/api";
import { scrollStyle } from "@/lib/device";
import { athens, count } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { PhoneAnswer, PhoneLink, PhoneWaiting } from "@/lib/types";

const outside = { target: "_blank", rel: "noreferrer noopener" } as const;
const linkClass = "text-gold-300 underline underline-offset-2 hover:text-gold-400";
const picture = (svg: string) => `data:image/svg+xml;base64,${btoa(svg)}`;

/** GitHub's own page for a new key, with what can be filled in already filled in. */
const NEW_KEY = `https://github.com/settings/personal-access-tokens/new?${new URLSearchParams({ name: "GoldSeeker iPhone", description: "Κλειδωμένο αντίγραφο για το κινητό", contents: "write", expires_in: "none" })}`;

function Pair({ d, onDone }: { d: PhoneLink; onDone: (d: PhoneLink, qr: string) => void }) {
  const act = useAction();
  const [another, setAnother] = useState(false);
  const wants = !d.on || d.refused || another; // a key of GitHub
  const [token, setToken] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const name = d.repo.split("/")[1];

  async function submit() {
    const r = await act.run(() => post<PhoneLink & { qr_svg: string }>("/api/phone/on", { password, code, token: (wants && token.trim()) || null }));
    setCode(""); // every code works once
    if (!r) return;
    const { qr_svg, ...rest } = r;
    onDone(rest, qr_svg);
  }

  return (
    <form
      className="max-w-lg space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      {wants && (
        <>
          {d.on && <p className="text-sm text-ink-200">Η σύνδεση μένει η ίδια. Μετά σκανάρεις ξανά τον κωδικό από το κινητό, για να πάρει κι αυτό το καινούριο κλειδί.</p>}
          <ol className="list-decimal space-y-1.5 pl-5 text-sm text-ink-200 marker:text-gold-400">
            <li><a href={NEW_KEY} {...outside} className={linkClass}>Άνοιξε το GitHub για ένα νέο κλειδί</a>. Είναι δωρεάν.</li>
            <li>Στο «Repository access» διάλεξε <b>Only select repositories</b> και μόνο το <b>{name}</b>.</li>
            <li>Στο «Permissions» να υπάρχει το <b>Contents</b> με <b>Read and write</b>. Τίποτα άλλο.</li>
            <li>Πάτα <b>Generate token</b>, αντίγραψέ το και βάλε το εδώ.</li>
          </ol>
          <Field label="Κλειδί του GitHub" hint="Ξεκινά με github_pat_. Φυλάγεται κρυπτογραφημένο. Μην το στείλεις πουθενά αλλού, ούτε σε συζήτηση.">
            <Input type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} required />
          </Field>
        </>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Ο κωδικός σου στο GoldSeeker">
          <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
        </Field>
        <Field label="Κωδικός 2FA (6 ψηφία)">
          <Input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} required />
        </Field>
      </div>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="submit" disabled={act.busy || !password || code.length !== 6 || (wants && token.trim().length < 20)}>
          {act.busy ? "Στέλνω το κλειδωμένο αντίγραφο…" : d.on ? "Δείξε τον κωδικό" : "Άνοιγμα σύνδεσης"}
        </Button>
        {!wants && <button type="button" className="py-2 text-xs text-ink-400 hover:text-ink-100" onClick={() => setAnother(true)}>Με καινούριο κλειδί του GitHub</button>}
      </div>
      {act.error && <Alert tone="critical">{act.error}</Alert>}
    </form>
  );
}

function Code({ svg, onClose }: { svg: string; onClose: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.scrollIntoView({ block: "center", behavior: scrollStyle() }); // a camera needs all of it
  }, [svg]);
  return (
    <div ref={box} className="enter flex flex-wrap items-start gap-5 rounded-xl border border-gold-500/60 bg-gold-500/5 p-4">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={picture(svg)} alt="Κωδικός σύνδεσης για το κινητό" className="aspect-square w-96 max-w-full rounded-lg bg-white p-2" />
      <div className="min-w-0 flex-1 basis-56 space-y-3 text-sm">
        <p className="font-semibold">Στο κινητό: άνοιξε το GoldSeeker και πάτα «Σκάναρε τον κωδικό»</p>
        <p className="text-ink-300">Όποιος έχει αυτόν τον κωδικό διαβάζει τα δεδομένα σου. Μην τον φωτογραφίσεις για να τον κρατήσεις και μην τον στείλεις.</p>
        <Button variant="ghost" onClick={onClose}>Τον σκάναρα, κρύψ&apos; τον</Button>
      </div>
    </div>
  );
}

type Entry = PhoneWaiting["entries"][number];

function EntryLines({ e, also, onAlso }: { e: Entry; also: boolean; onAlso: (on: boolean) => void }) {
  return (
    <li className={e.unknown ? "text-warn" : undefined}>
      {e.lines.map((l, i) => <span key={i} className="block [overflow-wrap:anywhere]">{l}</span>)}
      <span className="block text-xs text-ink-400">Γράφτηκε: {athens(e.at)}</span>
      {e.here.map((t, i) => <span key={i} className="block text-xs text-ink-300 [overflow-wrap:anywhere]">Υπάρχει ήδη εδώ, και δεν θα μπει δεύτερη φορά: {t}</span>)}
      {e.maybe.length > 0 && (
        <span className="mt-1.5 block rounded-lg border border-warn/40 bg-warn/5 px-3 py-2">
          {e.maybe.map((t, i) => <span key={i} className="block text-xs text-warn [overflow-wrap:anywhere]">Μοιάζει με αυτή που έχεις ήδη εδώ: {t}</span>)}
          <label className="mt-1 flex items-start gap-2 text-sm text-ink-100">
            <input type="checkbox" className="mt-1" checked={also} onChange={(x) => onAlso(x.target.checked)} />
            Είναι άλλη κίνηση: πρόσθεσέ τη κι αυτή
          </label>
          <span className="block text-xs text-ink-400">Αν δεν το διαλέξεις, δεν μπαίνει.</span>
        </span>
      )}
    </li>
  );
}

/** «Από το κινητό»: nothing goes in before a yes. */
function Waiting({ d, onChange, reload }: { d: PhoneLink; onChange: (d: PhoneAnswer) => void; reload: () => Promise<void> }) {
  const act = useAction();
  const [also, setAlso] = useState<string[]>([]);
  const [said, setSaid] = useState<(PhoneAnswer & { yes: boolean }) | null>(null);

  async function answer(w: PhoneWaiting, yes: boolean) {
    setSaid(null);
    const others = w.entries.filter((e) => also.includes(`${w.device}:${e.n}`)).map((e) => e.n);
    const r = await act.run(() => post<PhoneAnswer>("/api/phone/answer", { device: w.device, upto: w.upto, seal: w.seal, yes, also: others }));
    if (!r) return void reload(); // something changed in the meantime: the owner answers again, about what is there now
    setSaid({ ...r, yes });
    onChange(r);
  }

  return (
    <div className="space-y-4">
      {d.waiting.map((w) => {
        const n = w.entries.length;
        return (
          <section key={w.device} aria-label={`Από το ${w.name}`} className="rounded-xl border border-gold-500/60 bg-gold-500/5 p-4">
            <h3 className="font-semibold">{n ? `${count(n, "αλλαγή", "αλλαγές")} από το ${w.name}. Να ${n === 1 ? "την" : "τις"} προσθέσω;` : `Μικρά πράγματα από το ${w.name}. Να τα περάσω κι εδώ;`}</h3>
            <ul className="mt-3 space-y-3 text-sm text-ink-200">
              {w.entries.map((e) => (
                <EntryLines
                  key={e.n}
                  e={e}
                  also={also.includes(`${w.device}:${e.n}`)}
                  onAlso={(on) => setAlso((was) => (on ? [...was, `${w.device}:${e.n}`] : was.filter((x) => x !== `${w.device}:${e.n}`)))}
                />
              ))}
            </ul>
            {w.small.length > 0 && (
              <ul className="mt-3 text-xs text-ink-300">
                {n > 0 && <li className="text-ink-400">Μαζί περνούν και:</li>}
                {w.small.map((t) => <li key={t}>{t}</li>)}
              </ul>
            )}
            <div className="mt-4 flex flex-wrap gap-3">
              <Button disabled={act.busy} onClick={() => void answer(w, true)}>{act.busy ? "Γίνεται…" : n ? "Ναι, πρόσθεσε" : "Ναι"}</Button>
              <Button variant="ghost" disabled={act.busy} onClick={() => window.confirm("Θα σβηστούν και από το κινητό. Σίγουρα όχι;") && void answer(w, false)}>Όχι</Button>
            </div>
            <p className="mt-3 text-xs text-ink-400">Πρώτα γίνεται αντίγραφο ασφαλείας. Αν κάτι άλλαξε στο μεταξύ και εδώ, μένει αυτό που έχει ο υπολογιστής.</p>
          </section>
        );
      })}
      {act.error && <Alert tone="critical">{act.error}</Alert>}
      {said && (
        <Alert tone={said.left_out.length || said.stopped ? "warning" : "success"}>
          {!said.yes ? "Εντάξει, δεν προστέθηκε τίποτα." : said.added ? `Προστέθηκαν: ${said.added}.` : said.left_out.length ? "Δεν προστέθηκε τίποτα." : "Έγινε."}
          {said.notes.map((t, i) => <span key={`n${i}`} className="mt-1 block">{t}</span>)}
          {said.left_out.map((l, i) => <span key={i} className="mt-1 block">{l.lines.join(", ")}: {l.why}</span>)}
          {said.stopped && <span className="mt-1 block">Σταμάτησα στη μέση, γιατί κάτι άλλο έγραφε στα δεδομένα. Ό,τι έμεινε περιμένει: πάτα ξανά.</span>}
        </Alert>
      )}
    </div>
  );
}

/** On the first pages: only when something waits. */
export function PhoneAsk() {
  const { data } = useApi<PhoneLink>("/api/phone");
  if (!data?.on || data.ask === 0) return null;
  return (
    <Link href="/devices#phone" className="lit enter flex items-center gap-3 rounded-xl border border-gold-500 bg-gold-500/5 px-4 py-3 text-sm">
      <span className="min-w-0 flex-1">Από το κινητό: <b>{count(data.ask, "αλλαγή", "αλλαγές")}</b>. Να {data.ask === 1 ? "την" : "τις"} προσθέσω;</span>
      <span className="shrink-0 text-gold-300">Δες →</span>
    </Link>
  );
}

function On({ d, setData, reload }: { d: PhoneLink; setData: (d: PhoneLink) => void; reload: () => Promise<void> }) {
  const act = useAction();
  async function now() {
    const r = await act.run(() => post<PhoneLink>("/api/phone/sync"));
    if (r) setData(r);
    else await reload(); // what went wrong may need the owner, e.g. another key
  }

  async function off() {
    if (!window.confirm("Το κινητό θα σβήσει τα δεδομένα του μόλις ανοίξει με ίντερνετ, και ό,τι δεν πρόλαβες να προσθέσεις από εκεί χάνεται. Ο υπολογιστής δεν πειράζεται. Να κλείσει;")) return;
    const r = await act.run(() => post<PhoneLink & { told: boolean }>("/api/phone/off"));
    if (!r) return;
    if (!r.told) window.alert("Η σύνδεση έκλεισε εδώ, αλλά το GitHub δεν απάντησε, οπότε το κινητό δεν το ξέρει ακόμα. Όσο είναι ανοιχτό το GoldSeeker στον υπολογιστή, ξαναδοκιμάζει μόνο του κάθε 10 λεπτά.");
    setData(r);
  }
  return (
    <>
      {d.error ? <Alert tone="warning">{d.error}</Alert> : (
        <p className="text-sm text-ink-300">Τελευταίο κλειδωμένο αντίγραφο: <b className="text-ink-100">{athens(d.sent_at)}</b>. Φεύγει μόνο του μετά από κάθε αλλαγή και κάθε σάρωση.</p>
      )}
      {d.devices.length > 0 ? (
        <ul className="space-y-1 text-sm">
          {d.devices.map((x) => <li key={x.id}>{x.name} <span className="text-xs text-ink-400">· έστειλε τελευταία φορά: {athens(x.seen_at)}{x.version && `, έκδοση ${x.version}`}</span></li>)}
        </ul>
      ) : <p className="text-sm text-ink-400">Κανένα κινητό δεν έχει συνδεθεί ακόμα.</p>}
      {d.results.length > 0 && (
        <details className="text-sm">
          <summary className="cursor-pointer py-1 text-gold-300">Τι ήρθε από το κινητό</summary>
          <ul className="mt-2 space-y-2">
            {d.results.map((r) => (
              <li key={`${r.done_at}${r.n}`} className="flex gap-2">
                <span aria-label={r.ok ? "Μπήκε" : "Δεν μπήκε"} className={r.ok ? "text-gain" : "text-warn"}>{r.ok ? "✓" : "✕"}</span>
                <span className="min-w-0 [overflow-wrap:anywhere]">{r.lines.join(", ")}{r.why && <span className={`block text-xs ${r.ok ? "text-ink-400" : "text-warn"}`}>{r.why}</span>}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
      <div className="flex flex-wrap gap-3 border-t border-ink-800 pt-4">
        <Button variant="ghost" disabled={act.busy} onClick={() => void now()}>{act.busy ? "Συγχρονίζεται…" : "Συγχρονισμός τώρα"}</Button>
        <Button variant="danger" disabled={act.busy} onClick={() => void off()}>Κλείσιμο σύνδεσης</Button>
      </div>
      {act.error && act.error !== d.error && <Alert tone="critical">{act.error}</Alert>}
    </>
  );
}

/** «Κινητό & τάμπλετ» on the computer: the GoldSeeker that lives inside the phone. */
export function PhoneLinkCard({ totp, remote }: { totp: boolean; remote: boolean }) {
  const { data: d, setData, error, reload } = useApi<PhoneLink>("/api/phone");
  const [qr, setQr] = useState<string | null>(null);
  const [again, setAgain] = useState(false);
  if (!d) return <Card title="GoldSeeker στο κινητό">{error ? <Alert tone="critical">{error}</Alert> : <Spinner />}</Card>;
  const show = (next: PhoneLink, svg: string) => {
    setData(next);
    setQr(svg);
    setAgain(false);
  };
  return (
    <div id="phone" className="scroll-mt-20">
      <Card
        title="GoldSeeker στο κινητό, και με κλειστό υπολογιστή"
        subtitle="Η ίδια εφαρμογή μέσα στο κινητό, με τα ίδια δεδομένα. Χωρίς App Store, χωρίς Tailscale, δωρεάν."
        actions={d.on ? d.error ? <Badge tone="warn">Θέλει έλεγχο</Badge> : <Badge tone="gain">Ανοιχτή</Badge> : <Badge>Κλειστή</Badge>}
      >
        <div className="space-y-5">
          {d.on && <Waiting d={d} onChange={setData} reload={reload} />}
          {qr && <Code svg={qr} onClose={() => setQr(null)} />}
          {!d.on && d.error && <Alert tone="warning">{d.error}</Alert>}
          {!d.on && (
            <p className="text-sm text-ink-300">
              Ο υπολογιστής αφήνει ένα κλειδωμένο αντίγραφο στο ιδιωτικό σου GitHub ({d.repo.split("/")[1]}) και το ανοίγει μόνο το κινητό σου. Ό,τι γράφεις στο κινητό μπαίνει εδώ μόνο αφού πεις ναι.
            </p>
          )}
          {remote ? <p className="text-sm text-ink-300">Η σύνδεση ανοίγει μόνο από τον υπολογιστή.</p> : !totp ? (
            <p className="text-sm">Θέλει πρώτα <Link href="/security" className={linkClass}>ενεργοποίηση του 2FA στην Ασφάλεια</Link>.</p>
          ) : !d.on ? <Pair d={d} onDone={show} /> : null}
          {d.on && <On d={d} reload={reload} setData={(x) => { setData(x); setQr(null); }} />}
          {d.on && !remote && !qr && (again || d.refused ? <Pair d={d} onDone={show} /> : (
            <button type="button" className="text-sm text-gold-300" onClick={() => setAgain(true)}>Σύνδεση κινητού: δείξε τον κωδικό</button>
          ))}
          <div className="flex flex-wrap items-center gap-4 border-t border-ink-800 pt-4 text-sm">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={picture(d.page_qr)} alt="Κωδικός QR με τη σελίδα της εφαρμογής" className="h-28 w-28 rounded-lg bg-white p-1.5" />
            <span className="min-w-0 flex-1 basis-56 text-ink-300">
              Δεν έχεις βάλει ακόμα την εφαρμογή στο κινητό; Σκάναρε με την κάμερα του κινητού, άνοιξέ το στο Safari και πάτα Κοινή χρήση → <b>Προσθήκη στην οθόνη Αφετηρίας</b>.
              <span className="mt-1 block break-all font-mono text-xs text-ink-400">{d.page}</span>
            </span>
          </div>
        </div>
      </Card>
    </div>
  );
}
