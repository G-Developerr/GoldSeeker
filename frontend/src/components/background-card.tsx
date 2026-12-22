"use client";

import { useState } from "react";
import { Alert, Button, Card } from "@/components/ui";
import { post, put } from "@/lib/api";
import { useAction, useApi } from "@/lib/hooks";
import type { DesktopState, Me } from "@/lib/types";

/** Desktop app only: keep working with the window closed, start with the computer, close completely. */
export function BackgroundCard() {
  const remote = useApi<Me>("/api/auth/me").data?.remote;
  const { data, setData } = useApi<DesktopState>("/api/desktop");
  const act = useAction();
  const [asking, setAsking] = useState(false);
  const [closed, setClosed] = useState(false);
  if (!data?.supported) return null;

  const save = (change: Partial<DesktopState>) =>
    void act.run(async () => setData(await put<DesktopState>("/api/desktop", change)));
  const quit = () =>
    void act.run(async () => {
      await post("/api/desktop/quit");
      setClosed(true);
    });

  if (closed)
    return (
      <Alert tone="info">
        Το GoldSeeker κλείνει εντελώς. Η έρευνα και οι έλεγχοι σταματούν μέχρι να το ξανανοίξεις.
      </Alert>
    );
  const row = "flex items-start gap-3 py-1.5 text-sm text-ink-200";
  const check = "mt-0.5 h-4 w-4 shrink-0 accent-gold-500";
  return (
    <Card title="Δουλεύει και με κλειστό παράθυρο" subtitle="Έρευνα, ειδοποιήσεις, stop του paper trading, συνόψεις και backups συνεχίζουν στο παρασκήνιο." className="mb-6">
      {/* On Linux the app is a browser page: no window of its own whose closing could mean anything. */}
      {data.system !== "linux" && <label className={row}>
        <input type="checkbox" className={check} checked={data.background} disabled={act.busy} onChange={(e) => save({ background: e.target.checked })} />
        <span>Να συνεχίζει όταν κλείνω το παράθυρο</span>
      </label>}
      <label className={row}>
        <input type="checkbox" className={check} checked={data.autostart} disabled={act.busy || !data.background || !data.autostart_available} onChange={(e) => save({ autostart: e.target.checked })} />
        <span>
          Να ξεκινά μόνο του όταν ανοίγει ο υπολογιστής
          {!data.autostart_available && (
            <span className="block text-xs text-warn">
              {data.system === "mac" ? "Βάλε πρώτα το GoldSeeker στον φάκελο Εφαρμογές και ξανάνοιξέ το." : "Δεν γίνεται σε αυτή την εγκατάσταση."}
            </span>
          )}
          {data.autostart && data.autostart_blocked && (
            <span className="block text-xs text-warn">Το έχεις κλείσει στα Windows: Ρυθμίσεις → Εφαρμογές → Εκκίνηση → GoldSeeker.</span>
          )}
        </span>
      </label>
      <p className="mt-2 text-xs text-ink-400">
        {data.system === "windows" ? "Θα το βρεις δίπλα στο ρολόι των Windows. " : "Το κλείνεις εντελώς από εδώ. "}Με τον υπολογιστή κλειστό ή σε αναστολή δεν τρέχει τίποτα· συνεχίζει μόλις ξανανοίξει.
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {asking ? (
          <>
            <span className="text-sm text-ink-200">Θα σταματήσουν η έρευνα και οι έλεγχοι. Σίγουρα;</span>
            <Button variant="danger" onClick={quit} disabled={act.busy}>
              Ναι, κλείσε το
            </Button>
            <Button variant="ghost" onClick={() => setAsking(false)}>
              Όχι
            </Button>
          </>
        ) : remote ? (
          <span className="text-xs text-ink-400">Το κλείσιμο γίνεται μόνο από τον υπολογιστή: από εδώ δεν θα μπορούσες να το ξανανοίξεις.</span>
        ) : (
          <Button variant="ghost" onClick={() => setAsking(true)}>
            Κλείσιμο εντελώς
          </Button>
        )}
      </div>
      {act.error && (
        <div className="mt-3">
          <Alert tone="critical">{act.error}</Alert>
        </div>
      )}
    </Card>
  );
}
