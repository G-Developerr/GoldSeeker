"use client";

import { type FormEvent, useState } from "react";
import { DataState } from "@/components/data-state";
import { RequestCard } from "@/components/improvement";
import { Alert, Button, Card, Field, Input, PageHeader, Select } from "@/components/ui";
import { del, post, put } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { Improvement, Improvements } from "@/lib/types";

const KINDS: { value: Improvement["kind"]; label: string }[] = [
  { value: "idea", label: "Θέλω κάτι καινούριο" },
  { value: "broken", label: "Κάτι χάλασε" },
  { value: "missing", label: "Ο βοηθός δεν το ξέρει" },
];

function NewRequest({ onMade }: { onMade: (i: Improvement) => void }) {
  const [kind, setKind] = useState<Improvement["kind"]>("idea");
  const [words, setWords] = useState("");
  const action = useAction();

  async function make(e: FormEvent) {
    e.preventDefault();
    const r = await action.run(() => post<Improvement>("/api/improvements", { kind, words: words.trim() }));
    if (r) {
      setWords("");
      onMade(r);
    }
  }

  return (
    <Card title="Πες το με δικά σου λόγια" subtitle="Εγώ το γράφω καθαρά, με όσα χρειάζονται για να φτιαχτεί. Μετά το βλέπεις και το στέλνεις.">
      <form onSubmit={make} className="space-y-3">
        <Field label="Τι είναι">
          <Select value={kind} onChange={(e) => setKind(e.target.value as Improvement["kind"])}>
            {KINDS.map((k) => (
              <option key={k.value} value={k.value}>{k.label}</option>
            ))}
          </Select>
        </Field>
        <Field label="Τι θέλεις" hint="Ποσά, email, κλειδιά και το όνομά σου βγαίνουν μόνα τους από το κείμενο.">
          <textarea
            value={words}
            onChange={(e) => setWords(e.target.value)}
            rows={3}
            maxLength={2000}
            placeholder={kind === "broken" ? "Πατάω … και αντί για … γίνεται …" : "Θα ήθελα να …"}
            className="w-full rounded-lg border border-ink-600 bg-ink-850 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-400 focus:border-gold-500 focus:outline-none"
          />
        </Field>
        {action.error && <Alert tone="critical">{action.error}</Alert>}
        <Button type="submit" disabled={action.busy || words.trim().length < 3}>Γράψε το αίτημα</Button>
      </form>
    </Card>
  );
}

function Connection({ connected, repo, onChange }: { connected: boolean; repo: string; onChange: () => void }) {
  const [key, setKey] = useState("");
  const [saved, setSaved] = useState<{ private: boolean | null } | null>(null);
  const action = useAction();
  const [owner, name] = repo.split("/");

  async function save(e: FormEvent) {
    e.preventDefault();
    const r = await action.run(() => put<{ private: boolean | null }>("/api/improvements/token", { token: key.trim() }));
    if (r) {
      setKey("");
      setSaved(r);
      onChange();
    }
  }

  async function remove() {
    if (!confirm("Να αφαιρεθεί η σύνδεση με το GitHub;")) return;
    if (await action.run(() => del("/api/improvements/token"))) {
      setSaved(null);
      onChange();
    }
  }

  return (
    <Card
      title="Αποστολή με ένα πάτημα"
      subtitle={connected ? "Συνδεδεμένο. Οι απαντήσεις έρχονται μόνες τους, και με κλειστό παράθυρο." : "Προαιρετικό και δωρεάν. Χωρίς αυτό, το αίτημα ανοίγει έτοιμο στο GitHub και το στέλνεις από εκεί."}
    >
      {action.error && <div className="mb-3"><Alert tone="critical">{action.error}</Alert></div>}
      {saved && (
        <div className="mb-3">
          <Alert tone={saved.private ? "success" : "warning"}>
            {saved.private ? "Συνδέθηκε. Το αποθετήριο είναι ιδιωτικό." : "Συνδέθηκε. Το αποθετήριο είναι δημόσιο τώρα: ό,τι στέλνεις μπορεί να το διαβάσει οποιοσδήποτε."}
          </Alert>
        </div>
      )}
      {connected ? (
        <Button variant="danger" onClick={() => void remove()} disabled={action.busy}>Αφαίρεση σύνδεσης</Button>
      ) : (
        <form onSubmit={save} className="space-y-3">
          <ol className="list-decimal space-y-1 pl-5 text-sm text-ink-200 marker:text-gold-400">
            <li>
              Άνοιξε το{" "}
              <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener noreferrer" className="text-gold-300 underline">νέο κλειδί στο GitHub</a>{" "}
              με τον λογαριασμό {owner}.
            </li>
            <li>Στο «Repository access» διάλεξε «Only select repositories» και μόνο το {name}.</li>
            <li>Στο «Permissions» πρόσθεσε μόνο το «Issues», με «Read and write».</li>
            <li>Πάτα «Generate token», αντίγραψέ το και βάλ&apos; το εδώ.</li>
          </ol>
          <Field label="Κλειδί GitHub" hint="Αποθηκεύεται κρυπτογραφημένο και δεν εμφανίζεται ξανά. Μπορεί μόνο να γράφει και να διαβάζει αιτήματα.">
            <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder="github_pat_..." />
          </Field>
          <Button type="submit" disabled={action.busy || !key.trim().startsWith("github_pat_")}>{action.busy ? "Ελέγχω…" : "Σύνδεση"}</Button>
        </form>
      )}
    </Card>
  );
}

export default function ImprovementsPage() {
  const list = useApi<Improvements>("/api/improvements");
  const [made, setMade] = useState<number | null>(null);
  const check = useAction();
  const waiting = list.data?.items.some((i) => i.status === "sent") ?? false;

  const put_ = (i: Improvement) =>
    list.setData((old) => old && { ...old, items: [i, ...old.items.filter((x) => x.id !== i.id)] });
  const swap = (i: Improvement) => list.setData((old) => old && { ...old, items: old.items.map((x) => (x.id === i.id ? i : x)) });
  const drop = (id: number) => list.setData((old) => old && { ...old, items: old.items.filter((x) => x.id !== id) });

  async function look() {
    const r = await check.run(() => post<Improvements>("/api/improvements/refresh"));
    if (r) list.setData(r);
  }

  return (
    <div>
      <PageHeader
        title="Αιτήματα βελτίωσης"
        subtitle="Ό,τι λείπει ή χάλασε, γραμμένο έτοιμο για το Claude που φτιάχνει την εφαρμογή. Η απάντηση γυρίζει εδώ."
        actions={waiting && <Button variant="ghost" onClick={() => void look()} disabled={check.busy}>{check.busy ? "Κοιτάζω…" : "Ήρθε απάντηση;"}</Button>}
      />
      <div className="space-y-4">
        {check.error && <Alert tone="critical">{check.error}</Alert>}
        <NewRequest
          onMade={(i) => {
            put_(i);
            setMade(i.id);
          }}
        />
        <DataState
          of={list}
          isEmpty={(d) => d.items.length === 0}
          empty={<p className="text-sm text-ink-400">Κανένα αίτημα ακόμα. Αν κάτι χαλάσει, το γράφω εδώ μόνος μου και σε ειδοποιώ.</p>}
        >
          {(d) => (
            <div className="space-y-3">
              {d.items.map((i) => (
                <RequestCard key={`${i.id}:${i.id === made}`} item={i} connected={d.connected} open={i.id === made} onChange={swap} onRemoved={() => drop(i.id)} />
              ))}
            </div>
          )}
        </DataState>
        {list.data && <Connection connected={list.data.connected} repo={list.data.repo} onChange={() => void list.reload()} />}
      </div>
    </div>
  );
}
