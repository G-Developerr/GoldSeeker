import type { ReactNode } from "react";
import { REFRESH } from "@/lib/hooks";
import { Skeleton } from "./motion";
import { Alert, Button, cx } from "./ui";

type Loaded = { error: string | null };

/** Everything on the page, not only this list: what broke one request usually broke its neighbours too. */
const again = () => window.dispatchEvent(new Event(REFRESH));

/** What was on the screen before the owner chose another period, page or filter: dimmed until the new one comes. */
export function Settling({ of, children }: { of: { other?: boolean }; children: ReactNode }) {
  return (
    <div aria-busy={of.other || undefined} className={cx("relative transition-opacity duration-200", of.other && "pointer-events-none opacity-35")}>
      {children}
    </div>
  );
}

/** Nothing could be loaded: the reason and a way to try again. */
export function LoadFailed({ of }: { of: Loaded }) {
  if (!of.error) return null; // on the way to the sign-in page
  return (
    <div className="space-y-3">
      <Alert tone="critical">{of.error}</Alert>
      <Button variant="ghost" onClick={again}>
        Δοκίμασε ξανά
      </Button>
    </div>
  );
}

/** The page has data but the last refresh failed: say so and keep the page, with whatever is typed in it. */
export function Stale({ of, className = "mb-4" }: { of: Loaded; className?: string }) {
  if (!of.error) return null;
  return (
    <div className={className}>
      <Alert tone="warning">Δεν ανανεώθηκε, βλέπεις τα προηγούμενα: {of.error}</Alert>
    </div>
  );
}

/** Whichever of the two fits, for pages that show the rest of the screen in the meantime. */
export function Trouble({ of }: { of: Loaded & { data: unknown } }) {
  return of.data === null ? <LoadFailed of={of} /> : <Stale of={of} />;
}

/**
 * One rule for every list or card fed by useApi: a failed request shows its error and a pending one
 * the shape of what comes. The "nothing here" text appears only when the server really answered that there is nothing.
 */
export function DataState<T>({
  of,
  isEmpty,
  empty = null,
  page,
  children,
}: {
  of: Loaded & { data: T | null; loading: boolean; other?: boolean };
  isEmpty?: (data: NonNullable<T>) => boolean;
  empty?: ReactNode;
  /** The whole page waits for it, not one card. */
  page?: boolean;
  children: (data: NonNullable<T>) => ReactNode;
}) {
  const { data, loading } = of;
  if (data === null || data === undefined) {
    if (loading) return <Skeleton bare={!page} />;
    return of.error ? <LoadFailed of={of} /> : <>{empty}</>;
  }
  return (
    <>
      <Stale of={of} className="mb-3" />
      <Settling of={of}>{isEmpty?.(data) ? empty : children(data)}</Settling>
    </>
  );
}
