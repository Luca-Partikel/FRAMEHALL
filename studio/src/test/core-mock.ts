import { vi } from "vitest";

/**
 * A fake FRAMEHALL Core for component and route tests. Routes are keyed by
 * "METHOD /path"; unknown requests fail like an unreachable server.
 */
export type CoreHandler = (request: Request) => Response | Promise<Response>;

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function problem(
  status: number,
  code: string,
  extra: Record<string, unknown> = {},
  headers: Record<string, string> = {},
): Response {
  return new Response(
    JSON.stringify({ type: "about:blank", title: `Problem ${code}`, status, code, ...extra }),
    { status, headers: { "Content-Type": "application/problem+json", ...headers } },
  );
}

export const systemInfo = {
  product: "FRAMEHALL",
  version: "0.1.0",
  api_version: "v1",
  server_name: "Living room",
} as const;

export const ready = {
  status: "ready",
  checks: {
    database: { status: "ok" },
    redis: { status: "ok" },
    migrations: { status: "ok" },
  },
} as const;

/** A healthy Core with the public endpoints Studio uses today. */
export const healthyCore: Record<string, CoreHandler> = {
  "GET /api/v1/system/info": () => json(systemInfo),
  "GET /health/ready": () => json(ready),
};

/** Replaces global fetch with the given routes and returns the mock for assertions. */
export function mockCore(routes: Record<string, CoreHandler>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    // Real fetch rejects straight away when the request was cancelled.
    if (request.signal.aborted) throw new DOMException("The operation was aborted.", "AbortError");
    const key = `${request.method} ${new URL(request.url).pathname}`;
    const handler = routes[key];
    if (!handler) throw new TypeError(`Failed to fetch (no mock for ${key})`);
    return handler(request);
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}
