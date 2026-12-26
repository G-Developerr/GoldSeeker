"use client";

import Link from "next/link";
import { type ReactNode, useEffect, useState } from "react";
import { DataState } from "@/components/data-state";
import { InstallCard } from "@/components/install-card";
import { PhoneStatus } from "@/components/phone";
import { PhoneLinkCard } from "@/components/phone-link";
import { SessionsCard } from "@/components/sessions";
import { Alert, Badge, Button, Card, cx, Field, Input, PageHeader } from "@/components/ui";
import { ApiError, post } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { RemoteState } from "@/lib/types";
import { PHONE } from "@/lib/where";

const outside = { target: "_blank", rel: "noreferrer noopener" } as const;
const linkClass = "text-gold-300 underline underline-offset-2 hover:text-gold-400";

function Step({ n, done, now, title, children }: { n: number; done: boolean; now: boolean; title: string; children?: ReactNode }) {
  return (
    <li className="flex gap-3">
      <span
        className={cx(
          "grid h-7 w-7 shrink-0 place-items-center rounded-full border text-sm font-semibold",
          done ? "border-gain/60 text-gain" : now ? "border-gold-500 bg-gold-500/10 text-gold-300" : "border-ink-600 text-ink-400",
        )}
        aria-label={done ? "Έτοιμο" : now ? "Τώρα" : "Μετά"}
      >
        {done ? "✓" : n}
      </span>
      <div className="min-w-0 flex-1 pb-5">
        <h3 className={cx("pt-0.5 text-sm font-medium", done || now ? "text-ink-100" : "text-ink-400")}>{title}</h3>
        {(now || done) && children && <div className="mt-2 space-y-3 text-sm text-ink-300">{children}</div>}
      </div>
    </li>
  );
}

function TurnOn({ onDone, reload }: { onDone: (s: RemoteState) => void; reload: () => Promise<void> }) {
  const act = useAction();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [link, setLink] = useState<string | null>(null);

  async function submit() {
    setLink(null);
    const state = await act.run(async () => {
      try {
        return await post<RemoteState>("/api/remote/on", { password, code });
      } catch (e) {
        if (e instanceof ApiError && e.link) setLink(e.link);
        throw e;
      }
    });
    setCode(""); // every code works once
    if (state) onDone(state);
    else await reload();
  }

  return (
    <form
      className="max-w-sm space-y-3"
      onSubmit={(e) => {
        e.preventDefault();
        void submit();
      }}
    >
      <Field label="Ο κωδικός σου στο GoldSeeker">
        <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
      </Field>
      <Field label="Κωδικός 2FA (6 ψηφία)">
        <Input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} required />
      </Field>
      <Button type="submit" disabled={act.busy || !password || code.length !== 6}>
        {act.busy ? "Ρυθμίζω το Tailscale…" : "Άνοιγμα πρόσβασης"}
      </Button>
      {act.error && (
        <Alert tone="critical">
          {act.error}
          {link && (
            <a href={link} {...outside} className={cx(linkClass, "mt-1 block")}>
              Άνοιγμα στο Tailscale
            </a>
          )}
        </Alert>
      )}
    </form>
  );
}

const NOT_SAVED = "Η πρόσβαση έκλεισε, αλλά ο δίσκος δεν δέχτηκε την αλλαγή. Αν ξανανοίξεις το GoldSeeker, έλεγξε ότι έμεινε κλειστή.";

const NOT_TOLD =
  "Η πρόσβαση έκλεισε και κανείς δεν μπαίνει. Το Tailscale όμως δεν απάντησε, οπότε η διεύθυνση μπορεί να φαίνεται ακόμα εκεί. Δεν χρειάζεται να κάνεις κάτι.";

type Closed = { saved: boolean; tailscale_told: boolean };

function afterClosing(r: Closed) {
  if (!r.saved) window.alert(NOT_SAVED);
  else if (!r.tailscale_told) window.alert(NOT_TOLD);
}

function Setup({ s, setData, reload }: { s: RemoteState; setData: (s: RemoteState) => void; reload: () => Promise<void> }) {
  const act = useAction();
  const at = !s.totp_enabled ? 1 : !s.installed ? 2 : !s.ready ? 3 : !s.enabled ? 4 : 5;
  const phones = s.devices.filter((d) => d.mobile);

  async function off() {
    if (!window.confirm("Το κινητό και το τάμπλετ θα αποσυνδεθούν αμέσως. Να κλείσει η πρόσβαση;")) return;
    const r = await act.run(() => post<Closed>("/api/remote/off"));
    if (r) afterClosing(r);
    await reload();
  }

  // The owner moves between this page and Tailscale: notice by itself what has been done there.
  useEffect(() => {
    if (s.enabled && s.working) return;
    const look = () => {
      if (!document.hidden) void reload();
    };
    document.addEventListener("visibilitychange", look);
    window.addEventListener("focus", look);
    return () => {
      document.removeEventListener("visibilitychange", look);
      window.removeEventListener("focus", look);
    };
  }, [s.enabled, s.working, reload]);

  return (
    <Card
      title="Προβολή του υπολογιστή με Tailscale"
      subtitle="Βλέπεις από μακριά τον υπολογιστή όσο είναι ανοιχτός. Κλειστή μέχρι να την ανοίξεις. Τα δεδομένα μένουν στον υπολογιστή και το κινητό τα βλέπει κρυπτογραφημένα."
      actions={s.enabled ? s.working ? <Badge tone="gain">Ανοιχτή</Badge> : <Badge tone="warn">Θέλει έλεγχο</Badge> : <Badge>Κλειστή</Badge>}
    >
      {s.enabled && !s.working && s.problem && (
        <div className="mb-4">
          <Alert tone="warning">
            {s.problem}
            {s.link && (
              <a href={s.link} {...outside} className={cx(linkClass, "mt-1 block")}>
                Άνοιγμα στο Tailscale
              </a>
            )}
          </Alert>
        </div>
      )}
      <ol>
        <Step n={1} done={s.totp_enabled} now={at === 1} title="Κλείδωμα με 2FA">
          {!s.totp_enabled && (
            <p>
              Χωρίς κωδικό από το κινητό δεν μπαίνει καμία άλλη συσκευή.{" "}
              <Link href="/security" className={linkClass}>
                Ενεργοποίησέ το στην Ασφάλεια
              </Link>
              .
            </p>
          )}
        </Step>
        <Step n={2} done={at > 2} now={at === 2} title="Tailscale στον υπολογιστή">
          {at === 2 && (
            <>
              <p>
                Το Tailscale είναι ξεχωριστό πρόγραμμα που ενώνει μόνο τις δικές σου συσκευές, από όπου κι αν είσαι. Για προσωπική
                χρήση είναι δωρεάν (πλάνο Personal). Κάνε εγγραφή με Gmail, Apple ή προσωπικό GitHub: με email δικού σου domain
                ξεκινά δοκιμή πληρωμένου πλάνου. Αν ζητήσει πληρωμή ή κάρτα, σταμάτα, δεν χρειάζεται.
              </p>
              <a href="https://tailscale.com/download" {...outside} className={linkClass}>
                Λήψη από το tailscale.com
              </a>
            </>
          )}
        </Step>
        <Step n={3} done={at > 3} now={at === 3} title="Σύνδεση στο Tailscale">
          {at === 3 && (
            <>
              {s.problem && <p>{s.problem}</p>}
              {s.link && (
                <a href={s.link} {...outside} className={linkClass}>
                  Άνοιγμα στο Tailscale
                </a>
              )}
              <p className="text-xs text-ink-400">
                Για το πιστοποιητικό HTTPS το όνομα του υπολογιστή στο Tailscale γράφεται σε δημόσιο κατάλογο. Αν περιέχει το όνομά σου,
                άλλαξέ το πρώτα εκεί (π.χ. «my-pc»).
              </p>
              <Button variant="ghost" onClick={() => void reload()}>
                Έλεγξε ξανά
              </Button>
            </>
          )}
        </Step>
        <Step n={4} done={s.enabled} now={at === 4} title="Άνοιγμα της πρόσβασης">
          {at === 4 && (s.remote ? <p>Αυτό το βήμα γίνεται στον υπολογιστή.</p> : <TurnOn onDone={setData} reload={reload} />)}
        </Step>
        <Step n={5} done={false} now={at === 5} title="Στο κινητό ή στο τάμπλετ">
          <ol className="list-decimal space-y-1.5 pl-5">
            <li>
              Εγκατάστησε την εφαρμογή <b>Tailscale</b> (App Store ή Google Play) και συνδέσου με τον <b>ίδιο λογαριασμό</b>.
              {phones.length > 0 && (
                <span className="mt-1 flex flex-wrap gap-1.5">
                  {phones.map((d, i) => (
                    <Badge key={i} tone={d.online ? "gain" : "default"}>
                      {d.name} · {d.online ? "συνδεδεμένο" : "εκτός σύνδεσης"}
                    </Badge>
                  ))}
                </span>
              )}
            </li>
            <li>Σκάναρε τον κωδικό με την κάμερα. Σε iPhone και iPad άνοιξέ τον στο Safari.</li>
            <li>Συνδέσου με το όνομα, τον κωδικό και το 2FA σου. Την πρώτη φορά μπορεί να αργήσει ως ένα λεπτό.</li>
            <li>Θα σου δείξει πώς μπαίνει το εικονίδιο στην αρχική οθόνη.</li>
          </ol>
          {s.qr_svg && s.url && (
            <div className="flex flex-wrap items-center gap-4">
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={`data:image/svg+xml;base64,${btoa(s.qr_svg)}`} alt="Κωδικός QR με τη διεύθυνση" className="h-44 w-44 rounded-lg bg-white p-2" />
              <span className="min-w-0 break-all font-mono text-xs text-ink-200">{s.url}</span>
            </div>
          )}
        </Step>
      </ol>
      {s.enabled && (
        <div className="space-y-3 border-t border-ink-800 pt-4">
          <Button variant="danger" onClick={() => void off()} disabled={act.busy}>
            Κλείσιμο πρόσβασης
          </Button>
          {act.error && <Alert tone="critical">{act.error}</Alert>}
        </div>
      )}
    </Card>
  );
}

/** The same page seen from the phone: nothing left to set up, only the way to close it. */
function Connected({ reload }: { reload: () => Promise<void> }) {
  const act = useAction();
  async function off() {
    if (!window.confirm("Θα αποσυνδεθεί και αυτή η συσκευή. Η πρόσβαση ανοίγει ξανά μόνο από τον υπολογιστή. Να κλείσει;")) return;
    const r = await act.run(() => post<Closed>("/api/remote/off"));
    if (r) afterClosing(r);
    await reload();
  }
  return (
    <Card title="Σύνδεση με τον υπολογιστή" actions={<Badge tone="gain">Ανοιχτή</Badge>}>
      <p className="text-sm text-ink-300">Βλέπεις το GoldSeeker που τρέχει στον υπολογιστή σου. Ό,τι κάνεις εδώ, φαίνεται και εκεί.</p>
      <Button variant="danger" className="mt-4" onClick={() => void off()} disabled={act.busy}>
        Κλείσιμο πρόσβασης για όλες τις συσκευές
      </Button>
      {act.error && (
        <div className="mt-3">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}
    </Card>
  );
}

const TailscaleNotes = () => (
  <Card title="Για την προβολή με Tailscale">
    <ul className="list-disc space-y-2 pl-5 text-sm text-ink-300">
      <li>Ο υπολογιστής πρέπει να είναι ανοιχτός και όχι σε αναστολή. Αυτός κάνει τη δουλειά· το κινητό τη δείχνει.</li>
      <li>Μπαίνουν μόνο συσκευές του δικού σου λογαριασμού Tailscale, με τον κωδικό σου και 2FA.</li>
      <li>Στο κινητό μένουν μόνο τα αρχεία του προγράμματος και το όνομα χρήστη. Ούτε ποσά ούτε κωδικοί.</li>
      <li>Χάθηκε το κινητό; Αποσύνδεσέ το εδώ δίπλα και αφαίρεσέ το και από το Tailscale.</li>
      <li>Για μηνύματα στην οθόνη του κινητού, και κλειδωμένη: <Link href="/notifications" className={linkClass}>Ειδοποιήσεις</Link>.</li>
    </ul>
  </Card>
);

const PhoneNotes = () => (
  <Card title="Τι να ξέρεις">
    <ul className="list-disc space-y-2 pl-5 text-sm text-ink-300">
      <li>Το κινητό δεν αλλάζει ούτε σβήνει τίποτα εδώ μόνο του. Ό,τι γράφεις εκεί περιμένει το ναι σου.</li>
      <li>Αν το ίδιο πράγμα άλλαξε και εδώ και εκεί, μένει αυτό που έχει ο υπολογιστής.</li>
      <li>Στο GitHub υπάρχει μόνο ένα κλειδωμένο αντίγραφο, σε ιδιωτικό αποθετήριο. Το κλειδί του το έχουν μόνο ο υπολογιστής και το κινητό σου.</li>
      <li>Δεν πάνε στο κινητό: κωδικοί εισόδου, κλειδιά άλλων υπηρεσιών και backups.</li>
      <li>Χάθηκε το κινητό; Πάτα πρώτα «Κλείσιμο σύνδεσης»: μόλις ανοίξει εκεί το GoldSeeker με ίντερνετ, αδειάζει μόνο του. Σβήσ&apos; το και από το iCloud (Εύρεση). Το κλειδί στο GitHub άφησέ το λίγες μέρες, γιατί με αυτό το παλιό κινητό μαθαίνει ότι έκλεισε η σύνδεση, και μετά σβήσ&apos; το. Για το νέο κινητό φτιάξε καινούριο.</li>
    </ul>
  </Card>
);

export function Devices() {
  return PHONE ? <PhoneStatus /> : <ComputerDevices />;
}

function ComputerDevices() {
  const state = useApi<RemoteState>("/api/remote");
  return (
    <>
      <PageHeader title="Κινητό & τάμπλετ" subtitle="Η ίδια εφαρμογή, με όλες τις λειτουργίες της, σε κάθε συσκευή σου." />
      <DataState of={state}>
        {(s) => (
          <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
            <div className="min-w-0 space-y-6">
              {s.remote && <InstallCard />}
              {!s.remote && <PhoneLinkCard totp={s.totp_enabled} remote={s.remote} />}
              {s.supported && s.remote && s.working ? (
                <Connected reload={state.reload} />
              ) : s.supported ? (
                <details className="group" open={s.enabled || s.remote || undefined}>
                  <summary className="cursor-pointer rounded-xl border border-ink-700 px-4 py-3 text-sm text-ink-300 hover:text-gold-300">
                    Άλλος τρόπος, δεν χρειάζεται για το κινητό: προβολή του υπολογιστή με Tailscale
                  </summary>
                  <div className="mt-4 space-y-6">
                    <Setup s={s} setData={state.setData} reload={state.reload} />
                    <TailscaleNotes />
                  </div>
                </details>
              ) : (
                <>
                  <Card title="Εγκατάσταση σε server">
                    <p className="text-sm text-ink-300">
                      Εδώ το GoldSeeker τρέχει σε server. Άνοιξε την ίδια διεύθυνση HTTPS στο κινητό ή στο τάμπλετ και βάλε το στην αρχική οθόνη.
                    </p>
                  </Card>
                  <InstallCard />
                </>
              )}
            </div>
            <div className="min-w-0 space-y-6">
              {!s.remote && s.supported ? <PhoneNotes /> : <TailscaleNotes />}
              <SessionsCard />
            </div>
          </div>
        )}
      </DataState>
    </>
  );
}
