import { describe, expect, it, vi } from "vitest";

import { ApiProblem, NetworkError } from "./problem";
import type * as QueryClientModule from "./query-client";

// The test setup replaces createQueryClient with a no-retry client; test the real one here.
const { createQueryClient, shouldRetry } =
  await vi.importActual<typeof QueryClientModule>("./query-client");

const problem = (status: number) => new ApiProblem({ status, code: "x", title: "x" });

describe("retry policy", () => {
  it("retries lost connections and server errors at most twice", () => {
    expect(shouldRetry(0, new NetworkError())).toBe(true);
    expect(shouldRetry(1, problem(503))).toBe(true);
    expect(shouldRetry(0, problem(408))).toBe(true);
    expect(shouldRetry(2, new NetworkError())).toBe(false);
  });

  it("never retries client errors, rate limits or unknown errors", () => {
    for (const status of [400, 401, 403, 404, 409, 422, 429, 501]) {
      expect(shouldRetry(0, problem(status)), `status ${status}`).toBe(false);
    }
    expect(shouldRetry(0, new Error("bug"))).toBe(false);
  });

  it("is the default for queries; mutations are not retried", () => {
    const client = createQueryClient();
    expect(client.getDefaultOptions().queries?.retry).toBe(shouldRetry);
    expect(client.getDefaultOptions().mutations?.retry).toBe(false);
  });
});
