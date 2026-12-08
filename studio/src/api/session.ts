/**
 * Browser session handling for cookie authentication (ADR-0006, docs/API.md):
 * adds the CSRF header to state-changing requests and renews an expired access
 * token once, transparently, before replaying the request.
 */
import { peekProblem } from "./problem";

export const CSRF_COOKIE = "framehall_csrf";
export const CSRF_HEADER = "X-CSRF-Token";
export const REFRESH_PATH = "/api/v1/auth/refresh";

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

/**
 * Endpoints whose 401 is the answer itself, not an expired session. Logout is not one of
 * them: it needs a valid access token, and a session whose access cookie has expired must
 * still be ended at Core, so its 401 is refreshed and replayed like any other.
 */
const NO_REFRESH_PATHS = new Set(["/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/setup"]);

/** Codes that mean the session is gone and the user has to sign in again. */
export const SIGNED_OUT_CODES = new Set([
  "not_authenticated",
  "invalid_token",
  "invalid_refresh_token",
  "refresh_token_reused",
]);

export type Fetch = (request: Request) => Promise<Response>;

type RefreshOutcome =
  { renewed: true } | { renewed: false; signedOut: boolean; response: Response };

export interface SessionFetchOptions {
  /** Origin of Core; defaults to the page's origin (Core serves Studio). */
  baseUrl?: string;
  /** Underlying fetch, for tests. */
  fetch?: Fetch;
  /** Cookie string to read the CSRF token from; defaults to `document.cookie`. */
  readCookies?: () => string;
  /** Called once per detection when Core reports that the session has ended. */
  onSignedOut?: (code: string) => void;
}

/** Reads one cookie value from a `document.cookie` style string. */
export function readCookie(name: string, cookies: string): string | undefined {
  for (const part of cookies.split(";")) {
    const separator = part.indexOf("=");
    if (separator === -1) continue;
    if (part.slice(0, separator).trim() === name) {
      return decodeURIComponent(part.slice(separator + 1).trim());
    }
  }
  return undefined;
}

/** Whether a 401 with this code may be a cookie session whose access token is gone. */
function canRefresh(code: string, cookies: string): boolean {
  if (code === "token_expired") return true;
  return code === "not_authenticated" && readCookie(CSRF_COOKIE, cookies) !== undefined;
}

function withCsrf(request: Request, cookies: string): Request {
  if (SAFE_METHODS.has(request.method.toUpperCase())) return request;
  const token = readCookie(CSRF_COOKIE, cookies);
  if (token) request.headers.set(CSRF_HEADER, token);
  return request;
}

/**
 * Wraps fetch with CSRF headers and one transparent session refresh.
 *
 * A 401 `token_expired` triggers `POST /api/v1/auth/refresh` (shared by all requests
 * that fail at the same time) and one replay of the original request with the renewed
 * CSRF token. So does a 401 `not_authenticated` while the CSRF cookie is present: the
 * access cookie expires with its token after 15 minutes and the browser drops it, so
 * Core sees no token at all, while the refresh and CSRF cookies live 30 days. A 409
 * `refresh_token_rotated` means another tab refreshed first: the refresh is retried once
 * with the newest cookies.
 *
 * When the refresh fails with a signed-out code, the session is gone: the original 401 is
 * returned and the code is reported through `onSignedOut`. When it fails for any other
 * reason (Core busy, a CSRF failure), the refresh's own answer is returned, so a caller
 * never mistakes an unreachable server for a finished session.
 */
export function createSessionFetch(options: SessionFetchOptions = {}): Fetch {
  const baseFetch: Fetch = options.fetch ?? ((request) => globalThis.fetch(request));
  const readCookies = options.readCookies ?? (() => document.cookie);
  const baseUrl = options.baseUrl ?? window.location.origin;
  let refreshing: Promise<RefreshOutcome> | null = null;

  const reportIfSignedOut = (code: string) => {
    if (SIGNED_OUT_CODES.has(code)) options.onSignedOut?.(code);
  };

  const sendRefresh = () =>
    baseFetch(
      withCsrf(
        new Request(new URL(REFRESH_PATH, baseUrl), {
          method: "POST",
          credentials: "same-origin",
          headers: { Accept: "application/json" },
        }),
        readCookies(),
      ),
    );

  async function refresh(): Promise<RefreshOutcome> {
    let response = await sendRefresh();
    if (response.status === 409 && (await peekProblem(response)).code === "refresh_token_rotated") {
      response = await sendRefresh();
    }
    if (response.ok) return { renewed: true };
    const { code } = await peekProblem(response);
    reportIfSignedOut(code);
    return { renewed: false, signedOut: SIGNED_OUT_CODES.has(code), response };
  }

  return async (request) => {
    // Keep an unsent copy: the body of the original is consumed by the first attempt.
    const replay = request.clone();
    const response = await baseFetch(withCsrf(request, readCookies()));
    if (response.status !== 401 || NO_REFRESH_PATHS.has(new URL(request.url).pathname)) {
      return response;
    }

    const problem = await peekProblem(response);
    if (!canRefresh(problem.code, readCookies())) {
      reportIfSignedOut(problem.code);
      return response;
    }

    refreshing ??= refresh().finally(() => {
      refreshing = null;
    });
    const outcome = await refreshing;
    if (outcome.renewed) return baseFetch(withCsrf(replay, readCookies()));
    // Every request waiting on the shared refresh gets its own copy of the answer.
    return outcome.signedOut ? response : outcome.response.clone();
  };
}
