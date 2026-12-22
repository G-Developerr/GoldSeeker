"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, Suspense, useEffect, useState } from "react";
import { get, post } from "@/lib/api";
import { NOTIFICATIONS_CHANGED } from "@/lib/hooks";
import type { AgentStatus, Me } from "@/lib/types";
import { AGENT_RENAMED, AgentAvatar } from "./agent";
import { BrandMark } from "./brand";
import { NAV } from "./nav";
import { NavIcon, Palette } from "./palette";
import { cx, Spinner } from "./ui";

const FOLDED = "goldseeker:nav-folded";

function readFolded(): string[] | null {
  try {
    const v: unknown = JSON.parse(localStorage.getItem(FOLDED) ?? "null");
    return Array.isArray(v) ? v.map(String) : null;
  } catch {
    return null;
  }
}

function NavLinks({ onNavigate, badges = {} }: { onNavigate?: () => void; badges?: Record<string, number> }) {
  const pathname = usePathname();
  const [folded, setFolded] = useState<string[]>(() => readFolded() ?? NAV.filter((g) => g.folded).map((g) => g.group));
  const isActive = (href: string) => pathname === href || (href !== "/" && pathname.startsWith(`${href}/`));

  function toggle(group: string) {
    const next = folded.includes(group) ? folded.filter((g) => g !== group) : [...folded, group];
    setFolded(next);
    try {
      localStorage.setItem(FOLDED, JSON.stringify(next));
    } catch {
      /* not remembered, still works */
    }
  }

  return (
    <nav className="space-y-4" aria-label="Μενού">
      {NAV.map((g) => {
        // The group of the open page never hides it.
        const open = !folded.includes(g.group) || g.items.some((it) => isActive(it.href));
        return (
          <div key={g.group}>
            <button
              type="button"
              aria-expanded={open}
              onClick={() => toggle(g.group)}
              className="flex w-full items-center justify-between px-3 pb-1.5 text-[10px] font-semibold uppercase tracking-[0.14em] text-ink-400 hover:text-ink-200"
            >
              {g.group}
              <span aria-hidden className={cx("transition-transform", open && "rotate-90")}>›</span>
            </button>
            {open && (
              <ul className="space-y-0.5">
                {g.items.map((it) => {
                  const active = isActive(it.href);
                  return (
                    <li key={it.href}>
                      <Link
                        href={it.href}
                        onClick={onNavigate}
                        aria-current={active ? "page" : undefined}
                        title={it.phase ? "Δεν είναι έτοιμο ακόμα: πάτα για να δεις τι θα κάνει" : undefined}
                        className={cx(
                          "flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm transition-colors",
                          active ? "bg-gold-500/10 text-gold-300" : it.phase ? "text-ink-300 hover:bg-ink-800 hover:text-ink-100" : "text-ink-200 hover:bg-ink-800",
                        )}
                      >
                        <NavIcon d={it.icon} />
                        <span className="min-w-0 flex-1 truncate">{it.label}</span>
                        {it.phase && <span className="shrink-0 rounded border border-ink-700 px-1.5 py-px text-[10px] text-ink-400">Σύντομα</span>}
                        {!!badges[it.href] && (
                          <span className="shrink-0 rounded-full bg-gold-500 px-1.5 text-[10px] font-semibold text-ink-950" aria-label={`${badges[it.href]} αδιάβαστες`}>
                            {badges[it.href] > 99 ? "99+" : badges[it.href]}
                          </span>
                        )}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        );
      })}
    </nav>
  );
}

function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2.5 px-3">
      <BrandMark size={32} />
      <span className="text-[15px] font-semibold tracking-wide">
        Gold<span className="text-gold-400">Seeker</span>
      </span>
    </Link>
  );
}

/** The named assistant in the sidebar: always one click away. */
function AgentCard({ name, onNavigate }: { name: string; onNavigate?: () => void }) {
  const pathname = usePathname();
  const active = pathname === "/agent";
  return (
    <Link
      href="/agent"
      onClick={onNavigate}
      className={cx(
        "mx-2 mt-5 flex items-center gap-3 rounded-xl border px-3 py-2.5 transition-colors",
        active ? "border-gold-500/60 bg-gold-500/10" : "border-ink-700 bg-ink-850/60 hover:border-gold-500/50",
      )}
    >
      <AgentAvatar size={34} pulse />
      <span className="min-w-0">
        <span className="block truncate text-sm font-semibold text-ink-100">{name}</span>
        <span className="block truncate text-[11px] text-ink-400">Ο βοηθός σου · Μίλα μου</span>
      </span>
    </Link>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [agentName, setAgentName] = useState("Τζίνι");
  const [open, setOpen] = useState(false);
  const [unread, setUnread] = useState(0);
  const [searching, setSearching] = useState(false);
  const router = useRouter();

  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      // By key position too: with a Greek keyboard Ctrl+K arrives as Ctrl+κ.
      if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.code === "KeyK" || e.key.toLowerCase() === "k")) {
        e.preventDefault();
        setSearching((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Unread notifications: checked every minute and right after the inbox changes.
  useEffect(() => {
    if (!me) return;
    let alive = true;
    const load = () =>
      get<{ unread: number }>("/api/notifications/unread-count")
        .then((r) => alive && setUnread(r.unread))
        .catch(() => undefined);
    void load();
    const timer = window.setInterval(load, 60_000);
    window.addEventListener(NOTIFICATIONS_CHANGED, load);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener(NOTIFICATIONS_CHANGED, load);
    };
  }, [me]);

  useEffect(() => {
    get<Me>("/api/auth/me")
      .then((m) => {
        setMe(m);
        // The name is cosmetic: if it cannot load, keep the default.
        get<AgentStatus>("/api/agent")
          .then((a) => setAgentName(a.name))
          .catch(() => undefined);
      })
      .catch(() => router.replace("/login"));
    const onRename = (e: Event) => setAgentName((e as CustomEvent<string>).detail);
    window.addEventListener(AGENT_RENAMED, onRename);
    return () => window.removeEventListener(AGENT_RENAMED, onRename);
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
        <AgentCard name={agentName} onNavigate={() => setOpen(false)} />
        <div className="mt-5 px-2">
          <Suspense fallback={null}>
            <NavLinks onNavigate={() => setOpen(false)} badges={{ "/notifications": unread }} />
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
          <button
            type="button"
            onClick={() => setSearching(true)}
            className="mr-auto flex items-center gap-2 rounded-lg p-2 text-sm text-ink-400 hover:text-gold-300 sm:w-64 sm:border sm:border-ink-700 sm:px-3 sm:py-1.5 sm:hover:border-gold-600"
            aria-label="Αναζήτηση"
          >
            <NavIcon d="M9 3a6 6 0 1 0 0 12A6 6 0 0 0 9 3zM13.5 13.5L17 17" />
            <span className="hidden flex-1 whitespace-nowrap text-left sm:inline">Αναζήτηση ή ερώτηση</span>
            <kbd className="hidden whitespace-nowrap rounded border border-ink-700 px-1.5 text-[10px] sm:inline">Ctrl K</kbd>
          </button>
          <div className="flex items-center gap-3 text-sm">
            <Link
              href="/agent"
              className="flex items-center gap-2 rounded-full border border-gold-600/60 py-0.5 pl-0.5 pr-3 text-xs text-gold-300 hover:bg-gold-500/10"
              title="Κάνε μια ερώτηση στον βοηθό σου"
            >
              <AgentAvatar size={24} />
              <span>{agentName}</span>
              <span className="hidden text-gold-300/70 sm:inline">· Ρώτα με</span>
            </Link>
            <Link
              href="/notifications"
              className="relative rounded-lg p-1.5 text-ink-300 hover:bg-ink-800 hover:text-gold-300"
              title={unread ? `${unread} αδιάβαστες ειδοποιήσεις` : "Ειδοποιήσεις"}
              aria-label="Ειδοποιήσεις"
            >
              <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6">
                <path d="M10 3a5 5 0 0 0-5 5v3l-1.5 3h13L15 11V8a5 5 0 0 0-5-5ZM8 16a2 2 0 0 0 4 0" strokeLinejoin="round" />
              </svg>
              {unread > 0 && (
                <span className="absolute -right-0.5 -top-0.5 grid h-4 min-w-4 place-items-center rounded-full bg-gold-500 px-1 text-[9px] font-bold text-ink-950">
                  {unread > 99 ? "99+" : unread}
                </span>
              )}
            </Link>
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
        {searching && <Palette agentName={agentName} onClose={() => setSearching(false)} />}
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}
