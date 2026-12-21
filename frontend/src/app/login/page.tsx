"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { ApiError, get, post } from "@/lib/api";
import { Alert, Button, Field, Input, Spinner } from "@/components/ui";

export default function LoginPage() {
  const [setupRequired, setSetupRequired] = useState<boolean | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [password2, setPassword2] = useState("");
  const [totp, setTotp] = useState("");
  const [needTotp, setNeedTotp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const router = useRouter();

  useEffect(() => {
    get<{ setup_required: boolean }>("/api/auth/status")
      .then((r) => setSetupRequired(r.setup_required))
      .catch(() => setError("Ο server δεν απαντά. Τρέχει το backend;"));
  }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (setupRequired && password !== password2) {
      setError("Οι κωδικοί δεν ταιριάζουν.");
      return;
    }
    setBusy(true);
    try {
      if (setupRequired) {
        await post("/api/auth/setup", { username, password });
      } else {
        await post("/api/auth/login", { username, password, totp_code: needTotp ? totp : null });
      }
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError && err.code === "totp_required") {
        setNeedTotp(true);
      } else if (err instanceof ApiError && err.status === 423) {
        setError("Ο λογαριασμός κλειδώθηκε προσωρινά μετά από πολλές αποτυχίες. Δοκίμασε σε 15 λεπτά.");
      } else if (err instanceof ApiError && err.status === 429) {
        setError("Πολλές προσπάθειες. Περίμενε ένα λεπτό.");
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen place-items-center bg-[radial-gradient(ellipse_at_top,rgba(212,167,58,0.12),transparent_60%)] px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div className="mx-auto grid h-12 w-12 place-items-center rounded-xl bg-gradient-to-br from-gold-300 to-gold-600 text-xl font-black text-ink-950">G</div>
          <h1 className="mt-4 text-2xl font-semibold">
            Gold<span className="text-gold-400">Seeker</span>
          </h1>
          <p className="mt-1 text-sm text-ink-400">
            {setupRequired ? "Πρώτη εκκίνηση: δημιούργησε τον λογαριασμό ιδιοκτήτη" : "Σύνδεση"}
          </p>
        </div>

        {setupRequired === null && !error ? (
          <div className="flex justify-center">
            <Spinner />
          </div>
        ) : (
          <form onSubmit={submit} className="space-y-4 rounded-xl border border-ink-700 bg-ink-900/80 p-6">
            <Field label="Όνομα χρήστη">
              <Input autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} required minLength={3} />
            </Field>
            <Field label="Κωδικός" hint={setupRequired ? "Τουλάχιστον 12 χαρακτήρες, με 3 από: πεζά, κεφαλαία, αριθμούς, σύμβολα." : undefined}>
              <Input
                type="password"
                autoComplete={setupRequired ? "new-password" : "current-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </Field>
            {setupRequired && (
              <Field label="Επανάληψη κωδικού">
                <Input type="password" autoComplete="new-password" value={password2} onChange={(e) => setPassword2(e.target.value)} required />
              </Field>
            )}
            {needTotp && (
              <Field label="Κωδικός 2FA (6 ψηφία)">
                <Input inputMode="numeric" autoComplete="one-time-code" value={totp} onChange={(e) => setTotp(e.target.value)} maxLength={6} autoFocus required />
              </Field>
            )}
            {error && <Alert tone="critical">{error}</Alert>}
            <Button type="submit" className="w-full" disabled={busy || setupRequired === null}>
              {busy ? "…" : setupRequired ? "Δημιουργία λογαριασμού" : "Σύνδεση"}
            </Button>
          </form>
        )}
        <p className="mt-6 text-center text-xs text-ink-400">Όλα τα οικονομικά σου δεδομένα αποθηκεύονται κρυπτογραφημένα στον δικό σου server.</p>
      </div>
    </div>
  );
}
