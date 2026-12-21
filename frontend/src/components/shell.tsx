"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, Suspense, useEffect, useState } from "react";
import { get, post } from "@/lib/api";
import type { Me } from "@/lib/types";
import { cx, Spinner } from "./ui";

type NavItem = { href: string; label: string; phase?: number };

// Everything from the product spec is listed. Items with `phase` are not built yet: their page
// explains what is coming and when (components/coming-soon.tsx), never fake screens.
const NAV: { group: string; items: NavItem[] }[] = [
  {
    group: "Κύρια",
    items: [
      { href: "/", label: "Επισκόπηση" },
      { href: "/intelligence", label: "Ημερήσια Σύνοψη", phase: 5 },
      { href: "/market", label: "Αγορά" },
      { href: "/opportunities", label: "Κορυφαίες Ευκαιρίες", phase: 4 },
      { href: "/research", label: "Κέντρο Έρευνας AI" },
      { href: "/smart-money", label: "Smart Money", phase: 3 },
      { href: "/news", label: "Ειδήσεις" },
      { href: "/watchlist", label: "Παρακολούθηση", phase: 4 },
    ],
  },
  {
    group: "Χρήματα",
    items: [
      { href: "/finance", label: "Οικονομικό Προφίλ" },
      { href: "/venues", label: "Πλατφόρμες Αγοράς" },
      { href: "/portfolio", label: "Χαρτοφυλάκιο", phase: 4 },
      { href: "/pnl", label: "Κέρδη / Ζημιές", phase: 4 },
      { href: "/risk", label: "Διαχείριση Ρίσκου", phase: 4 },
    ],
  },
  {
    group: "Μάθηση",
    items: [
      { href: "/backtesting", label: "Backtesting Lab", phase: 6 },
      { href: "/paper", label: "Paper Trading", phase: 6 },
      { href: "/reports", label: "Ιστορικές Αναφορές", phase: 6 },
    ],
  },
  {
    group: "Σύστημα",
    items: [
      { href: "/rule-1", label: "Κανόνας #1 · Έξοδα" },
      { href: "/security", label: "Ασφάλεια & Δεδομένα" },
      { href: "/roadmap", label: "Οδικός Χάρτης" },
      { href: "/notifications", label: "Ειδοποιήσεις", phase: 5 },
      { href: "/data-sources", label: "Πηγές Δεδομένων" },
      { href: "/health", label: "Υγεία Συστήματος", phase: 7 },
    ],
  },
];

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  return (
    <nav className="space-y-5">
      {NAV.map((g) => (
        <div key={g.group}>
          <div className="px-3 pb-1.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-400">{g.group}</div>
          <ul className="space-y-0.5">
            {g.items.map((it) => {
              const active = pathname === it.href || (it.href !== "/" && pathname.startsWith(`${it.href}/`));
              return (
                <li key={it.href}>
                  <Link
                    href={it.href}
                    onClick={onNavigate}
                    title={it.phase ? `Έρχεται στη Φάση ${it.phase}: πάτα για να δεις τι θα κάνει` : undefined}
                    className={cx(
                      "flex items-center justify-between rounded-lg px-3 py-1.5 text-sm transition-colors",
                      active ? "bg-gold-500/10 text-gold-300" : it.phase ? "text-ink-300 hover:bg-ink-800 hover:text-ink-100" : "text-ink-200 hover:bg-ink-800",
                    )}
                  >
                    <span className="truncate">{it.label}</span>
                    {it.phase && (
                      <span className="ml-2 shrink-0 rounded border border-ink-700 px-1.5 py-px text-[10px] text-ink-400">Σύντομα</span>
                    )}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2.5 px-3">
      <span className="grid h-8 w-8 place-items-center rounded-lg bg-gradient-to-br from-gold-300 to-gold-600 text-sm font-black text-ink-950">G</span>
      <span className="text-[15px] font-semibold tracking-wide">
        Gold<span className="text-gold-400">Seeker</span>
      </span>
    </Link>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  const router = useRouter();

  useEffect(() => {
    get<Me>("/api/auth/me")
      .then(setMe)
      .catch(() => router.replace("/login"));
  }, [router]);

  async function logout() {
    await post("/api/auth/logout").catch(() => undefined);
    setMe(null);
    router.replace("/login");
  }

  if (!me) {
    return (
      <div className="grid min-h-screen place-items-center">
        <Spinner />
      </div>
    );
  }

  return (
    <div className="flex min-h-screen">
      <aside
        className={cx(
          "fixed inset-y-0 left-0 z-40 w-64 overflow-y-auto border-r border-ink-800 bg-ink-900 py-5 transition-transform lg:static lg:translate-x-0",
          open ? "translate-x-0" : "-translate-x-full",
        )}
      >
        <Logo />
        <div className="mt-6 px-2">
          <Suspense fallback={null}>
            <NavLinks onNavigate={() => setOpen(false)} />
          </Suspense>
        </div>
      </aside>
      {open && <div className="fixed inset-0 z-30 bg-black/60 lg:hidden" onClick={() => setOpen(false)} />}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between border-b border-ink-800 bg-ink-950/90 px-4 backdrop-blur lg:px-8">
          <button className="rounded-lg p-2 text-ink-300 hover:bg-ink-800 lg:hidden" onClick={() => setOpen(true)} aria-label="Μενού">
            <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8">
              <path d="M3 5h14M3 10h14M3 15h14" />
            </svg>
          </button>
          <div className="hidden text-xs text-ink-400 lg:block">Πρώτα η προστασία του κεφαλαίου · Καμία πληρωμή χωρίς το δικό σου ΟΚ</div>
          <div className="flex items-center gap-3 text-sm">
            {!me.totp_enabled && (
              <Link href="/security" className="hidden rounded-full border border-warn/40 px-2.5 py-0.5 text-xs text-warn sm:inline">
                Ενεργοποίησε 2FA
              </Link>
            )}
            <span className="text-ink-300">{me.username}</span>
            <button onClick={logout} className="rounded-lg border border-ink-700 px-2.5 py-1 text-xs text-ink-300 hover:border-gold-500 hover:text-gold-300">
              Έξοδος
            </button>
          </div>
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}
