import type { ReactNode } from "react";
import { Alert, Spinner } from "./ui";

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
  of: { data: T | null; error: string | null; loading: boolean };
  isEmpty?: (data: NonNullable<T>) => boolean;
  empty?: ReactNode;
  children: (data: NonNullable<T>) => ReactNode;
}) {
  const { data, error, loading } = of;
  if (data === null || data === undefined) {
    if (error) return <Alert tone="critical">{error}</Alert>;
    return loading ? <Spinner /> : <>{empty}</>;
  }
  return (
    <>
      {error && (
        <div className="mb-3">
          <Alert tone="warning">Δεν ανανεώθηκε: {error}</Alert>
        </div>
      )}
      {isEmpty?.(data) ? empty : children(data)}
    </>
  );
}
