"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { BrandMark } from "@/components/brand";
import { InstallCard, useDeviceKind, useInstalled } from "@/components/install-card";
import { ScanCode } from "@/components/phone-code";
import { Alert, Badge, Button, Card, PageHeader, ProgressBar } from "@/components/ui";
import { athens, count } from "@/lib/format";
import { useAction } from "@/lib/hooks";
import { onPhone, open, pair, phoneStart, phoneState, startOver, sync, takeNewer, trial, wipe, work, type PhoneEntry, type PhoneState } from "@/lib/phone";

export const usePhone = () => useSyncExternalStore(onPhone, phoneState, phoneStart);

const never = () => () => undefined;
const useThere = () => useSyncExternalStore(never, () => true, () => false);

function Screen({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-dvh place-items-center bg-[radial-gradient(ellipse_at_top,rgba(212,167,58,0.12),transparent_60%)] px-4 py-[max(1.5rem,env(safe-area-inset-top))]">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <span className="relative mx-auto block h-14 w-14 animate-pop overflow-hidden rounded-full"><BrandMark size={56} /></span>
          <h1 className="mt-4 text-2xl font-semibold">Gold<span className="text-gold-400">Seeker</span></h1>
        </div>
        {children}
      </div>
    </div>
  );
}

const STEP: Record<PhoneState["step"], [string, number]> = { engine: ["Ξεκινά…", 1], packages: ["Ετοιμάζεται το πρόγραμμα…", 2], app: ["Ανοίγουν τα δεδομένα σου…", 3] };

function Opening({ s }: { s: PhoneState }) {
  const d = s.download;
  const [text, at] = STEP[s.step];
  if (s.stage === "download")
    return (
      <div role="status" className="space-y-3 text-center text-sm text-ink-200">
        <p>Κατεβαίνει το πρόγραμμα{d ? `: ${Math.round(d.done / 1e6)} από ${Math.round(d.total / 1e6)} MB` : "…"}</p>
        <ProgressBar value={d?.done ?? 0} max={d?.total || 1} label="Λήψη του προγράμματος" />
        <p className="text-xs text-ink-400">Μόνο την πρώτη φορά. Κράτα την οθόνη ανοιχτή.</p>
      </div>
    );
  return (
    <div role="status" className="space-y-3 text-center text-sm text-ink-200">
      <p>{text}</p>
      <ProgressBar value={at} max={4} label="Άνοιγμα" />
    </div>
  );
}

/** In Safari's tab it would lose what it keeps: the app lives on the Home Screen. */
function Install({ onHere }: { onHere: () => void }) {
  return (
    <Screen>
      <div className="enter space-y-4">
        <InstallCard />
        <button type="button" className="mx-auto block p-2 text-xs text-ink-400 hover:text-ink-100" onClick={onHere}>Άνοιγμα εδώ, χωρίς εγκατάσταση</button>
      </div>
    </Screen>
  );
}

function useCode(onRead?: () => void) {
  const act = useAction();
  const run = act.run;
  const onCode = useCallback((text: string) => void run(async () => {
    await pair(text);
    onRead?.();
  }), [run, onRead]);
  return { act, onCode };
}

const NO_ROOM = "Το κινητό δεν έχει άλλο χώρο, οπότε τα καινούρια δεν κρατιούνται. Σβήσε κάτι που δεν χρειάζεσαι, π.χ. βίντεο.";

function Pairing({ s }: { s: PhoneState }) {
  const { act, onCode } = useCode();
  const waits = s.view?.paired && !s.view.ready;
  return (
    <Screen>
      <div className="enter space-y-4 rounded-xl border border-ink-700 bg-ink-900/80 p-6">
        {s.over && <Alert tone="info">Η σύνδεση έκλεισε από τον υπολογιστή και τα δεδομένα σβήστηκαν από εδώ.</Alert>}
        {s.full && <Alert tone="warning">{NO_ROOM}</Alert>}
        {waits ? (
          <>
            <h2 className="font-semibold">Περιμένω το αντίγραφο του υπολογιστή</h2>
            {s.syncError ? <Alert tone="warning">{s.syncError}</Alert> : <p className="text-sm text-ink-300">Κατεβαίνουν τα δεδομένα σου, κλειδωμένα…</p>}
            {s.refused ? <ScanCode onCode={onCode} busy={act.busy} /> : <Button className="w-full" disabled={s.syncing} onClick={() => void sync(true)}>{s.syncing ? "Κατεβαίνουν…" : "Δοκίμασε ξανά"}</Button>}
            {act.error && <Alert tone="critical">{act.error}</Alert>}
            <button type="button" className="mx-auto block p-2 text-xs text-ink-400" onClick={() => void act.run(wipe)}>Σύνδεση από την αρχή</button>
          </>
        ) : (
          <>
            <h2 className="font-semibold">Σύνδεση με τον υπολογιστή σου</h2>
            <ol className="list-decimal space-y-1 pl-5 text-sm text-ink-300">
              <li>Στον υπολογιστή άνοιξε το GoldSeeker, στη σελίδα <b>Κινητό & τάμπλετ</b>.</li>
              <li>Θα σου δείξει έναν κωδικό QR. Σκάναρέ τον από εδώ.</li>
            </ol>
            <ScanCode onCode={onCode} busy={act.busy} />
            {act.error && <Alert tone="critical">{act.error}</Alert>}
            <div className="border-t border-ink-800 pt-3 text-center">
              <button type="button" className="p-2 text-xs text-ink-400 hover:text-ink-100" disabled={act.busy} onClick={() => void act.run(trial)}>Δοκιμή χωρίς σύνδεση, με άδεια εφαρμογή</button>
            </div>
          </>
        )}
      </div>
    </Screen>
  );
}

const HERE = "goldseeker.phone.here";

/** Everything before the app itself: installing it, opening it, joining it with the computer. */
export function PhoneGate({ children }: { children: ReactNode }) {
  const s = usePhone();
  const there = useThere();
  const installed = useInstalled();
  const computer = useDeviceKind() === "computer";
  const [here, setHere] = useState(false);
  const go = there && (installed || computer || here || stays());
  useEffect(() => {
    if (go) void open();
  }, [go]);
  if (!there) return null;
  if (!go)
    return (
      <Install
        onHere={() => {
          try {
            localStorage.setItem(HERE, "1");
          } catch {}
          setHere(true);
        }}
      />
    );
  if (s.stage === "failed")
    return (
      <Screen>
        <div className="space-y-4">
          <Alert tone="critical">Το GoldSeeker δεν άνοιξε. Κλείσε το εντελώς και άνοιξέ το ξανά. Τα δεδομένα σου δεν πειράχτηκαν.</Alert>
          <Button className="w-full" onClick={() => window.location.reload()}>Δοκίμασε ξανά</Button>
          <details className="text-xs text-ink-400">
            <summary className="py-2">Δεν ανοίγει ούτε έτσι;</summary>
            <p className="mb-3">Σβήσε τα δεδομένα από αυτό το κινητό και κάνε ξανά τη σύνδεση με τον κωδικό του υπολογιστή. Ο υπολογιστής δεν πειράζεται. Χάνεται μόνο ό,τι έγραψες εδώ και δεν πρόλαβε να πάει εκεί.</p>
            <Button variant="ghost" className="w-full" onClick={() => window.confirm("Θα σβηστούν όλα τα δεδομένα από αυτό το κινητό, μαζί με ό,τι δεν πρόλαβε να πάει στον υπολογιστή. Ο υπολογιστής δεν πειράζεται. Συνέχεια;") && void startOver()}>
              Σβήσιμο από αυτό το κινητό
            </Button>
            {s.problem && <pre className="mt-3 overflow-x-auto whitespace-pre-wrap">{s.problem.slice(-700)}</pre>}
          </details>
        </div>
      </Screen>
    );
  if (s.stage === "elsewhere")
    return (
      <Screen>
        <div className="space-y-4">
          <Alert tone="info">Το GoldSeeker άνοιξε και σε άλλη καρτέλα. Για να μη μπερδευτούν τα δεδομένα σου, δουλεύει μόνο σε μία.</Alert>
          <Button className="w-full" onClick={() => window.location.reload()}>Χρήση εδώ</Button>
        </div>
      </Screen>
    );
  if (s.stage !== "running") return <Screen><Opening s={s} /></Screen>;
  if (!s.view?.ready) return <Pairing s={s} />;
  return children;
}

function stays(): boolean {
  try {
    return localStorage.getItem(HERE) === "1";
  } catch {
    return false;
  }
}

/** Under the name of the app, in place of the computer's «newest version» line. */
export function PhoneLine({ onNavigate }: { onNavigate?: () => void }) {
  const { view, syncError, full } = usePhone();
  if (!view) return null;
  return (
    <Link href="/devices" onClick={onNavigate} className="mt-1.5 block px-3 text-[11px] leading-4 text-ink-400 hover:text-gold-300 pointer-coarse:py-1.5">
      {view.trial ? "Δοκιμή, χωρίς σύνδεση με τον υπολογιστή" : `Όπως ο υπολογιστής: ${athens(view.base)}`}
      {view.waiting.length > 0 && <span className="block text-gold-300">{count(view.waiting.length, "αλλαγή περιμένει", "αλλαγές περιμένουν")} τον υπολογιστή</span>}
      {syncError && <span className="block text-warn">Δεν έγινε ο συγχρονισμός</span>}
      {full && <span className="block text-warn">Το κινητό δεν έχει χώρο</span>}
    </Link>
  );
}

/** What the owner must know on whatever page they are: nothing new is kept, or the link needs its code again. */
export function PhoneTrouble() {
  const { full, refused, view } = usePhone();
  const there = usePathname().startsWith("/devices");
  if (there || (!full && !(refused && view?.paired))) return null;
  return (
    <section role="alert" className="enter pointer-events-auto rounded-xl border border-warn/60 bg-ink-900 p-4 text-sm shadow-2xl shadow-black/60">
      <p>{full ? NO_ROOM : "Η σύνδεση με τον υπολογιστή θέλει ξανά τον κωδικό της. Ό,τι γράφεις μένει εδώ και περιμένει."}</p>
      <Link href="/devices" className="mt-2 block text-gold-300">Δες →</Link>
    </section>
  );
}

/** Another version of the program is already on the phone. */
export function PhoneNewer() {
  const { newer } = usePhone();
  const [later, setLater] = useState(false);
  useEffect(() => {
    if (!later) return;
    const timer = window.setTimeout(() => setLater(false), 3600_000);
    return () => window.clearTimeout(timer);
  }, [later]);
  if (!newer || later) return null;
  return (
    <section aria-label="Νέα έκδοση" className="enter pointer-events-auto rounded-xl border border-gold-500 bg-ink-900 p-4 text-sm shadow-2xl shadow-black/60">
      <p className="font-semibold text-ink-100">Νέα έκδοση</p>
      <p className="mt-1 text-xs text-ink-300">Κατέβηκε ήδη. Ανοίγει σε λίγα δευτερόλεπτα.</p>
      <div className="mt-3 flex items-center gap-3">
        <Button className="flex-1" onClick={takeNewer}><span aria-hidden>↻</span> Reload</Button>
        <button type="button" className="p-1 text-xs text-ink-400 hover:text-ink-100" onClick={() => setLater(true)}>Αργότερα</button>
      </div>
    </section>
  );
}

function Lines({ of }: { of: PhoneEntry }) {
  return (
    <>
      {of.lines.map((l) => <span key={l} className="block [overflow-wrap:anywhere]">{l}</span>)}
    </>
  );
}

/** «Κινητό & τάμπλετ», seen from the phone itself. */
export function PhoneStatus() {
  const s = usePhone();
  const act = useAction();
  const [again, setAgain] = useState(false); // the code of the computer once more
  const { act: reading, onCode } = useCode(useCallback(() => setAgain(false), []));
  const v = s.view;
  if (!v) return null;

  async function leave() {
    const left = v?.waiting.length ? ` Θα χαθούν και ${count(v.waiting.length, "αλλαγή που δεν πρόλαβε", "αλλαγές που δεν πρόλαβαν")} να πάει στον υπολογιστή.` : "";
    if (!window.confirm(`Θα σβηστούν όλα τα δεδομένα από αυτό το κινητό. Ο υπολογιστής δεν πειράζεται.${left} Συνέχεια;`)) return;
    await act.run(wipe);
  }

  return (
    <>
      <PageHeader title="Κινητό & τάμπλετ" subtitle="Το GoldSeeker τρέχει μέσα σε αυτό το κινητό, και με κλειστό τον υπολογιστή." />
      {s.full && <div className="mb-6"><Alert tone="warning">{NO_ROOM}</Alert></div>}
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="min-w-0 space-y-6">
          <Card
            title="Σύνδεση με τον υπολογιστή"
            actions={v.trial ? <Badge>Δοκιμή</Badge> : s.syncError ? <Badge tone="warn">Δεν έγινε</Badge> : <Badge tone="gain">Ανοιχτή</Badge>}
          >
            {v.trial ? (
              <p className="text-sm text-ink-300">Άδεια εφαρμογή για δοκιμή. Για τα δικά σου δεδομένα πάτα «Αποσύνδεση» και σκάναρε τον κωδικό του υπολογιστή.</p>
            ) : (
              <>
                <p className="text-sm text-ink-200">Βλέπεις ό,τι είχε ο υπολογιστής: <b>{athens(v.base)}</b></p>
                <p className="mt-1 text-xs text-ink-400">{s.looked ? `Τελευταίος έλεγχος: ${athens(new Date(s.looked).toISOString())}` : "Δεν έχω κοιτάξει ακόμα για νεότερο."}</p>
                {s.syncError && <div className="mt-3"><Alert tone="warning">{s.syncError}</Alert></div>}
                <div className="mt-4 flex flex-wrap items-center gap-4">
                  <Button disabled={s.syncing} onClick={() => void sync(true)}>{s.syncing ? "Συγχρονίζεται…" : "Συγχρονισμός τώρα"}</Button>
                  {!s.refused && !again && <button type="button" className="py-2 text-xs text-ink-400 hover:text-ink-100" onClick={() => setAgain(true)}>Σκάναρε ξανά τον κωδικό</button>}
                </div>
                {(s.refused || again) && (
                  <div className="mt-4 space-y-3 border-t border-ink-800 pt-4">
                    <p className="text-sm text-ink-300">Στον υπολογιστή, στη σελίδα <b>Κινητό & τάμπλετ</b>, πάτα «Σύνδεση κινητού: δείξε τον κωδικό» και σκάναρέ τον. Ό,τι έγραψες εδώ δεν χάνεται.</p>
                    <ScanCode onCode={onCode} busy={reading.busy} />
                    {reading.error && <Alert tone="critical">{reading.error}</Alert>}
                  </div>
                )}
              </>
            )}
          </Card>
          {!v.trial && (
            <Card title="Τι έγραψες εδώ" subtitle="Μπαίνει στον υπολογιστή μόνο αφού πεις ναι εκεί.">
              {v.waiting.length === 0 ? <p className="text-sm text-ink-300">Τίποτα δεν περιμένει.</p> : (
                <ul className="space-y-3 text-sm">
                  {v.waiting.map((e) => (
                    <li key={e.at}>
                      <Lines of={e} />
                      <span className="text-xs text-ink-400">{athens(e.at)}</span>
                      {e.fits === false && <span className="block text-xs text-warn">Δεν ταιριάζει με ό,τι έχει τώρα ο υπολογιστής, οπότε εδώ βλέπεις το δικό του. Στον υπολογιστή θα δεις τον λόγο.</span>}
                    </li>
                  ))}
                </ul>
              )}
              {v.results.length > 0 && (
                <>
                  <h3 className="mb-2 mt-5 text-xs text-ink-400">Τι απάντησες στον υπολογιστή</h3>
                  <ul className="space-y-3 text-sm">
                    {[...v.results].reverse().map((r) => (
                      <li key={r.n} className="flex gap-2">
                        <span aria-label={r.ok ? "Μπήκε" : "Δεν μπήκε"} className={r.ok ? "text-gain" : "text-warn"}>{r.ok ? "✓" : "✕"}</span>
                        <span className="min-w-0"><Lines of={r} />{r.why && <span className={`block text-xs ${r.ok ? "text-ink-400" : "text-warn"}`}>{r.why}</span>}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </Card>
          )}
        </div>
        <div className="min-w-0 space-y-6">
          <Card title="Έρευνα από το κινητό" actions={s.scanning ? <Badge tone="gold">Τρέχει</Badge> : undefined}>
            <p className="text-sm text-ink-300">Κάθε 3 ώρες, όσο είναι ανοιχτή η εφαρμογή. Όταν είναι κλειστή, το iPhone δεν αφήνει κανένα πρόγραμμα να τρέχει: τότε τη συνεχίζει ο υπολογιστής, αν είναι ανοιχτός.</p>
            {s.scanning && <p className="mt-3 text-xs text-gold-300">Θέλει λίγα λεπτά. Μην κλείσεις την εφαρμογή, και κράτα την οθόνη ανοιχτή.</p>}
            {s.scanEnd === "failed" && <div className="mt-3"><Alert tone="warning">Η τελευταία έρευνα δεν τελείωσε εδώ. Τα δεδομένα σου δεν πειράχτηκαν.</Alert></div>}
            {s.scanEnd === "newer" && <div className="mt-3"><Alert tone="info">Όσο έτρεχε η έρευνα, ήρθε νεότερο αντίγραφο από τον υπολογιστή. Βλέπεις εκείνο.</Alert></div>}
            <Button variant="ghost" className="mt-4" disabled={s.scanning} onClick={() => void work("due")}>{s.scanning ? "Ψάχνω την αγορά…" : "Έρευνα τώρα"}</Button>
          </Card>
          <Card title="Τι να ξέρεις">
            <ul className="list-disc space-y-2 pl-5 text-sm text-ink-300">
              <li>Από εδώ δεν αλλάζει ούτε σβήνεται τίποτα στον υπολογιστή χωρίς το ναι σου εκεί.</li>
              <li>Τα δεδομένα φυλάγονται στο κινητό. Κράτα το με κωδικό ή Face ID.</li>
              <li>Χάθηκε το κινητό; Στον υπολογιστή, στην ίδια σελίδα, πάτα πρώτα «Κλείσιμο σύνδεσης»: το GoldSeeker εδώ αδειάζει μόλις ανοίξει με ίντερνετ. Σβήσ&apos; το και από το iCloud (Εύρεση).</li>
              <li>Μόνο στον υπολογιστή αλλάζουν: κωδικός και 2FA, backups, κλειδιά και όρια πληρωμών, Telegram και email, σύνδεση με Revolut X, backtests.</li>
              <li>Έκδοση {v.version}{v.pc_version && v.pc_version !== v.version ? `, ο υπολογιστής έχει την ${v.pc_version}` : ""}.</li>
            </ul>
            <Button variant="danger" className="mt-4" disabled={act.busy} onClick={() => void leave()}>Αποσύνδεση και διαγραφή από το κινητό</Button>
            {act.error && <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div>}
          </Card>
          <InstallCard />
        </div>
      </div>
    </>
  );
}
