"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { api, post, put } from "@/lib/api";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { saveByMenu, savesByMenu } from "@/lib/save";
import type { BackupRunRow, BackupsOverview } from "@/lib/types";
import { LoadFailed } from "./data-state";
import { SaveLink } from "@/components/save-link";
import { Alert, Badge, Button, Card, Field, Input, Select } from "./ui";

const SCHEDULE_LABEL: Record<string, string> = { daily: "Κάθε μέρα", weekly: "Κάθε εβδομάδα", off: "Κλειστά (μόνο χειροκίνητα)" };
const KIND_LABEL: Record<string, string> = { backup: "Backup", drill: "Δοκιμή επαναφοράς", restore: "Επαναφορά" };
const TRIGGER_LABEL: Record<string, string> = { scheduled: "αυτόματο", manual: "χειροκίνητο", pre_restore: "πριν από επαναφορά", upload: "από αρχείο" };

export function size(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1).replace(".", ",")} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1).replace(".", ",")} MB`;
  return `${(n / 1024 ** 3).toFixed(2).replace(".", ",")} GB`;
}

function RunBadge({ r }: { r: BackupRunRow }) {
  if (r.status === "ok") return <Badge tone="gain">Πέτυχε</Badge>;
  if (r.status === "failed") return <Badge tone="loss">Απέτυχε</Badge>;
  return <Badge tone="gold">Τρέχει</Badge>;
}

type Target = { kind: "file"; name: string } | { kind: "upload"; token: string; label: string };

export function BackupsCard() {
  const page = useApi<BackupsOverview>("/api/system/backups");
  const { data, loading, reload, setData } = page;
  const router = useRouter();
  const act = useAction();
  const [msg, setMsg] = useState<string | null>(null);
  const [cfg, setCfg] = useState<{ schedule: string; keep: string; dir: string } | null>(null);
  const [target, setTarget] = useState<Target | null>(null);
  const [confirm, setConfirm] = useState({ password: "", text: "" });
  const [keyPw, setKeyPw] = useState("");
  const [key, setKey] = useState<{ key: string; key_id: string; keys: number } | null>(null);

  if (!data) return <Card title="Κρυπτογραφημένα backups">{loading ? <p className="text-sm text-ink-400">Φόρτωση…</p> : <LoadFailed of={page} />}</Card>;

  const form = cfg ?? { schedule: data.config.schedule, keep: String(data.config.keep), dir: data.config.dir };
  const last = data.last_backup;
  const drill = data.last_drill;

  async function saveConfig() {
    const r = await act.run(() => put<BackupsOverview>("/api/system/backups/config", { schedule: form.schedule, keep: Number(form.keep), dir: form.dir }));
    if (r) {
      setData(r);
      setCfg(null);
      setMsg("Οι ρυθμίσεις αποθηκεύτηκαν.");
    }
  }

  async function backupNow() {
    const r = await act.run(() => post<BackupsOverview>("/api/system/backups"));
    if (r) {
      setData(r);
      setMsg(`Έγινε backup: ${r.files[0]?.name ?? ""}`);
    } else await reload(); // the history says what went wrong
  }

  async function drillNow(name?: string) {
    const r = await act.run(() => post<BackupsOverview>("/api/system/backups/drill", { name: name ?? null }));
    if (r) {
      setData(r);
      setMsg("Η δοκιμή επαναφοράς πέτυχε: το backup ανοίγει και είναι πλήρες.");
    } else {
      await reload();
    }
  }

  async function upload(file: File) {
    const r = await act.run(() =>
      api<{ token: string; created_at: string; app_version: string; rows: number; tables: number }>("/api/system/backups/upload", {
        method: "POST",
        body: file,
        headers: { "content-type": "application/octet-stream" },
      }),
    );
    if (r) setTarget({ kind: "upload", token: r.token, label: `${file.name} · από ${athens(r.created_at)} · έκδοση ${r.app_version} · ${r.rows} γραμμές` });
  }

  async function restore() {
    if (!target) return;
    const body = { password: confirm.password, confirm: confirm.text, ...(target.kind === "file" ? { name: target.name } : { token: target.token }) };
    const r = await act.run(() => post<{ message: string; safety_backup: string }>("/api/system/backups/restore", body));
    if (r) {
      setMsg(`${r.message} (Η προηγούμενη κατάσταση φυλάχτηκε στο ${r.safety_backup}.)`);
      setTimeout(() => router.push("/login"), 3000);
    }
  }

  async function showKey() {
    const r = await act.run(() => post<{ key: string; key_id: string; keys: number }>("/api/system/recovery-key", { password: keyPw }));
    if (r) {
      setKey(r);
      setKeyPw("");
    }
  }

  function downloadKey() {
    if (!key) return;
    const text = `GoldSeeker κλειδί ανάκτησης (κλειδί ${key.key_id})\n\n${key.key}\n\nΦύλαξέ το εκτός υπολογιστή (χαρτί, USB, password manager). Χωρίς αυτό κανένα backup δεν ανοίγει.\n${key.keys > 1 ? `Περιέχει ${key.keys} κλειδιά με κόμμα ανάμεσα: χρειάζονται όλα, μαζί.\n` : ""}Σε νέα εγκατάσταση: βάλε το στο αρχείο encryption.key του φακέλου δεδομένων πριν ξεκινήσεις την εφαρμογή.\n`;
    const name = `goldseeker-recovery-key-${key.key_id}.txt`;
    if (savesByMenu()) return void saveByMenu(new File([text], name, { type: "text/plain" })).catch(() => undefined);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    a.download = name;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(a.href), 60_000); // Safari reads it after the click
  }

  return (
    <Card
      title="Κρυπτογραφημένα backups"
      subtitle="Αντίγραφο όλης της βάσης, κρυπτογραφημένο (AES-256). Κάθε εβδομάδα γίνεται αυτόματα δοκιμή επαναφοράς σε δοκιμαστική βάση, για να ξέρεις ότι το backup ανοίγει."
      className="lg:col-span-2"
    >
      <div id="backups" className="scroll-mt-24 space-y-5">
        {msg && !act.error && <Alert tone="success">{msg}</Alert>}
        {act.error && <Alert tone="critical">{act.error}</Alert>}

        <div className="grid gap-3 sm:grid-cols-3">
          <div className="rounded-lg border border-ink-700 p-3">
            <div className="text-xs text-ink-400">Τελευταίο backup</div>
            <div className="mt-1 font-medium">{last ? athens(last.started_at) : "Κανένα ακόμα"}</div>
            {last && <div className="text-xs text-ink-400">{size(last.size_bytes)} · {last.rows} γραμμές</div>}
          </div>
          <div className="rounded-lg border border-ink-700 p-3">
            <div className="text-xs text-ink-400">Τελευταία δοκιμή επαναφοράς</div>
            <div className="mt-1 flex items-center gap-2 font-medium">
              {drill ? athens(drill.started_at) : "Καμία ακόμα"} {drill && <RunBadge r={drill} />}
            </div>
            {drill?.status === "failed" && <div className="text-xs text-loss">{drill.error}</div>}
          </div>
          <div className="flex flex-col justify-center gap-2 rounded-lg border border-ink-700 p-3">
            <Button onClick={backupNow} disabled={act.busy}>Backup τώρα</Button>
            <Button variant="ghost" onClick={() => drillNow()} disabled={act.busy || data.files.length === 0}>Δοκιμή επαναφοράς τώρα</Button>
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-[1fr_8rem_2fr_auto] md:items-end">
          <Field label="Αυτόματο backup">
            <Select value={form.schedule} onChange={(e) => setCfg({ ...form, schedule: e.target.value })}>
              {data.schedules.map((s) => (
                <option key={s} value={s}>{SCHEDULE_LABEL[s] ?? s}</option>
              ))}
            </Select>
          </Field>
          <Field label="Κράτα τα τελευταία">
            <Input type="number" min={data.keep_limits[0]} max={data.keep_limits[1]} value={form.keep} onChange={(e) => setCfg({ ...form, keep: e.target.value })} />
          </Field>
          <Field label="Φάκελος" hint="Καλύτερα σε άλλο δίσκο, USB ή φάκελο OneDrive/Google Drive: αν χαλάσει ο δίσκος, τα backups μένουν.">
            <Input value={form.dir} onChange={(e) => setCfg({ ...form, dir: e.target.value })} placeholder={data.config.default_dir} />
          </Field>
          <Button variant="ghost" onClick={saveConfig} disabled={act.busy || !cfg}>Αποθήκευση</Button>
        </div>

        <div>
          <h3 className="mb-2 text-sm font-medium">Αρχεία στον φάκελο ({data.files.length})</h3>
          {data.files.length === 0 ? (
            <p className="text-sm text-ink-400">Κανένα αρχείο ακόμα.</p>
          ) : (
            <ul className="max-h-56 space-y-1 overflow-y-auto text-sm">
              {data.files.map((f) => (
                <li key={f.name} className="flex flex-wrap items-center justify-between gap-2 rounded bg-ink-850 px-2 py-1">
                  <span className="font-mono text-xs">{f.name} <span className="text-ink-400">· {size(f.size_bytes)}</span></span>
                  <span className="flex gap-3 text-xs">
                    <SaveLink className="text-gold-300 hover:underline" href={`/api/system/backups/files/${encodeURIComponent(f.name)}`}>Λήψη</SaveLink>
                    <button className="text-ink-300 hover:text-gold-300" onClick={() => drillNow(f.name)} disabled={act.busy}>Δοκιμή</button>
                    <button className="text-loss hover:underline" onClick={() => setTarget({ kind: "file", name: f.name })}>Επαναφορά…</button>
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="grid gap-6 lg:grid-cols-2">
          <div className="space-y-2 rounded-lg border border-loss/30 p-4">
            <h3 className="text-sm font-medium text-loss">Επαναφορά</h3>
            <p className="text-xs text-ink-300">
              Αντικαθιστά <b>όλα</b> τα δεδομένα με αυτά του backup. Πρώτα το αρχείο ελέγχεται ολόκληρο σε δοκιμαστική βάση και γίνεται backup της
              τωρινής κατάστασης. Μετά συνδέεσαι ξανά.
            </p>
            <Field label="Ή ανέβασε αρχείο .gsbk (π.χ. από άλλο υπολογιστή)">
              <Input type="file" accept=".gsbk" onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = ""; // so the same file can be chosen again
                  if (file) void upload(file);
                }} disabled={act.busy} />
            </Field>
            {target && (
              <div className="space-y-2 rounded-lg bg-ink-850 p-3">
                <div className="text-sm">
                  Επαναφορά από: <span className="font-mono text-xs">{target.kind === "file" ? target.name : target.label}</span>
                </div>
                <Field label="Ο κωδικός σου">
                  <Input type="password" autoComplete="current-password" value={confirm.password} onChange={(e) => setConfirm({ ...confirm, password: e.target.value })} />
                </Field>
                <Field label={`Γράψε ${data.confirm_text} για επιβεβαίωση`}>
                  <Input value={confirm.text} onChange={(e) => setConfirm({ ...confirm, text: e.target.value })} />
                </Field>
                <div className="flex gap-2">
                  <Button variant="danger" onClick={restore} disabled={act.busy || confirm.text.trim() !== data.confirm_text || !confirm.password}>
                    Επαναφορά τώρα
                  </Button>
                  <Button variant="ghost" onClick={() => setTarget(null)}>Άκυρο</Button>
                </div>
              </div>
            )}
          </div>

          <div className="space-y-2 rounded-lg border border-gold-600/50 p-4">
            <h3 className="text-sm font-medium text-gold-300">Κλειδί ανάκτησης</h3>
            <p className="text-xs text-ink-300">
              Τα backups ανοίγουν μόνο με το κλειδί κρυπτογράφησης αυτής της εγκατάστασης. Αν χαθεί ο υπολογιστής, χωρίς το κλειδί τα backups
              είναι άχρηστα. Κατέβασέ το μία φορά και φύλαξέ το <b>εκτός υπολογιστή</b> (χαρτί, USB, password manager). Μην το στείλεις ποτέ σε κανέναν.
            </p>
            {key ? (
              <div className="space-y-2">
                <code className="block break-all rounded bg-ink-850 p-2 text-xs">{key.key}</code>
                <div className="flex gap-2">
                  <Button onClick={downloadKey}>Λήψη ως αρχείο</Button>
                  <Button variant="ghost" onClick={() => setKey(null)}>Απόκρυψη</Button>
                </div>
              </div>
            ) : (
              <div className="flex items-end gap-2">
                <div className="flex-1">
                  <Field label="Ο κωδικός σου">
                    <Input type="password" autoComplete="current-password" value={keyPw} onChange={(e) => setKeyPw(e.target.value)} />
                  </Field>
                </div>
                <Button variant="ghost" onClick={showKey} disabled={act.busy || !keyPw}>Εμφάνιση</Button>
              </div>
            )}
          </div>
        </div>

        <div>
          <h3 className="mb-2 text-sm font-medium">Ιστορικό</h3>
          <div className="max-h-64 overflow-y-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs text-ink-400">
                <tr>
                  <th className="py-1 font-medium">Πότε</th>
                  <th className="font-medium">Τι</th>
                  <th className="font-medium">Αρχείο</th>
                  <th className="text-right font-medium">Μέγεθος</th>
                  <th className="pl-3 font-medium">Αποτέλεσμα</th>
                </tr>
              </thead>
              <tbody>
                {data.runs.map((r) => (
                  <tr key={r.id} className="border-t border-ink-800 align-middle">
                    <td className="py-1 tabular-nums">{athens(r.started_at)}</td>
                    <td>
                      {KIND_LABEL[r.kind]} <span className="text-xs text-ink-400">{TRIGGER_LABEL[r.trigger] ?? r.trigger}</span>
                    </td>
                    <td className="font-mono text-xs">{r.file_name ?? "—"}</td>
                    <td className="text-right tabular-nums">{size(r.size_bytes)}</td>
                    <td className="pl-3">
                      <RunBadge r={r} />
                      {r.error && <div className="text-xs text-loss">{r.error}</div>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </Card>
  );
}
