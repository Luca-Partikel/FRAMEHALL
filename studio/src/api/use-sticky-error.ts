import { useState } from "react";

interface QueryOutcome<E> {
  error: E | null;
  data: unknown;
}

/**
 * A query's error, kept on screen while a query that has never succeeded checks again.
 *
 * TanStack Query resets such a query to "pending" (and drops its error) at the start of
 * every fetch: a window focus, the readiness interval or a "Try again" press would flash
 * a loading state over the error for as long as the retries take. This keeps the last
 * error until the query succeeds; check `isFetching` to show that a re-check is running.
 */
export function useStickyError<E>({ error, data }: QueryOutcome<E>): E | null {
  const [last, setLast] = useState<E | null>(null);
  // Adjusting state during render, as React documents for values derived from changes.
  if (error !== null) {
    if (error !== last) setLast(error);
    return error;
  }
  if (data !== undefined) {
    if (last !== null) setLast(null);
    return null;
  }
  return last;
}
