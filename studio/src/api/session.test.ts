import { describe, expect, it, vi } from "vitest";

import { CSRF_HEADER, createSessionFetch, readCookie } from "./session";

const BASE = "http://studio.test";

function problemResponse(status: number, code: string): Response {
  return new Response(JSON.stringify({ title: code, status, code }), {
    status,
    headers: { "Content-Type": "application/problem+json" },
  });
}

/** A fake Core with a cookie jar: refresh rotates the CSRF token. */
function fakeCore(options: { accessValid?: () => boolean; refresh?: () => Response } = {}) {
  let csrf = "csrf-1";
  let accessValid = true;
  const seen: { method: string; path: string; csrf: string | null; body: string }[] = [];
  const fetch = vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname;
    seen.push({
      method: request.method,
      path,
      csrf: request.headers.get(CSRF_HEADER),
      body: await request.clone().text(),
    });
    if (path === "/api/v1/auth/refresh") {
      const response = options.refresh?.() ?? new Response(null, { status: 204 });
      if (response.ok) {
        csrf = `csrf-${Number(csrf.split("-")[1]) + 1}`;
        accessValid = true;
      }
      return response;
    }
    if (!(options.accessValid?.() ?? accessValid)) return problemResponse(401, "token_expired");
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  });
  return {
    fetch,
    seen,
    cookies: () => `theme=dark; framehall_csrf=${csrf}`,
    expire: () => {
      accessValid = false;
    },
  };
}

describe("readCookie", () => {
  it("finds a cookie among others and decodes it", () => {
    expect(readCookie("framehall_csrf", "a=1; framehall_csrf=x%2By; b=2")).toBe("x+y");
    expect(readCookie("framehall_csrf", "a=1")).toBeUndefined();
  });
});

describe("createSessionFetch", () => {
  it("adds the CSRF header to state-changing requests only, read fresh each time", async () => {
    const core = fakeCore();
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch: core.fetch,
      readCookies: core.cookies,
    });

    await sessionFetch(new Request(`${BASE}/api/v1/things`));
    for (const method of ["POST", "PUT", "PATCH", "DELETE"]) {
      await sessionFetch(new Request(`${BASE}/api/v1/things`, { method }));
    }

    expect(core.seen.map((r) => [r.method, r.csrf])).toEqual([
      ["GET", null],
      ["POST", "csrf-1"],
      ["PUT", "csrf-1"],
      ["PATCH", "csrf-1"],
      ["DELETE", "csrf-1"],
    ]);
  });

  it("refreshes an expired session once and replays the request with the new token", async () => {
    const core = fakeCore();
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch: core.fetch,
      readCookies: core.cookies,
    });
    core.expire();

    const response = await sessionFetch(
      new Request(`${BASE}/api/v1/things`, { method: "POST", body: '{"name":"Movies"}' }),
    );

    expect(response.status).toBe(200);
    expect(core.seen.map((r) => [r.method, r.path, r.csrf, r.body])).toEqual([
      ["POST", "/api/v1/things", "csrf-1", '{"name":"Movies"}'],
      ["POST", "/api/v1/auth/refresh", "csrf-1", ""],
      ["POST", "/api/v1/things", "csrf-2", '{"name":"Movies"}'],
    ]);
  });

  it("shares one refresh between requests that expire together", async () => {
    const core = fakeCore();
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch: core.fetch,
      readCookies: core.cookies,
    });
    core.expire();

    const responses = await Promise.all(
      [1, 2, 3].map((i) => sessionFetch(new Request(`${BASE}/api/v1/things/${i}`))),
    );

    expect(responses.map((r) => r.status)).toEqual([200, 200, 200]);
    expect(core.seen.filter((r) => r.path === "/api/v1/auth/refresh")).toHaveLength(1);
  });

  it("retries the refresh once when another tab rotated the token first", async () => {
    const answers = [
      problemResponse(409, "refresh_token_rotated"),
      new Response(null, { status: 204 }),
    ];
    const core = fakeCore({
      refresh: () => answers.shift() ?? new Response(null, { status: 500 }),
    });
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch: core.fetch,
      readCookies: core.cookies,
    });
    core.expire();

    const response = await sessionFetch(new Request(`${BASE}/api/v1/things`));

    expect(response.status).toBe(200);
    expect(core.seen.filter((r) => r.path === "/api/v1/auth/refresh")).toHaveLength(2);
  });

  it("reports a signed-out session and returns the original 401 when refresh fails", async () => {
    const onSignedOut = vi.fn();
    const core = fakeCore({ refresh: () => problemResponse(401, "invalid_refresh_token") });
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch: core.fetch,
      readCookies: core.cookies,
      onSignedOut,
    });
    core.expire();

    const response = await sessionFetch(new Request(`${BASE}/api/v1/things`));

    expect(response.status).toBe(401);
    expect(onSignedOut).toHaveBeenCalledWith("invalid_refresh_token");
    expect(core.seen.filter((r) => r.path === "/api/v1/things")).toHaveLength(1);
  });

  it("refreshes when the browser has dropped the expired access cookie", async () => {
    // After 15 minutes the access cookie is gone: Core sees no token at all.
    let accessCookie = false;
    const fetch = vi.fn((request: Request) => {
      const path = new URL(request.url).pathname;
      if (path === "/api/v1/auth/refresh") {
        accessCookie = true;
        return Promise.resolve(new Response(null, { status: 200 }));
      }
      return Promise.resolve(
        accessCookie ? new Response("{}") : problemResponse(401, "not_authenticated"),
      );
    });
    const onSignedOut = vi.fn();
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch,
      readCookies: () => "framehall_csrf=csrf-1",
      onSignedOut,
    });

    expect((await sessionFetch(new Request(`${BASE}/api/v1/auth/me`))).status).toBe(200);
    expect(fetch.mock.calls.map(([r]) => new URL(r.url).pathname)).toEqual([
      "/api/v1/auth/me",
      "/api/v1/auth/refresh",
      "/api/v1/auth/me",
    ]);
    expect(onSignedOut).not.toHaveBeenCalled();
  });

  it("ends a session whose access cookie expired: refresh, then logout with the new token", async () => {
    let csrf = "csrf-1";
    let accessCookie = false;
    const seen: { path: string; csrf: string | null }[] = [];
    const fetch = vi.fn((request: Request) => {
      const path = new URL(request.url).pathname;
      seen.push({ path, csrf: request.headers.get(CSRF_HEADER) });
      if (path === "/api/v1/auth/refresh") {
        csrf = "csrf-2";
        accessCookie = true;
        return Promise.resolve(new Response(null, { status: 200 }));
      }
      return Promise.resolve(
        accessCookie
          ? new Response(null, { status: 204 })
          : problemResponse(401, "not_authenticated"),
      );
    });
    const onSignedOut = vi.fn();
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch,
      readCookies: () => `framehall_csrf=${csrf}`,
      onSignedOut,
    });

    const response = await sessionFetch(
      new Request(`${BASE}/api/v1/auth/logout`, { method: "POST" }),
    );

    expect(response.status).toBe(204);
    expect(seen).toEqual([
      { path: "/api/v1/auth/logout", csrf: "csrf-1" },
      { path: "/api/v1/auth/refresh", csrf: "csrf-1" },
      { path: "/api/v1/auth/logout", csrf: "csrf-2" },
    ]);
    expect(onSignedOut).not.toHaveBeenCalled();
  });

  it("returns the refresh's own answer when Core cannot renew the session", async () => {
    const onSignedOut = vi.fn();
    const core = fakeCore({ refresh: () => problemResponse(503, "server_busy") });
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch: core.fetch,
      readCookies: core.cookies,
      onSignedOut,
    });
    core.expire();

    const [first, second] = await Promise.all([
      sessionFetch(new Request(`${BASE}/api/v1/auth/logout`, { method: "POST" })),
      sessionFetch(new Request(`${BASE}/api/v1/things`)),
    ]);

    // Not the 401: a busy server must not look like a finished session.
    expect(first.status).toBe(503);
    expect(second.status).toBe(503);
    expect(await first.json()).toMatchObject({ code: "server_busy" });
    expect(await second.json()).toMatchObject({ code: "server_busy" });
    expect(core.seen.filter((r) => r.path === "/api/v1/auth/refresh")).toHaveLength(1);
    expect(onSignedOut).not.toHaveBeenCalled();
  });

  it("treats a missing token without session cookies as signed out", async () => {
    const fetch = vi.fn(() => Promise.resolve(problemResponse(401, "not_authenticated")));
    const onSignedOut = vi.fn();
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch,
      readCookies: () => "theme=dark",
      onSignedOut,
    });

    expect((await sessionFetch(new Request(`${BASE}/api/v1/auth/me`))).status).toBe(401);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(onSignedOut).toHaveBeenCalledWith("not_authenticated");
  });

  it("reports signed-out codes on ordinary requests without refreshing", async () => {
    const onSignedOut = vi.fn();
    const fetch = vi.fn(() => Promise.resolve(problemResponse(401, "refresh_token_reused")));
    const sessionFetch = createSessionFetch({
      baseUrl: BASE,
      fetch,
      readCookies: () => "",
      onSignedOut,
    });

    expect((await sessionFetch(new Request(`${BASE}/api/v1/auth/me`))).status).toBe(401);
    expect(onSignedOut).toHaveBeenCalledWith("refresh_token_reused");
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("never refreshes for authentication endpoints or CSRF failures", async () => {
    const fetch = vi.fn((request: Request) =>
      Promise.resolve(
        new URL(request.url).pathname === "/api/v1/things"
          ? problemResponse(403, "csrf_failed")
          : problemResponse(401, "token_expired"),
      ),
    );
    const sessionFetch = createSessionFetch({ baseUrl: BASE, fetch, readCookies: () => "" });

    await sessionFetch(new Request(`${BASE}/api/v1/auth/login`, { method: "POST" }));
    await sessionFetch(new Request(`${BASE}/api/v1/setup`, { method: "POST" }));
    await sessionFetch(new Request(`${BASE}/api/v1/things`, { method: "POST" }));

    expect(fetch).toHaveBeenCalledTimes(3);
  });
});
