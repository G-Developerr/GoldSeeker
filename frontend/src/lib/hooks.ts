"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get } from "./api";
import { REFRESH } from "./events";
import { PHONE } from "./where";

/** Fired after notifications are read, so the sidebar badge updates at once. */
export const NOTIFICATIONS_CHANGED = "gs:notifications-changed";

export { REFRESH };

/** Fired when 2FA is turned on or off, so the reminder in the header follows. */
export const ACCOUNT_CHANGED = "gs:account-changed";

const RETURN_TO = "goldseeker.return-to";

/** The session ended in the middle of something: after signing in, the owner is back on the same page. */
export function toLogin(router: { replace: (href: string) => void }) {
  if (PHONE) return; // nobody signs in there: the link was closed, and components/phone.tsx says it
  try {
    // A second request that ends after the move must not write the sign-in page itself.
    if (window.location.pathname.startsWith("/login")) return;
    sessionStorage.setItem(RETURN_TO, window.location.pathname + window.location.search);
  } catch {
    // storage disabled: the first page opens
  }
  router.replace("/login");
}

/** Where to go after signing in. Read once; only a page of this app. */
export function returnTo(): string {
  try {
    const to = sessionStorage.getItem(RETURN_TO) ?? "/";
    sessionStorage.removeItem(RETURN_TO);
    return /^\/(?![/\\]|login)/.test(to) ? to : "/";
  } catch {
    return "/";
  }
}

const isSignedOut = (e: unknown) => e instanceof ApiError && e.status === 401;

/** Load JSON from the API; redirects to /login on 401.
 *
 * Only the latest request may update state: a slow response for an older path (e.g. the
 * previous chart interval or search text) is ignored instead of overwriting newer data. When a
 * reload fails the data stays, next to the error. When another path fails the data goes: last
 * year's figures must not stand under this year's title. While another path loads, `other` is true: the
 * page dims what it still shows, because the label above it is already the new one. */
export function useApi<T>(path: string | null) {
  const [data, setState] = useState<T | null>(null);
  const [from, setFrom] = useState<string | null>(null); // the path that `data` came from
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(path !== null);
  const router = useRouter();
  const latest = useRef(0);
  const held = useRef<string | null>(null); // the path that `data` came from

  const reload = useCallback(async () => {
    if (!path) return;
    const id = ++latest.current;
    setLoading(true);
    try {
      const result = await get<T>(path);
      if (id !== latest.current) return;
      held.current = path;
      setFrom(path);
      // The same answer keeps its identity, so a refresh does not redraw charts that did not change.
      setState((old) => (old !== null && JSON.stringify(old) === JSON.stringify(result) ? old : result));
      setError(null);
    } catch (e) {
      if (id !== latest.current) return;
      if (isSignedOut(e)) {
        toLogin(router);
        return;
      }
      if (held.current !== path) setState(null);
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (id === latest.current) setLoading(false);
    }
  }, [path, router]);

  /** Data the page got another way (the reply to a save). A request already under way is older: ignored. */
  const setData = useCallback(
    (value: T | null | ((old: T | null) => T | null)) => {
      latest.current++;
      held.current = path;
      setFrom(path);
      setState(value);
      setError(null);
      setLoading(false);
    },
    [path],
  );

  useEffect(() => {
    // Initial load; reload() only sets state after the request settles.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload();
    const again = () => void reload();
    window.addEventListener(REFRESH, again);
    return () => window.removeEventListener(REFRESH, again);
  }, [reload]);

  return { data, error, loading, reload, setData, other: loading && data !== null && from !== path };
}

/** Wrap an async action with busy/error state; redirects to /login when the session has ended. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(async <R,>(fn: () => Promise<R>): Promise<R | undefined> => {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      if (isSignedOut(e)) toLogin(router);
      else setError(e instanceof Error ? e.message : String(e));
      return undefined;
    } finally {
      setBusy(false);
    }
  }, [router]);
  return { busy, error, run, setError };
}

/** The present, moving on by itself: a window can stay open for days. */
export function useNow(everyMs = 15_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const tick = () => setNow(new Date());
    const timer = window.setInterval(tick, everyMs);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [everyMs]);
  return now;
}
