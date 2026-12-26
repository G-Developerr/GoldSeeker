"use client";

import Link from "next/link";
import { useState, useSyncExternalStore } from "react";
import { DataState } from "@/components/data-state";
import { useDeviceKind, useInstalled } from "@/components/install-card";
import { Alert, Badge, Button, Card } from "@/components/ui";
import { del, post } from "@/lib/api";
import { deviceName } from "@/lib/device";
import { athens } from "@/lib/format";
import { useAction, useApi } from "@/lib/hooks";
import { pushSupport, type PushState, turnOff, turnOn } from "@/lib/push";

const never = () => () => undefined;

/** Notifications on the lock screen of the phone or tablet that shows this page. */
export function PushCard({ onChanged }: { onChanged?: () => void }) {
  const state = useApi<PushState>("/api/push");
  const act = useAction();
  const [sent, setSent] = useState(false);
  const kind = useDeviceKind();
  const installed = useInstalled();
  const apple = kind === "iphone" || kind === "ipad";
  const support = useSyncExternalStore(never, () => pushSupport(installed, apple), () => "no" as const);

  function took(s: PushState | undefined) {
    if (!s) return;
    state.setData(s);
    onChanged?.();
  }

  async function test() {
    setSent(false);
    if ((await act.run(() => post("/api/notifications/channels/push/test"))) !== undefined) setSent(true);
    void state.reload();
  }

  async function remove(id: string, here: boolean) {
    setSent(false);
    if (here) await turnOff().catch(() => undefined);
    took(await act.run(() => del<PushState>(`/api/push/devices/${encodeURIComponent(id)}`)));
  }

  return (
    <Card title="Στην οθόνη του κινητού" subtitle="Δωρεάν, χωρίς άλλη εφαρμογή. Έρχονται και με κλειδωμένη οθόνη, χωρίς τα ποσά σου.">
      <DataState of={state}>
        {(s) => {
          const here = s.devices.find((d) => d.this);
          return (
            <div className="space-y-4 text-sm">
              {act.error && <Alert tone="warning">{act.error}</Alert>}
              {sent && <Alert tone="success">Στάλθηκε. Έρχεται σε λίγα δευτερόλεπτα.</Alert>}
              {support === "install" ? (
                <Alert tone="info">
                  Στο {kind === "ipad" ? "iPad" : "iPhone"} πρώτα μπαίνει το εικονίδιο στην οθόνη Αφετηρίας (iOS 16.4 ή νεότερο). Μετά άνοιξε το GoldSeeker από εκεί και έλα ξανά εδώ.{" "}
                  <Link href="/devices" className="text-gold-300 underline">Δες πώς</Link>
                </Alert>
              ) : support === "denied" ? (
                <Alert tone="info">
                  Οι ειδοποιήσεις είναι κλειστές για το GoldSeeker σε αυτή τη συσκευή. {apple ? "Άνοιξέ τες από Ρυθμίσεις, Ειδοποιήσεις, GoldSeeker." : "Άνοιξέ τες από τις ρυθμίσεις της εφαρμογής ή του browser."}
                </Alert>
              ) : support === "no" ? (
                <p className="text-ink-300">
                  Γίνεται μόνο σε κινητό ή τάμπλετ που βλέπει αυτόν τον υπολογιστή με Tailscale: μπες από εκεί σε αυτή τη σελίδα. Πώς ανοίγει:{" "}
                  <Link href="/devices" className="text-gold-300 underline">Κινητό &amp; τάμπλετ</Link>, «Άλλος τρόπος».
                </p>
              ) : (
                !here && <Button onClick={() => void act.run(() => turnOn(s.key)).then(took)} disabled={act.busy}>Ενεργοποίηση σε αυτή τη συσκευή</Button>
              )}
              {s.devices.length > 0 && (
                <>
                  <ul className="divide-y divide-ink-800">
                    {s.devices.map((d) => (
                      <li key={d.id} className="flex items-center justify-between gap-3 py-2">
                        <span className="min-w-0">
                          <span className="text-ink-100">{deviceName(d.user_agent)}</span> {d.this && <Badge tone="gold">Εδώ</Badge>}
                          <span className="block text-xs text-ink-400">από {athens(d.added_at)}</span>
                        </span>
                        <Button variant="danger" onClick={() => void remove(d.id, d.this)} disabled={act.busy}>Κλείσιμο</Button>
                      </li>
                    ))}
                  </ul>
                  <Button variant="ghost" onClick={() => void test()} disabled={act.busy}>Στείλε δοκιμαστικό</Button>
                  <p className="text-xs text-ink-400">Αν αποσυνδέσεις μια συσκευή, σταματούν και οι ειδοποιήσεις της.</p>
                </>
              )}
            </div>
          );
        }}
      </DataState>
    </Card>
  );
}
