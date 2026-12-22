"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useState } from "react";
import { ApiError, get, post } from "@/lib/api";
import { BrandMark } from "@/components/brand";
import { Alert, Button, Field, Input, Spinner } from "@/components/ui";

// Only the username is remembered in this browser; the password is never stored by the app
// (the browser's / window's own password manager may offer to save it).
const USERNAME_KEY = "goldseeker.username";
const REMEMBER_KEY = "goldseeker.remember";

export default function LoginPage() {
  const [setupRequired, setSetupRequired] = useState<boolean | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [password2, setPassword2] = useState("");
  const [totp, setTotp] = useState("");
  const [needTotp, setNeedTotp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [remember, setRemember] = useState(true);
  const router = useRouter();

  useEffect(() => {
    // Already signed in (remembered session): go straight to the dashboard.
    get("/api/auth/me")
      .then(() => router.replace("/"))
      .catch(() => {
        try {
          const saved = window.localStorage.getItem(USERNAME_KEY);
          if (saved) setUsername((current) => current || saved);
          if (window.localStorage.getItem(REMEMBER_KEY) === "0") setRemember(false);
        } catch {
          // storage disabled: just type the username
        }
        get<{ setup_required: boolean }>("/api/auth/status")
          .then((r) => setSetupRequired(r.setup_required))
          .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)));
      });
  }, [router]);

  function rememberChoice() {
    try {
      window.localStorage.setItem(REMEMBER_KEY, remember ? "1" : "0");
      if (remember) window.localStorage.setItem(USERNAME_KEY, username);
      else window.localStorage.removeItem(USERNAME_KEY);
    } catch {
      // ignore
    }
  }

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
        await post("/api/auth/setup", { username, password, remember });
      } else {
        await post("/api/auth/login", { username, password, totp_code: needTotp ? totp : null, remember });
      }
      rememberChoice();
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
    <div className="grid min-h-dvh place-items-center bg-[radial-gradient(ellipse_at_top,rgba(212,167,58,0.12),transparent_60%)] px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <BrandMark size={56} className="mx-auto animate-pop" />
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
          <form onSubmit={submit} className="enter space-y-4 rounded-xl border border-ink-700 bg-ink-900/80 p-6">
            <Field label="Όνομα χρήστη">
              <Input autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} name="username" value={username} onChange={(e) => setUsername(e.target.value)} required minLength={3} />
            </Field>
            <Field label="Κωδικός" hint={setupRequired ? "Τουλάχιστον 12 χαρακτήρες, με 3 από: πεζά, κεφαλαία, αριθμούς, σύμβολα." : undefined}>
              <Input
                type="password"
                name="password"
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
            <label className="flex cursor-pointer items-start gap-2.5 text-sm text-ink-200">
              <input
                type="checkbox"
                className="mt-0.5 h-4 w-4 accent-gold-500"
                checked={remember}
                onChange={(e) => setRemember(e.target.checked)}
              />
              <span>
                Να με θυμάσαι σε αυτή τη συσκευή
                <span className="block text-xs text-ink-400">Η σύνδεση μένει ανοιχτή 30 ημέρες. Μην το επιλέγεις σε κοινόχρηστη συσκευή.</span>
              </span>
            </label>
            {error && <Alert tone="critical">{error}</Alert>}
            <Button type="submit" className="w-full" disabled={busy || setupRequired === null}>
              {busy ? "…" : setupRequired ? "Δημιουργία λογαριασμού" : "Σύνδεση"}
            </Button>
          </form>
        )}
        <p className="mt-6 text-center text-xs text-ink-400">{process.env.NEXT_PUBLIC_GOLDSEEKER_DESKTOP === "1" ? "Όλα τα οικονομικά σου δεδομένα αποθηκεύονται κρυπτογραφημένα μόνο στον υπολογιστή σου." : "Όλα τα οικονομικά σου δεδομένα αποθηκεύονται κρυπτογραφημένα στον δικό σου server."}</p>
      </div>
    </div>
  );
}
