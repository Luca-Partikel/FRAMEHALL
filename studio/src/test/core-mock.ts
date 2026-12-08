import { vi } from "vitest";

import { FakeCore, json, type FakeCoreOptions } from "./fake-core";

export { FakeCore, json, problem } from "./fake-core";

/**
 * A fake FRAMEHALL Core for component and route tests. Routes are keyed by
 * "METHOD /path"; unknown requests fail like an unreachable server.
 */
export type CoreHandler = (request: Request) => Response | Promise<Response>;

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

/**
 * Replaces global fetch with a stateful fake Core (signed in as "anna" with an active
 * profile unless options say otherwise) and returns it, to change its state or inspect
 * requests. Cookies it sets reach `document.cookie`, as a browser would store them.
 */
export function installFakeCore(options: FakeCoreOptions | FakeCore = {}): FakeCore {
  const core = options instanceof FakeCore ? options : new FakeCore(options);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const response = await core.handle(
        input instanceof Request ? input : new Request(input, init),
      );
      for (const cookie of response.headers.getSetCookie()) document.cookie = cookie;
      return response;
    }),
  );
  return core;
}

/** Removes every cookie a test left in `document.cookie`. */
export function clearCookies() {
  for (const part of document.cookie.split(";")) {
    const name = part.split("=")[0]?.trim();
    if (name) document.cookie = `${name}=; path=/; max-age=0`;
  }
}
