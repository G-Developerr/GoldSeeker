"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { type ReactNode, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, post } from "@/lib/api";
import { count } from "@/lib/format";
import { ACCOUNT_CHANGED, NOTIFICATIONS_CHANGED, REFRESH, toLogin, useApi } from "@/lib/hooks";
import { badge, renew } from "@/lib/push";
import { useArrivals } from "@/lib/arrivals";
import { useSpotlight } from "@/lib/spotlight";
import type { AgentStatus, Me, NotificationItem } from "@/lib/types";
import { PHONE } from "@/lib/where";
import { AGENT_RENAMED, AgentAvatar } from "./agent";
import { BrandMark } from "./brand";
import { HeadsUp } from "./heads-up";
import { useInstalled } from "./install-card";
import { NAV } from "./nav";
import { NavIcon, Palette } from "./palette";
import { Button, cx, Spinner } from "./ui";
import { UpdatePopup, VersionLine } from "./updates";
import { PhoneLine, PhoneNewer, PhoneTrouble } from "./phone";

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
  const isActive = (href: string) => pathname === href || (href === "/" && pathname === "/intelligence") || (href !== "/" && pathname.startsWith(`${href}/`));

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
              className="flex w-full items-center justify-between px-3 pb-1.5 text-[10px] font-semibold uppercase pointer-coarse:py-2 tracking-[0.14em] text-ink-400 hover:text-ink-200"
            >
              {g.group}
              <span aria-hidden className={cx("transition-transform", open && "rotate-90")}>›</span>
            </button>
            {open && (
              <ul className="animate-fade space-y-0.5">
                {g.items.map((it) => {
                  const active = isActive(it.href);
                  return (
                    <li key={it.href}>
                      <Link
                        href={it.href}
                        onClick={onNavigate}
                        aria-current={active ? "page" : undefined}
                        className={cx(
                          "nav-item relative flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm pointer-coarse:py-2.5",
                          active ? "bg-gold-500/10 text-gold-300" : "text-ink-200 hover:bg-ink-800",
                        )}
                      >
                        <span aria-hidden className="nav-line" />
                        <NavIcon d={it.icon} />
                        <span className="min-w-0 flex-1 truncate">{it.label}</span>
                        {!!badges[it.href] && (
                          <span className="shrink-0 rounded-full bg-gold-500 px-1.5 text-[10px] font-semibold text-ink-950" aria-label={count(badges[it.href], "αδιάβαστη", "αδιάβαστες")}>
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

/** The list of pages scrolls by itself, next to the page and not with it. Its bar can always be seen and held, and
 * the open page is never out of sight in it. */
function MenuScroll({ children }: { children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const pathname = usePathname();
  useEffect(() => {
    const el = box.current;
    const on = el?.querySelector<HTMLElement>("[aria-current=page]");
    if (!el || !on) return;
    const [a, b] = [el.getBoundingClientRect(), on.getBoundingClientRect()];
    if (b.top < a.top || b.bottom > a.bottom) el.scrollTop += b.top - a.top - (a.height - b.height) / 2;
  }, [pathname]);
  return (
    <div ref={box} data-menu-scroll className="bar mt-4 min-h-0 flex-1 overflow-y-scroll overscroll-contain border-t border-ink-800 pb-[max(1.25rem,env(safe-area-inset-bottom))] pl-2 pr-1 pt-4">
      {children}
    </div>
  );
}

function Logo() {
  const health = useApi<{ version: string }>("/api/health");
  return (
    <Link href="/" className="flex items-center gap-2.5 px-3">
      <BrandMark size={32} />
      <span className="text-[15px] font-semibold tracking-wide">
        Gold<span className="text-gold-400">Seeker</span>
      </span>
      {health.data && <span className="mt-0.5 text-[11px] tabular-nums text-ink-400" title="Η έκδοση που τρέχει">{health.data.version}</span>}
    </Link>
  );
}

/** The named assistant in the sidebar: always one click away. */
function AgentCard({ name, scanning, onNavigate }: { name: string; scanning: boolean; onNavigate?: () => void }) {
  const pathname = usePathname();
  const active = pathname === "/agent";
  return (
    <Link
      href="/agent"
      onClick={onNavigate}
      className={cx(
        "lit mx-2 mt-5 flex items-center gap-3 rounded-xl border px-3 py-2.5",
        active ? "border-gold-500/60 bg-gold-500/10" : "border-ink-700 bg-ink-850/60 hover:border-gold-500/50",
      )}
    >
      <AgentAvatar size={34} pulse thinking={scanning} />
      <span className="min-w-0">
        <span className="block truncate text-sm font-semibold text-ink-100">{name}</span>
        <span className="block truncate text-[11px] text-ink-400">{scanning ? "Ψάχνω την αγορά…" : "Ο βοηθός σου · Μίλα μου"}</span>
      </span>
    </Link>
  );
}

const TABS = ["/", "/opportunities", "/agent", "/portfolio"];
const TAB_LABEL: Record<string, string> = { "/": "Αρχική", "/opportunities": "Ευκαιρίες", "/portfolio": "Χαρτοφυλάκιο" };
const ICON = new Map(NAV.flatMap((g) => g.items.map((i) => [i.href, i.icon] as const)));

/** Phone and tablet: the most used pages under the thumb, the rest behind «Μενού». */
function BottomBar({ agentName, unread, onMenu }: { agentName: string; unread: number; onMenu: () => void }) {
  const pathname = usePathname();
  const tab = "relative flex min-w-0 flex-auto flex-col items-center justify-center gap-0.5 px-0.5 text-[11px] active:scale-95";
  return (
    <nav className="no-print fixed inset-x-0 bottom-0 z-20 border-t border-ink-800 bg-ink-950 pb-[env(safe-area-inset-bottom)] lg:hidden" aria-label="Γρήγορη πλοήγηση">
      <div className="mx-auto flex h-14 max-w-xl px-[env(safe-area-inset-left)]">
        {TABS.map((href) => {
          const active = pathname === href;
          return (
            <Link key={href} href={href} aria-current={active ? "page" : undefined} className={cx(tab, active ? "text-gold-300" : "text-ink-300")}>
              <span aria-hidden className={cx("absolute inset-x-1/4 top-0 h-0.5 rounded-full bg-gold-500 transition-[scale,opacity] duration-300 ease-glide", active ? "scale-x-100" : "scale-x-0 opacity-0")} />
              {href === "/agent" ? <AgentAvatar size={22} /> : <NavIcon d={ICON.get(href) ?? ""} />}
              <span className="max-w-full truncate">{TAB_LABEL[href] ?? agentName}</span>
            </Link>
          );
        })}
        <button type="button" onClick={onMenu} className={cx(tab, "text-ink-300")}>
          <NavIcon d="M3 5h14M3 10h14M3 15h14" />
          <span>Μενού</span>
          {unread > 0 && <span className="absolute right-1/4 top-1.5 h-2 w-2 rounded-full bg-gold-500" aria-label={count(unread, "αδιάβαστη ειδοποίηση", "αδιάβαστες ειδοποιήσεις")} />}
        </button>
      </div>
    </nav>
  );
}

/** The first account of the installation, the only one that decides. */
const ROLE: Record<string, string> = { owner: "Διαχειριστής" };
const LATER = "goldseeker:install-later";

/** On the owner's phone, opened in a browser tab: how to make it an app. First page only, until answered. */
function InstallHint() {
  const installed = useInstalled();
  const pathname = usePathname();
  const [hidden, setHidden] = useState(() => {
    try {
      return localStorage.getItem(LATER) === "1";
    } catch {
      return false;
    }
  });
  if (installed || hidden || pathname !== "/") return null;
  return (
    <div className="no-print enter mb-5 flex flex-wrap items-center gap-3 rounded-xl border border-gold-600/50 bg-gold-500/5 px-4 py-3 text-sm">
      <span className="min-w-0 flex-1">Βάλε το GoldSeeker στην αρχική οθόνη, σαν κανονική εφαρμογή.</span>
      <Link href="/devices" className="font-medium text-gold-300">
        Πώς
      </Link>
      <button
        type="button"
        className="p-1 text-ink-400 hover:text-ink-100"
        onClick={() => {
          setHidden(true);
          try {
            localStorage.setItem(LATER, "1");
          } catch {
            /* shown again next time */
          }
        }}
      >
        Όχι τώρα
      </button>
    </div>
  );
}

/** A window stays open for hours and a phone comes back out of a pocket: figures older than ten minutes load
 * again in place. What is being typed, the scroll position and the open sections stay as they are. */
const STALE_MS = 10 * 60_000;

export function AppShell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [agentName, setAgentName] = useState("Τζίνι");
  const [open, setOpen] = useState(false);
  const [unread, setUnread] = useState(0);
  const [fresh, setFresh] = useState<NotificationItem[] | null>(null);
  const [scanning, setScanning] = useState(false);
  const [rings, setRings] = useState(0); // the bell swings when something new came, not when something was read
  const heard = useRef<number | null>(null);
  const [searching, setSearching] = useState(false);
  const [away, setAway] = useState(false); // the computer does not answer
  const [notOut, setNotOut] = useState(false); // sign-out did not reach the computer
  const loadedAt = useRef(0);
  const wasAway = useRef(false);
  const pricesAt = useRef<string | null | undefined>(undefined); // of the figures on the screen
  const router = useRouter();
  const pathname = usePathname();
  const menu = useRef<HTMLElement>(null);
  useSpotlight();
  useArrivals();

  useEffect(() => {
    loadedAt.current = Date.now(); // a page that has just opened loads its own figures
  }, [pathname, me]);

  useEffect(() => {
    if (!me) return;
    const look = () => {
      if (document.hidden || Date.now() - loadedAt.current < STALE_MS) return;
      loadedAt.current = Date.now();
      window.dispatchEvent(new Event(REFRESH));
    };
    const timer = window.setInterval(look, 30_000);
    document.addEventListener("visibilitychange", look);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", look);
    };
  }, [me]);

  // A notification of the phone was tapped while the app was open behind it.
  useEffect(() => {
    if (!("serviceWorker" in navigator)) return;
    const go = (e: MessageEvent<{ open?: unknown }>) => {
      if (typeof e.data?.open === "string" && /^\/(?![/\\])/.test(e.data.open)) router.push(e.data.open);
    };
    navigator.serviceWorker.addEventListener("message", go);
    return () => navigator.serviceWorker.removeEventListener("message", go);
  }, [router]);

  useEffect(() => {
    if (!open) return;
    const from = document.activeElement;
    const box = menu.current;
    // Its first link, once it can be seen: the keyboard and the screen reader go on inside the menu.
    const timer = window.setTimeout(() => box?.querySelector<HTMLElement>("a")?.focus({ preventScroll: true }), 60);
    const onEscape = (e: globalThis.KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onEscape);
    document.body.style.overflow = "hidden"; // the page behind the menu stays where it is
    const wide = window.matchMedia("(min-width: 1024px)"); // a tablet turned on its side has the menu in the page
    const turned = () => wide.matches && setOpen(false);
    wide.addEventListener("change", turned);
    return () => {
      window.clearTimeout(timer);
      if (from instanceof HTMLElement && box?.contains(document.activeElement)) from.focus({ preventScroll: true });
      wide.removeEventListener("change", turned);
      window.removeEventListener("keydown", onEscape);
      document.body.style.overflow = "";
    };
  }, [open]);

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

  // Unread notifications: checked twice a minute and right after the inbox changes.
  useEffect(() => {
    if (!me) return;
    let alive = true;
    const load = () =>
      get<{ unread: number; scanning: boolean; fresh: NotificationItem[]; prices_at: string | null }>("/api/notifications/unread-count")
        .then((r) => {
          if (!alive) return;
          setUnread(r.unread);
          setFresh(r.fresh);
          setScanning(r.scanning);
          if (heard.current !== null && r.unread > heard.current) setRings((n) => n + 1);
          heard.current = r.unread;
          badge(r.unread);
          const priced = pricesAt.current !== undefined && r.prices_at !== null && r.prices_at !== pricesAt.current;
          pricesAt.current = r.prices_at;
          if (!wasAway.current && (!priced || document.hidden)) return;
          wasAway.current = false;
          setAway(false);
          loadedAt.current = Date.now();
          window.dispatchEvent(new Event(REFRESH)); // back again, or new prices: so are the figures
        })
        .catch((e: unknown) => {
          if (!alive) return;
          // Signed out from another device: nothing of the owner's stays on this screen.
          if (e instanceof ApiError && e.status === 401) toLogin(router);
          else {
            wasAway.current = e instanceof ApiError && e.status === 0;
            setAway(wasAway.current);
          }
        });
    void load();
    let tick = 0;
    const timer = window.setInterval(() => (++tick % 3 === 0 || wasAway.current) && void load(), 10_000);
    window.addEventListener(NOTIFICATIONS_CHANGED, load);
    window.addEventListener(REFRESH, load);
    return () => {
      alive = false;
      window.clearInterval(timer);
      window.removeEventListener(NOTIFICATIONS_CHANGED, load);
      window.removeEventListener(REFRESH, load);
    };
  }, [me, router]);

  const signIn = useCallback(() => {
    get<Me>("/api/auth/me")
      .then((m) => {
        setMe(m);
        setAway(false);
        if (!PHONE) renew().catch(() => undefined);
        // The name is cosmetic: if it cannot load, keep the default.
        get<AgentStatus>("/api/agent")
          .then((a) => setAgentName(a.name))
          .catch(() => undefined);
      })
      .catch((e: unknown) => {
        // No answer or a fault is not "signed out": the password would not help.
        if (e instanceof ApiError && e.status === 401) toLogin(router);
        else setAway(true);
      });
  }, [router]);

  useEffect(() => {
    signIn();
    const onRename = (e: Event) => setAgentName((e as CustomEvent<string>).detail);
    const onAccount = () => void get<Me>("/api/auth/me").then(setMe).catch(() => undefined);
    window.addEventListener(AGENT_RENAMED, onRename);
    window.addEventListener(ACCOUNT_CHANGED, onAccount);
    return () => {
      window.removeEventListener(AGENT_RENAMED, onRename);
      window.removeEventListener(ACCOUNT_CHANGED, onAccount);
    };
  }, [signIn]);

  async function logout() {
    setNotOut(false);
    try {
      await post("/api/auth/logout");
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) {
        setOpen(false);
        setNotOut(true); // still signed in: the sign-in page would say otherwise
        return;
      }
    }
    setMe(null);
    badge(0);
    router.replace("/login");
  }

  if (!me) {
    return (
      <div className="grid min-h-dvh place-items-center px-6">
        {away ? (
          <div className="max-w-sm space-y-4 text-center">
            <BrandMark size={56} className="mx-auto" />
            <p className="text-sm text-ink-200">{PHONE ? "Το GoldSeeker δεν απαντά. Κλείσε το και άνοιξέ το ξανά." : "Το GoldSeeker δεν απαντά. Έλεγξε ότι η εφαρμογή είναι ανοιχτή στον υπολογιστή."}</p>
            <Button onClick={signIn}>Δοκίμασε ξανά</Button>
          </div>
        ) : (
          <Spinner />
        )}
      </div>
    );
  }

  return (
    <div className="flex min-h-dvh animate-fade pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)]">
      <aside
        ref={menu}
        role={open ? "dialog" : undefined}
        aria-modal={open || undefined}
        aria-label={open ? "Μενού" : undefined}
        className={cx(
          "fixed inset-y-0 left-0 z-40 flex w-72 max-w-[85vw] flex-col border-r border-ink-800 bg-ink-900 pt-[max(1.25rem,env(safe-area-inset-top))] transition-[translate,visibility] duration-300 ease-glide lg:visible lg:sticky lg:bottom-auto lg:z-10 lg:h-dvh lg:w-64 lg:shrink-0 lg:translate-x-0",
          open ? "translate-x-0" : "invisible -translate-x-full",
        )}
      >
        <Logo />
        {PHONE ? <PhoneLine onNavigate={() => setOpen(false)} /> : <VersionLine onNavigate={() => setOpen(false)} />}
        <AgentCard name={agentName} scanning={scanning} onNavigate={() => setOpen(false)} />
        <MenuScroll>
          <Suspense fallback={null}>
            <NavLinks onNavigate={() => setOpen(false)} badges={{ "/notifications": unread }} />
          </Suspense>
          <div className="mt-6 flex items-center justify-between border-t border-ink-800 px-3 pt-4 text-sm sm:hidden">
            <span className="min-w-0 text-ink-300"><span className="block truncate">{me.username}</span>{ROLE[me.role] && <span className="block text-[11px] text-gold-300">{ROLE[me.role]}</span>}</span>
            {!PHONE && <button onClick={logout} className="rounded-lg border border-ink-700 px-3 py-2 text-xs text-ink-300">
              Έξοδος
            </button>}
          </div>
        </MenuScroll>
      </aside>
      <div aria-hidden className={cx("fixed inset-0 z-30 bg-black/60 transition-[opacity,visibility] duration-300 lg:hidden", !open && "invisible opacity-0")} onClick={() => setOpen(false)} />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-[calc(3.5rem+env(safe-area-inset-top))] items-center justify-between border-b border-ink-800 bg-ink-950 px-4 pt-[env(safe-area-inset-top)] lg:px-8">
          <Link href="/" className="mr-1 lg:hidden" aria-label="Αρχική">
            <BrandMark size={28} />
          </Link>
          <button
            type="button"
            onClick={() => setSearching(true)}
            className="mr-auto flex min-w-0 items-center gap-2 rounded-lg p-2 text-sm text-ink-400 hover:text-gold-300 sm:w-72 sm:border sm:border-ink-700 sm:px-3 sm:py-1.5 sm:hover:border-gold-600"
            aria-label="Αναζήτηση"
          >
            <NavIcon d="M9 3a6 6 0 1 0 0 12A6 6 0 0 0 9 3zM13.5 13.5L17 17" />
            <span className="min-w-0 flex-1 truncate text-left">Αναζήτηση ή ερώτηση</span>
            <kbd className="hidden whitespace-nowrap rounded border border-ink-700 px-1.5 text-[10px] xl:inline pointer-coarse:hidden">Ctrl K</kbd>
          </button>
          <div className="flex shrink-0 items-center gap-3 text-sm">
            <Link
              href="/agent"
              className="hidden items-center gap-2 rounded-full border border-gold-600/60 py-0.5 pl-0.5 pr-3 text-xs text-gold-300 hover:bg-gold-500/10 lg:flex"
              title="Κάνε μια ερώτηση στον βοηθό σου"
            >
              <AgentAvatar size={24} />
              <span>{agentName}</span>
              <span className="hidden text-gold-300/70 xl:inline">· Ρώτα με</span>
            </Link>
            <Link
              href="/notifications"
              className="relative rounded-lg p-2 text-ink-300 hover:bg-ink-800 hover:text-gold-300"
              title={unread ? count(unread, "αδιάβαστη ειδοποίηση", "αδιάβαστες ειδοποιήσεις") : "Ειδοποιήσεις"}
              aria-label="Ειδοποιήσεις"
            >
              <svg key={`bell${rings}`} width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" className={cx("origin-top", rings > 0 && "animate-bell")}>
                <path d="M10 3a5 5 0 0 0-5 5v3l-1.5 3h13L15 11V8a5 5 0 0 0-5-5ZM8 16a2 2 0 0 0 4 0" strokeLinejoin="round" />
              </svg>
              {unread > 0 && (
                <span key={`unread${unread}`} className="absolute -right-0.5 -top-0.5 grid h-4 animate-pop min-w-4 place-items-center rounded-full bg-gold-500 px-1 text-[9px] font-bold text-ink-950">
                  {unread > 99 ? "99+" : unread}
                </span>
              )}
            </Link>
            {!PHONE && !me.totp_enabled && (
              <Link href="/security" className="rounded-full border border-warn/40 px-2.5 py-0.5 text-xs text-warn">
                <span className="hidden sm:inline">Ενεργοποίησε </span>2FA
              </Link>
            )}
            <span className="hidden text-ink-300 sm:inline" title={ROLE[me.role]}>{me.username}{ROLE[me.role] && <span className="ml-1.5 hidden rounded-full border border-gold-600/60 px-2 py-0.5 text-[10px] text-gold-300 lg:inline">{ROLE[me.role]}</span>}</span>
            {!PHONE && <button onClick={logout} className="hidden rounded-lg border border-ink-700 px-2.5 py-1 text-xs text-ink-300 sm:inline-block pointer-coarse:py-2 hover:border-gold-500 hover:text-gold-300">
              Έξοδος
            </button>}
          </div>
        </header>
        {searching && <Palette agentName={agentName} onClose={() => setSearching(false)} />}
        {away && (
          <div role="status" className="no-print animate-fade border-b border-warn/40 bg-warn/10 px-4 py-2 text-sm text-warn lg:px-8">
            {PHONE ? "Το GoldSeeker δεν απαντά. Κλείσε το και άνοιξέ το ξανά." : "Ο υπολογιστής με το GoldSeeker δεν απαντά. Ό,τι βλέπεις μπορεί να είναι παλιό."}
          </div>
        )}
        {notOut && (
          <div role="alert" className="no-print flex animate-fade flex-wrap items-center gap-x-4 gap-y-1 border-b border-loss/40 bg-loss/10 px-4 py-2 text-sm text-ink-100 lg:px-8">
            <span className="min-w-0 flex-1">Δεν έγινε έξοδος: το GoldSeeker δεν απάντησε. Η σύνδεση σε αυτή τη συσκευή είναι ακόμα ανοιχτή.</span>
            <button type="button" onClick={() => void logout()} className="py-1 font-medium text-gold-300">Δοκίμασε ξανά</button>
          </div>
        )}
        <main className="mx-auto w-full max-w-6xl flex-1 px-4 pb-[calc(5.5rem+env(safe-area-inset-bottom))] pt-6 lg:px-8 lg:pb-6">
          {me.remote && <InstallHint />}
          {children}
        </main>
      </div>
      <div className="no-print pointer-events-none fixed right-4 top-[calc(4.25rem+env(safe-area-inset-top))] z-20 flex w-72 max-w-[calc(100vw-2rem)] flex-col gap-3 lg:right-8">
        {PHONE ? <><PhoneTrouble /><PhoneNewer /></> : <UpdatePopup me={me} />}
        <HeadsUp fresh={fresh} />
      </div>
      <BottomBar agentName={agentName} unread={unread} onMenu={() => setOpen(true)} />
    </div>
  );
}
