import type { ReactNode } from "react";
import { REFRESH } from "@/lib/hooks";
import { Alert, Button, Spinner } from "./ui";

type Loaded = { error: string | null };

/** Everything on the page, not only this list: what broke one request usually broke its neighbours too. */
const again = () => window.dispatchEvent(new Event(REFRESH));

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
 * One rule for every list or card fed by useApi: a failed request shows its error and a pending one a
 * spinner. The "nothing here" text appears only when the server really answered that there is nothing.
 */
export function DataState<T>({
  of,
  isEmpty,
  empty = null,
  children,
}: {
  of: Loaded & { data: T | null; loading: boolean };
  isEmpty?: (data: NonNullable<T>) => boolean;
  empty?: ReactNode;
  children: (data: NonNullable<T>) => ReactNode;
}) {
  const { data, loading } = of;
  if (data === null || data === undefined) {
    if (loading) return <Spinner />;
    return of.error ? <LoadFailed of={of} /> : <>{empty}</>;
  }
  return (
    <>
      <Stale of={of} className="mb-3" />
      {isEmpty?.(data) ? empty : children(data)}
    </>
  );
}
