import createClient from "openapi-fetch";

import { ApiProblem, NetworkError, problemFromResponse } from "./problem";
import type { paths } from "./schema";
import { createSessionFetch, type SessionFetchOptions } from "./session";

/** Typed client for every Core endpoint in the OpenAPI document. */
export type ApiClient = ReturnType<typeof createClient<paths>>;

/** Creates the Core API client: same-origin cookies, CSRF header, session refresh. */
export function createApiClient(options: SessionFetchOptions = {}): ApiClient {
  const baseUrl = options.baseUrl ?? window.location.origin;
  return createClient<paths>({
    baseUrl,
    credentials: "same-origin",
    headers: { Accept: "application/json" },
    fetch: createSessionFetch({ ...options, baseUrl }),
  });
}

interface ClientResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/**
 * Runs a client call and normalises transport failures: aborts pass through, failed
 * connections and non-JSON answers (proxy or HTML error pages) become NetworkError.
 */
export async function send<T>(run: () => Promise<ClientResult<T>>): Promise<ClientResult<T>> {
  let result: ClientResult<T>;
  try {
    result = await run();
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === "AbortError") throw cause;
    throw new NetworkError(cause);
  }
  const { response, error } = result;
  const fromProxy = (response.status === 502 || response.status === 504) && !hasProblemCode(error);
  if (fromProxy) throw new NetworkError(problemFromResponse(response, error));
  return result;
}

/** Runs a client call and returns its data, or throws ApiProblem / NetworkError. */
export async function call<T>(run: () => Promise<ClientResult<T>>): Promise<T> {
  const { data, error, response } = await send(run);
  if (!response.ok) throw problemFromResponse(response, error);
  return data as T;
}

function hasProblemCode(body: unknown): boolean {
  return typeof body === "object" && body !== null && "code" in body;
}

export { ApiProblem, NetworkError };
