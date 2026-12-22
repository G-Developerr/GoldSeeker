"use client";

import { useState } from "react";
import { BackupsCard } from "@/components/backups";
import { DataState } from "@/components/data-state";
import { Alert, Badge, Button, Card, Field, Input, PageHeader } from "@/components/ui";
import { post } from "@/lib/api";
import { athens } from "@/lib/format";
import { auditDetail, auditLabel } from "@/lib/audit";
import { useAction, useApi } from "@/lib/hooks";
import type { Me } from "@/lib/types";

interface SessionRow {
  id: number;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
  revoked: boolean;
}

interface AuditRow {
  action: string;
  detail: Record<string, unknown>;
  ip: string | null;
  created_at: string;
}

function SessionBadge({ s, now }: { s: SessionRow; now: number }) {
  if (s.current) return <Badge tone="gold">Αυτή</Badge>;
  if (s.revoked) return <Badge>Αποσυνδέθηκε</Badge>;
  if (Date.parse(s.expires_at) <= now) return <Badge>Έληξε</Badge>;
  return <Badge tone="gain">Ενεργή</Badge>;
}

export default function SecurityPage() {
  const me = useApi<Me>("/api/auth/me");
  const sessions = useApi<SessionRow[]>("/api/auth/sessions");
  const audit = useApi<AuditRow[]>("/api/audit?limit=50");
  const act = useAction();
  const [msg, setMsg] = useState<string | null>(null);
  // Each message appears in the card whose button was pressed.
  const [where, setWhere] = useState<"totp" | "password" | "sessions" | "delete">("totp");
  const at = (card: typeof where) => {
    setWhere(card);
    setMsg(null);
  };
  const note = (card: typeof where) =>
    where !== card ? null : act.error ? <div className="mt-3"><Alert tone="critical">{act.error}</Alert></div> : msg ? <div className="mt-3"><Alert tone="success">{msg}</Alert></div> : null;
  const [now] = useState(() => Date.now());

  const [pw, setPw] = useState({ current: "", next: "", next2: "" });
  const [qr, setQr] = useState<{ svg: string; uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [disable, setDisable] = useState({ password: "", code: "" });
  const [del, setDel] = useState({ password: "", confirm: "" });

  async function changePassword() {
    at("password");
    if (pw.next !== pw.next2) return act.setError("Οι νέοι κωδικοί δεν ταιριάζουν.");
    const ok = await act.run(() => post("/api/auth/password", { current_password: pw.current, new_password: pw.next }));
    if (ok) {
      setPw({ current: "", next: "", next2: "" });
      setMsg("Ο κωδικός άλλαξε. Οι άλλες συνδέσεις αποσυνδέθηκαν.");
      await sessions.reload();
    }
  }

  async function revokeOthers() {
    at("sessions");
    const ok = await act.run(() => post("/api/auth/sessions/revoke-others"));
    if (ok !== undefined) {
      setMsg("Οι άλλες συνδέσεις έκλεισαν.");
      await sessions.reload();
    }
  }

  async function beginTotp() {
    at("totp");
    const r = await act.run(() => post<{ qr_svg: string; otpauth_uri: string }>("/api/auth/totp/begin"));
    if (r) setQr({ svg: `data:image/svg+xml;base64,${btoa(r.qr_svg)}`, uri: r.otpauth_uri });
  }

  async function confirmTotp() {
    at("totp");
    const ok = await act.run(() => post("/api/auth/totp/confirm", { code }));
    if (ok) {
      setQr(null);
      setCode("");
      setMsg("Το 2FA ενεργοποιήθηκε.");
      await me.reload();
    }
  }

  async function disableTotp() {
    at("totp");
    const ok = await act.run(() => post("/api/auth/totp/disable", disable));
    if (ok) {
      setDisable({ password: "", code: "" });
      setMsg("Το 2FA απενεργοποιήθηκε.");
      await me.reload();
    }
  }

  async function deleteFinancial() {
    at("delete");
    if (!del.password) return act.setError("Γράψε και τον κωδικό σου.");
    if (!window.confirm("Οριστική διαγραφή όλων των εκδόσεων του οικονομικού προφίλ. Δεν αναιρείται. Συνέχεια;")) return;
    const r = await act.run(() => post<{ deleted_versions: number }>("/api/privacy/delete-financial-data", del));
    if (r) {
      setDel({ password: "", confirm: "" });
      setMsg(`Διαγράφηκαν ${r.deleted_versions} εκδόσεις.`);
    }
  }

  return (
    <>
      <PageHeader title="Ασφάλεια & Δεδομένα" subtitle="Σύνδεση, 2FA, ενεργές συνεδρίες, κρυπτογραφημένα backups, ιστορικό ενεργειών και τα δεδομένα σου." />

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Έλεγχος ταυτότητας δύο παραγόντων (2FA)" actions={!me.data ? null : me.data.totp_enabled ? <Badge tone="gain">Ενεργό</Badge> : <Badge tone="warn">Ανενεργό</Badge>}>
          {!me.data ? (
            <DataState of={me}>{() => null}</DataState>
          ) : me.data.totp_enabled ? (
            <div className="space-y-3">
              <p className="text-sm text-ink-300">Για απενεργοποίηση χρειάζεται ο κωδικός σου και ένας τρέχων κωδικός 2FA.</p>
              <Field label="Κωδικός"><Input type="password" value={disable.password} onChange={(e) => setDisable({ ...disable, password: e.target.value })} /></Field>
              <Field label="Κωδικός 2FA"><Input inputMode="numeric" maxLength={6} value={disable.code} onChange={(e) => setDisable({ ...disable, code: e.target.value })} /></Field>
              <Button variant="danger" onClick={disableTotp} disabled={act.busy}>Απενεργοποίηση 2FA</Button>
            </div>
          ) : qr ? (
            <div className="space-y-3">
              <p className="text-sm text-ink-300">Σκάναρε τον κωδικό με μια εφαρμογή authenticator (π.χ. Aegis, Google Authenticator) και γράψε τα 6 ψηφία.</p>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img src={qr.svg} alt="QR 2FA" className="h-44 w-44 rounded-lg bg-white p-2" />
              <Field label="Κωδικός 2FA"><Input inputMode="numeric" maxLength={6} value={code} onChange={(e) => setCode(e.target.value)} /></Field>
              <Button onClick={confirmTotp} disabled={act.busy || code.length !== 6}>Επιβεβαίωση</Button>
            </div>
          ) : (
            <div className="space-y-3">
              <p className="text-sm text-ink-300">Προστατεύει τα οικονομικά σου στοιχεία ακόμα κι αν διαρρεύσει ο κωδικός σου. Προτείνεται έντονα.</p>
              <Button onClick={beginTotp} disabled={act.busy}>Ενεργοποίηση 2FA</Button>
            </div>
          )}
          {note("totp")}
        </Card>

        <Card title="Αλλαγή κωδικού">
          <div className="space-y-3">
            <Field label="Τρέχων κωδικός"><Input type="password" autoComplete="current-password" value={pw.current} onChange={(e) => setPw({ ...pw, current: e.target.value })} /></Field>
            <Field label="Νέος κωδικός" hint="Τουλάχιστον 12 χαρακτήρες, με 3 από τα 4: μικρά, κεφαλαία, αριθμούς, σύμβολα."><Input type="password" autoComplete="new-password" value={pw.next} onChange={(e) => setPw({ ...pw, next: e.target.value })} /></Field>
            <Field label="Επανάληψη νέου"><Input type="password" autoComplete="new-password" value={pw.next2} onChange={(e) => setPw({ ...pw, next2: e.target.value })} /></Field>
            <Button onClick={changePassword} disabled={act.busy || !pw.current || !pw.next}>Αλλαγή</Button>
          </div>
          {note("password")}
        </Card>

        <Card
          title="Συνεδρίες"
          actions={<Button variant="ghost" onClick={revokeOthers} disabled={act.busy}>Αποσύνδεση των άλλων</Button>}
          className="lg:col-span-2"
        >
          {where === "sessions" && <div className="mb-3">{note("sessions")}</div>}
          <DataState of={sessions}>
            {(rows) => (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[460px] text-sm">
                  <thead className="text-left text-xs text-ink-400"><tr><th className="py-1.5">Ξεκίνησε</th><th>Τελευταία δραστηριότητα</th><th>IP</th><th>Κατάσταση</th></tr></thead>
                  <tbody>
                    {rows.map((s) => (
                      <tr key={s.id} className="border-t border-ink-800">
                        <td className="py-2">{athens(s.created_at)}</td>
                        <td>{athens(s.last_seen_at)}</td>
                        <td className="font-mono text-xs">{s.ip ?? "—"}</td>
                        <td><SessionBadge s={s} now={now} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </DataState>
        </Card>

        <Card title="Τα δεδομένα σου" className="lg:col-span-2">
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="space-y-2">
              <h3 className="text-sm font-medium">Εξαγωγή</h3>
              <p className="text-sm text-ink-300">Κατέβασε όλα όσα έχουν αποθηκευτεί για σένα, αποκρυπτογραφημένα, σε JSON. Φύλαξε το αρχείο με προσοχή.</p>
              <a href="/api/privacy/export" className="inline-block rounded-lg border border-ink-600 px-3.5 py-2 text-sm hover:border-gold-500 hover:text-gold-300">Λήψη εξαγωγής</a>
            </div>
            <div className="space-y-2">
              <h3 className="text-sm font-medium text-loss">Οριστική διαγραφή οικονομικών στοιχείων</h3>
              <Field label="Κωδικός"><Input type="password" value={del.password} onChange={(e) => setDel({ ...del, password: e.target.value })} /></Field>
              <Field label='Γράψε DELETE για επιβεβαίωση'><Input value={del.confirm} onChange={(e) => setDel({ ...del, confirm: e.target.value })} /></Field>
              <Button variant="danger" onClick={deleteFinancial} disabled={act.busy || del.confirm !== "DELETE"}>Διαγραφή</Button>
              {note("delete")}
            </div>
          </div>
        </Card>

        <BackupsCard />

        <Card title="Ιστορικό ενεργειών" subtitle="Δεν αλλάζει και δεν διαγράφεται. Δεν περιέχει κωδικούς ή οικονομικά ποσά." className="lg:col-span-2">
          <DataState of={audit}>
            {(rows) => (
              <ul className="max-h-80 space-y-1 overflow-y-auto text-xs">
                {rows.map((a, i) => (
                  <li key={i} className="flex flex-wrap gap-x-3 rounded bg-ink-850 px-2 py-1">
                    <span className="text-ink-400">{athens(a.created_at)}</span>
                    <span className="text-ink-200" title={a.action}>{auditLabel(a.action)}</span>
                    <span className="text-ink-400">{auditDetail(a.detail)}</span>
                  </li>
                ))}
              </ul>
            )}
          </DataState>
        </Card>
      </div>
    </>
  );
}
