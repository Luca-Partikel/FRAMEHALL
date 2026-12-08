import { QueryClient } from "@tanstack/react-query";

import { ApiProblem, NetworkError } from "./problem";

const MAX_RETRIES = 2;

/**
 * Retries only what can succeed on a second try: lost connections and server-side
 * failures. Client errors (4xx), including rate limits, are never retried automatically.
 */
export function shouldRetry(failureCount: number, error: unknown): boolean {
  if (failureCount >= MAX_RETRIES) return false;
  if (error instanceof NetworkError) return true;
  if (error instanceof ApiProblem) {
    return error.status === 408 || (error.status >= 500 && error.status !== 501);
  }
  return false;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: shouldRetry,
        retryDelay: (attempt) => Math.min(1000 * 2 ** attempt, 8000),
      },
      // Requests carry passwords, temporary passwords and PINs: forget them as soon as no
      // screen shows the request any more, not 5 minutes later.
      mutations: { retry: false, gcTime: 0 },
    },
  });
}
