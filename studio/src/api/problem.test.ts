import { describe, expect, it } from "vitest";

import {
  ApiProblem,
  NetworkError,
  describeError,
  peekProblem,
  problemFromResponse,
} from "./problem";

describe("problemFromResponse", () => {
  it("reads Core's problem document, request id and Retry-After", () => {
    const response = new Response(null, {
      status: 429,
      headers: { "X-Request-ID": "req-1", "Retry-After": "30" },
    });
    const problem = problemFromResponse(response, {
      title: "Too many requests",
      status: 429,
      code: "rate_limited",
      detail: "Slow down.",
      errors: [{ field: "body.username", message: "Required" }, { nonsense: true }],
    });
    expect(problem).toBeInstanceOf(ApiProblem);
    expect(problem).toMatchObject({
      status: 429,
      code: "rate_limited",
      title: "Too many requests",
      detail: "Slow down.",
      requestId: "req-1",
      retryAfterSeconds: 30,
    });
    expect(problem.errors).toEqual([{ field: "body.username", message: "Required" }]);
  });

  it("reads the reason and the provider of Source Manager problems", () => {
    const response = new Response(null, { status: 409 });
    expect(
      problemFromResponse(response, {
        status: 409,
        code: "provider_disabled",
        provider_id: "youtube",
      }),
    ).toMatchObject({ code: "provider_disabled", providerId: "youtube", reason: undefined });
    expect(
      problemFromResponse(response, {
        status: 409,
        code: "item_unavailable",
        reason: "sign_in_required",
        provider_id: 7,
      }),
    ).toMatchObject({ reason: "sign_in_required", providerId: undefined });
  });

  it("derives a code from the status when the body is not a problem document", () => {
    const response = new Response("<html>Bad gateway</html>", {
      status: 502,
      statusText: "Bad Gateway",
    });
    const problem = problemFromResponse(response, "<html>Bad gateway</html>");
    expect(problem).toMatchObject({ status: 502, code: "bad_gateway", title: "Bad Gateway" });
    expect(problemFromResponse(new Response(null, { status: 418 }), null).code).toBe("http_418");
  });

  it("understands Retry-After as an HTTP date", () => {
    const inOneMinute = new Date(Date.now() + 60_000).toUTCString();
    const response = new Response(null, { status: 503, headers: { "Retry-After": inOneMinute } });
    const seconds = problemFromResponse(response, {}).retryAfterSeconds;
    expect(seconds).toBeGreaterThan(55);
    expect(seconds).toBeLessThanOrEqual(60);
  });

  it("peeks at the body without consuming the response", async () => {
    const response = new Response(
      JSON.stringify({ code: "token_expired", status: 401, title: "x" }),
      {
        status: 401,
      },
    );
    expect((await peekProblem(response)).code).toBe("token_expired");
    expect(await response.json()).toMatchObject({ code: "token_expired" });
  });
});

describe("describeError", () => {
  const problem = (
    status: number,
    extra: Partial<ConstructorParameters<typeof ApiProblem>[0]> = {},
  ) => new ApiProblem({ status, code: `code_${status}`, title: `Title ${status}`, ...extra });

  it("explains an unreachable server without a code", () => {
    expect(describeError(new NetworkError())).toMatchObject({
      title: "Studio cannot reach the server",
      code: undefined,
    });
  });

  it("explains rate limits with the waiting time", () => {
    expect(describeError(problem(429, { retryAfterSeconds: 1 })).description).toBe(
      "Try again in 1 second.",
    );
    expect(describeError(problem(429, { retryAfterSeconds: 300 })).description).toBe(
      "Try again in 5 minutes.",
    );
    expect(describeError(problem(429)).description).toBe("Wait a moment, then try again.");
  });

  it("maps authentication, permission and server errors and keeps the code", () => {
    expect(describeError(problem(401))).toMatchObject({
      title: "Please sign in again",
      code: "code_401",
    });
    expect(describeError(problem(403)).title).toBe("Not allowed");
    expect(describeError(problem(500)).title).toBe("The server ran into a problem");
  });

  it("explains HTTPS and cross-site refusals whatever their status", () => {
    expect(describeError(problem(400, { code: "https_required" }))).toMatchObject({
      title: "A secure connection is needed",
      code: "https_required",
    });
    expect(describeError(problem(403, { code: "csrf_failed" })).title).toBe(
      "The request was blocked",
    );
  });

  it("uses Core's detail for other problems", () => {
    expect(describeError(problem(409, { detail: "The name is taken." })).description).toBe(
      "The name is taken.",
    );
  });

  it("has a generic message for unexpected errors", () => {
    expect(describeError(new Error("boom")).title).toBe("Something went wrong");
  });
});
