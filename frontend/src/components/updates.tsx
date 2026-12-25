"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Alert, Button, Card, cx, Field, Input, ProgressBar, Spinner } from "@/components/ui";
import { del, post, put } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { Me, Updates } from "@/lib/types";

const LOOK_AGAIN = 60_000;
const ASK_AGAIN = 60 * 60_000;
const CHANGED = "gs:updates-changed";

/** What the server knows, and closely while an update goes in. */
function useUpdates() {
  const api = useApi<Updates>("/api/updates");
  const { reload, data } = api;
  const working = data !== null && data.work.stage !== "idle" && data.work.stage !== "failed";
  useEffect(() => {
    const again = () => void reload();
    const timer = window.setInterval(again, working ? 1000 : LOOK_AGAIN);
    window.addEventListener(CHANGED, again);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener(CHANGED, again);
    };
  }, [reload, working]);
  return { ...api, working };
}

const changed = () => window.dispatchEvent(new Event(CHANGED));

declare global {
  interface Window {
    /** The version this page belongs to: the desktop window asks before it loads the page again. */
    __gsVersion?: string;
  }
}

const SEEN = "gs-version-seen";

function seen(version: string): boolean {
  try {
    return localStorage.getItem(SEEN) === version;
  } catch {
    return false;
  }
}

/** The version that answers now, or null while the engine changes over. */
async function answering(): Promise<string | null> {
  try {
    const r = await fetch("/api/health", { cache: "no-store" });
    return r.ok ? ((await r.json()) as { version: string }).version : null;
  } catch {
    return null;
  }
}

/** Follows the engine while it changes over, and loads this same page again once the new version answers. */
function useNewVersion(data: Updates | null, working: boolean) {
  const mine = useRef<string | null>(null);
  const [other, setOther] = useState(false);
  const current = data?.current;
  useEffect(() => {
    if (!current) return;
    if (mine.current === null) window.__gsVersion = mine.current = current;
    // Another window or the phone asked for it: what is being typed here is not thrown away.
    else if (mine.current !== current) setOther(true);
  }, [current]);
  useEffect(() => {
    if (!working) return;
    const timer = window.setInterval(async () => {
      const now = await answering();
      if (now && mine.current && now !== mine.current) {
        window.clearInterval(timer);
        window.location.reload();
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [working]);
  return other;
}

/** The app stays open and only waits: nothing behind this may be pressed while the engine changes over. */
function ChangingOver() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), 45_000);
    return () => window.clearTimeout(timer);
  }, []);
  return (
    <div role="status" className="pointer-events-auto fixed inset-0 z-50 flex animate-fade items-center justify-center bg-ink-950/80 px-4">
      <div className="flex w-full max-w-xs flex-col items-center gap-3 rounded-2xl border border-gold-500/60 bg-ink-900 p-6 text-center shadow-2xl shadow-black/60">
        <Spinner />
        <p className="font-semibold text-ink-100">Ανανεώνεται…</p>
        <p className="text-sm text-ink-300">
          {slow ? "Αργεί λίγο παραπάνω. Άφησέ το, δεν χάνεται τίποτα." : "Λίγα δευτερόλεπτα. Μην κλείσεις κάτι, συνεχίζεις από εδώ."}
        </p>
      </div>
    </div>
  );
}

function Progress({ work }: { work: Updates["work"] }) {
  if (work.stage === "checking")
    return (
      <div role="status" className="flex items-center gap-3 text-sm text-ink-200">
        <Spinner /> <span>Δοκιμάζω τη νέα έκδοση στην άκρη. Συνεχίζεις κανονικά.</span>
      </div>
    );
  if (work.stage === "restarting")
    return <p role="status" className="text-sm text-ink-200">Ανανεώνεται…</p>;
  if (work.stage === "opening")
    return (
      <p role="status" className="text-sm text-ink-200">
        Η νέα έκδοση ανοίγει. Αυτό το παράθυρο θα κλείσει και το GoldSeeker θα ξανανοίξει μόνο του. Αν το antivirus θέλει να ελέγξει το αρχείο, άφησέ το να τελειώσει.
      </p>
    );
  return (
    <div role="status">
      <p className="mb-2 text-sm text-ink-200">Κατεβαίνει η νέα έκδοση…</p>
      <ProgressBar value={work.done} max={work.total || 1} label="Λήψη νέας έκδοσης" />
    </div>
  );
}

/** On every page, under «Έξοδος»: a newer version goes in with one press, or the key that finds it is missing. */
export function UpdatePopup({ me }: { me: Me }) {
  const { data, working } = useUpdates();
  const other = useNewVersion(data, working);
  const act = useAction();
  const [later, setLater] = useState<string | null>(null);
  useEffect(() => {
    if (!later) return;
    const timer = window.setTimeout(() => setLater(null), ASK_AGAIN);
    return () => window.clearTimeout(timer);
  }, [later]);
  if (!data) return null;
  if (data.work.stage === "restarting") return <ChangingOver />;
  if (other)
    return (
      <Corner title="Μπήκε νέα έκδοση" text="Αυτή η σελίδα είναι ακόμα από την παλιά.">
        <Button className="flex-1" onClick={() => window.location.reload()}><span aria-hidden>↻</span> Reload</Button>
      </Corner>
    );
  if (!data.can_install || me.remote || me.role !== "owner") return null;
  const failed = act.error ?? (data.work.stage === "failed" ? data.work.error : null);
  const what = data.needs_key ? "key" : (data.new?.version ?? data.refused);
  if (!what && !working && data.just_in && !seen(data.just_in.version) && later !== data.just_in.version) {
    const { version, notes } = data.just_in;
    const close = () => {
      try {
        localStorage.setItem(SEEN, version);
      } catch {}
      setLater(version);
    };
    return (
      <Corner title={`Ενημερώθηκε στην ${version} ✓`} text={notes.length ? "Τι άλλαξε:" : "Συνεχίζεις κανονικά."} notes={notes}>
        <Button className="flex-1" onClick={close}>Εντάξει</Button>
      </Corner>
    );
  }
  if (!what || (later === what && !working)) return null;
  if (working) return <Corner><Progress work={data.work} /></Corner>;
  return (
    <Corner
      title={data.needs_key ? "Δεν βλέπω τις νέες εκδόσεις" : data.new ? `Νέα έκδοση ${what}` : `Έμεινες στην ${data.current}`}
      text={
        !data.needs_key && !data.new ? (data.error ?? "") :
        data.needs_key ? "Λείπει ή έληξε το κλειδί ανάγνωσης."
        : data.in_app ? "Μπαίνει εδώ μέσα, χωρίς να κλείσει τίποτα."
        : "Αυτή αλλάζει και το ίδιο το πρόγραμμα: κλείνει, μπαίνει και ξανανοίγει μόνο του."
      }
      failed={failed}
    >
            {data.needs_key ? (
              <Link href="/health#upgrade" onClick={() => setLater(what)} className="flex-1 rounded-lg bg-gold-500 px-4 py-2 text-center font-semibold text-ink-950 hover:bg-gold-400">Βάλε κλειδί</Link>
            ) : data.new && (
              <Button className="flex-1" disabled={act.busy} onClick={() => void act.run(async () => { await post("/api/updates/install"); changed(); })}>
                <span aria-hidden>↻</span> Reload
              </Button>
            )}
            <button type="button" className="p-1 text-xs text-ink-400 hover:text-ink-100" onClick={() => setLater(what)}>
              {data.new || data.needs_key ? "Αργότερα" : "Εντάξει"}
            </button>
    </Corner>
  );
}

/** At the top right of every page, under «Έξοδος» (its place is in shell.tsx). */
function Corner({ title, text, notes, failed, children }: { title?: string; text?: string; notes?: string[]; failed?: string | null; children: ReactNode }) {
  return (
    <section
      aria-label="Νέα έκδοση"
      className="enter pointer-events-auto rounded-xl border border-gold-500 bg-ink-900 p-4 text-sm shadow-2xl shadow-black/60"
    >
      {title ? (
        <>
          <p className="font-semibold text-ink-100">{title}</p>
          <p className="mt-1 text-xs text-ink-300">{text}</p>
          {!!notes?.length && (
            <ul className="mt-1 list-disc space-y-1 pl-4 text-xs text-ink-200">
              {notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          )}
          {failed && <p role="alert" className="mt-2 text-xs text-loss">{failed}</p>}
          <div className="mt-3 flex items-center gap-3">{children}</div>
        </>
      ) : (
        children
      )}
    </section>
  );
}

/** Under the name of the app: whether this is the newest version, and whether another one is on its way. */
export function VersionLine({ onNavigate }: { onNavigate?: () => void }) {
  const { data } = useUpdates();
  if (!data?.supported) return null;
  const [text, tone] = data.new ? [`Βγήκε η ${data.new.version}`, "text-gold-300"]
    : data.refused ? [`Η ${data.refused} δεν άνοιξε εδώ`, "text-warn"]
    : data.needs_key || data.error || !data.checked_at ? ["Δεν ξέρω αν υπάρχει νεότερη", "text-ink-400"]
    : ["Έχεις την τελευταία ✓", "text-ink-400"];
  return (
    <Link href="/health#upgrade" onClick={onNavigate} title={data.checked_at ? `Τελευταίος έλεγχος: ${athens(data.checked_at)}` : undefined} className={cx("mt-1.5 block px-3 text-[11px] leading-4 hover:text-gold-300 pointer-coarse:py-1.5", tone)}>
      {text}
      {data.coming && !data.new && <span className="block text-ink-300">Η {data.coming} δοκιμάζεται, έρχεται</span>}
    </Link>
  );
}

/** System Health: which version runs, whether there is a newer one, and the key while they are private. */
export function UpdateCard() {
  const remote = useApi<Me>("/api/auth/me").data?.remote;
  const { data, setData, working } = useUpdates();
  const act = useAction();
  const [key, setKey] = useState("");
  const [asking, setAsking] = useState(false);
  if (!data?.supported) return null;
  const failed = data.work.stage === "failed" ? data.work.error : null;
  const run = (fn: () => Promise<Updates>) =>
    void act.run(async () => {
      setData(await fn());
      changed();
    });
  const saveKey = () =>
    run(async () => {
      const next = await put<Updates>("/api/updates/key", { token: key });
      setKey("");
      setAsking(false);
      return next;
    });
  return (
    <Card
      className="mb-6"
      title="Ενημέρωση"
      subtitle="Η εφαρμογή κοιτάζει μόνη της αν υπάρχει νέα έκδοση. Μπαίνει μόνο όταν το πατήσεις."
      actions={
        !working && (
          <Button variant="ghost" disabled={act.busy} onClick={() => run(() => post<Updates>("/api/updates/check"))}>
            Έλεγχος τώρα
          </Button>
        )
      }
    >
      {data.new ? (
        <>
          <p className="text-sm text-ink-200">
            Έχεις την {data.current}. Υπάρχει η <b className="text-gold-300">{data.new.version}</b> ({Math.max(1, Math.round(data.new.size / 1048576))} MB).
          </p>
          {data.new.notes.length > 0 && (
            <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-ink-300">
              {data.new.notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          )}
        </>
      ) : (
        <p className="text-sm text-ink-200">
          Έχεις την {data.current}.{" "}
          {!data.error && (data.checked_at ? "Είναι η τελευταία που έχει βγει." : "Δεν έχω κοιτάξει ακόμα για νεότερη.")}
        </p>
      )}
      {data.coming && !data.new && <p className="mt-1 text-sm text-ink-300">Η {data.coming} δοκιμάζεται τώρα. Μόλις βγει, θα δεις το «Reload» πάνω δεξιά.</p>}
      {data.checked_at && <p className="mt-1 text-xs text-ink-400">Τελευταίος έλεγχος: {athens(data.checked_at)}</p>}

      {data.new && (
        <div className="mt-4">
          {working ? (
            <Progress work={data.work} />
          ) : remote ? (
            <p className="text-sm text-ink-300">Η ενημέρωση γίνεται από τον υπολογιστή. Το κινητό παίρνει τη νέα έκδοση μόνο του.</p>
          ) : data.can_install ? (
            <Button disabled={act.busy} onClick={() => run(() => post<Updates>("/api/updates/install"))}>
              Ενημέρωση στην {data.new.version}
            </Button>
          ) : (
            <p className="text-sm text-ink-300">Σε αυτή την εγκατάσταση η νέα έκδοση μπαίνει με τον οδηγό, πιο κάτω.</p>
          )}
        </div>
      )}
      {(act.error ?? failed ?? data.error) && !working && (
        <div className="mt-3">
          <Alert tone={act.error || failed ? "critical" : "warning"}>{act.error ?? failed ?? data.error}</Alert>
        </div>
      )}

      {(data.needs_key || asking) && (
        <form
          className="mt-4 space-y-3 border-t border-ink-800 pt-4"
          onSubmit={(e) => {
            e.preventDefault();
            saveKey();
          }}
        >
          <p className="text-sm text-ink-300">Το κλειδί το φτιάχνεις μία φορά, δωρεάν. Μπορεί μόνο να διαβάζει τις έτοιμες εκδόσεις, τίποτα άλλο.</p>
          <ol className="list-decimal space-y-1 pl-5 text-sm text-ink-200 marker:text-gold-400">
            <li>Στο GitHub: Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token.</li>
            <li>Στο Repository access διάλεξε «Only select repositories» και μόνο το <b>GoldSeeker-Updates</b>.</li>
            <li>Στο Permissions πρόσθεσε το <b>Contents</b> με <b>Read-only</b>. Τίποτα άλλο.</li>
            <li>Πάτα Generate token, αντίγραψέ το και βάλε το εδώ. Μην το στείλεις πουθενά αλλού.</li>
          </ol>
          <Field label="Κλειδί ανάγνωσης" hint="Ξεκινά με github_pat_. Αποθηκεύεται κρυπτογραφημένο και δεν ξαναφαίνεται.">
            <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} />
          </Field>
          <Button type="submit" disabled={act.busy || key.trim().length < 20}>Αποθήκευση κλειδιού</Button>
        </form>
      )}
      {!data.needs_key && !asking && (
        <div className="mt-4 flex flex-wrap gap-4 text-xs">
          <button type="button" className="py-1 text-gold-300" onClick={() => setAsking(true)}>
            {data.has_key ? "Αλλαγή κλειδιού ανάγνωσης" : "Έχω κλειδί ανάγνωσης"}
          </button>
          {data.has_key && (
            <button type="button" className="py-1 text-ink-400 hover:text-ink-100" onClick={() => run(() => del<Updates>("/api/updates/key"))}>
              Διαγραφή κλειδιού
            </button>
          )}
        </div>
      )}
    </Card>
  );
}
