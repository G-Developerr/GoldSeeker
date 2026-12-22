"use client";

import { useState } from "react";
import { DataState } from "@/components/data-state";
import { Alert, Badge, Button, Card } from "@/components/ui";
import { post } from "@/lib/api";
import { deviceName } from "@/lib/device";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";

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

const HOME = "127.0.0.1";
const FIRST = 5;

/** Every device that is signed in now, and a way to sign each one out. */
export function SessionsCard({ className }: { className?: string }) {
  const sessions = useApi<SessionRow[]>("/api/auth/sessions");
  const act = useAction();
  const [msg, setMsg] = useState<string | null>(null);
  const [now] = useState(() => Date.now());
  const [all, setAll] = useState(false);

  async function close(path: string, text: string) {
    setMsg(null);
    const ok = await act.run(() => post(path));
    if (ok !== undefined) setMsg(text);
    await sessions.reload();
  }

  return (
    <Card
      title="Συνδεδεμένες συσκευές"
      subtitle="Αν κάποια δεν είναι δική σου, αποσύνδεσέ την και άλλαξε κωδικό."
      className={className}
      actions={
        <Button variant="ghost" onClick={() => void close("/api/auth/sessions/revoke-others", "Οι άλλες συσκευές αποσυνδέθηκαν.")} disabled={act.busy}>
          Αποσύνδεση των άλλων
        </Button>
      }
    >
      {(act.error || msg) && (
        <div className="mb-3">
          <Alert tone={act.error ? "critical" : "success"}>{act.error ?? msg}</Alert>
        </div>
      )}
      <DataState of={sessions}>
        {(rows) => {
          // This one first, then the phone and the tablet, then older sign-ins on the computer itself.
          const rank = (s: SessionRow) => (s.current ? 0 : s.ip === HOME ? 2 : 1);
          const active = rows.filter((s) => !s.revoked && Date.parse(s.expires_at) > now).sort((a, b) => rank(a) - rank(b));
          const shown = all ? active : active.slice(0, FIRST);
          return (
            <>
              <ul className="divide-y divide-ink-800">
                {shown.map((s) => (
                  <li key={s.id} className="flex items-center justify-between gap-3 py-2.5">
                    <div className="min-w-0 text-sm">
                      <div className="text-ink-100">
                        {deviceName(s.user_agent)}
                        <span className="text-ink-400"> · {s.ip === HOME ? "στον υπολογιστή" : (s.ip ?? "—")}</span>
                      </div>
                      <div className="text-xs text-ink-400">
                        Τελευταία φορά {athens(s.last_seen_at)} · από {athens(s.created_at)}
                      </div>
                    </div>
                    {s.current ? (
                      <Badge tone="gold">Εδώ</Badge>
                    ) : (
                      <Button variant="ghost" className="shrink-0" onClick={() => void close(`/api/auth/sessions/${s.id}/revoke`, "Η συσκευή αποσυνδέθηκε.")} disabled={act.busy}>
                        Αποσύνδεση
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
              {active.length > shown.length && (
                <button type="button" onClick={() => setAll(true)} className="mt-2 py-1 text-xs text-gold-300 hover:underline">
                  Δείξε και τις υπόλοιπες {active.length - shown.length}
                </button>
              )}
            </>
          );
        }}
      </DataState>
    </Card>
  );
}
