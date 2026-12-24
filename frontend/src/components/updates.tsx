"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Alert, Button, Card, Field, Input, ProgressBar } from "@/components/ui";
import { del, post, put } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import type { Me, Updates } from "@/lib/types";

const LOOK_AGAIN = 10 * 60_000;
const CHANGED = "gs:updates-changed";

/** What the server knows, and closely while an update goes in. */
function useUpdates() {
  const api = useApi<Updates>("/api/updates");
  const { reload, data } = api;
  const working = data?.work.stage === "downloading" || data?.work.stage === "opening";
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

function Progress({ work }: { work: Updates["work"] }) {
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

/** On every page, when there is a newer version: one press and it goes in. */
export function UpdateBanner({ remote }: { remote: boolean }) {
  const { data, working } = useUpdates();
  const act = useAction();
  const [later, setLater] = useState<string | null>(null);
  if (!data?.new || !data.can_install || remote) return null;
  const failed = act.error ?? (data.work.stage === "failed" ? data.work.error : null);
  if (later === data.new.version && !working && !failed) return null;
  return (
    <div className="no-print enter mb-5 rounded-xl border border-gold-600/50 bg-gold-500/5 px-4 py-3">
      {working ? (
        <Progress work={data.work} />
      ) : (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span className="min-w-0 flex-1 basis-56">
            Υπάρχει νέα έκδοση, η <b>{data.new.version}</b>.{" "}
            <Link href="/health#upgrade" className="text-gold-300 underline">Τι φέρνει</Link>
          </span>
          <Button disabled={act.busy} onClick={() => void act.run(async () => { await post("/api/updates/install"); changed(); })}>
            Ενημέρωση
          </Button>
          <button type="button" className="p-1 text-ink-400 hover:text-ink-100" onClick={() => setLater(data.new?.version ?? null)}>
            Αργότερα
          </button>
        </div>
      )}
      {failed && !working && <p role="alert" className="mt-2 text-sm text-loss">{failed}</p>}
    </div>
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
          {!data.error && (data.checked_at ? "Είναι η πιο νέα." : "Δεν έχω κοιτάξει ακόμα για νεότερη.")}
        </p>
      )}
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
