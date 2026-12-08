import "@testing-library/jest-dom/vitest";

import { QueryClient } from "@tanstack/react-query";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

import type * as QueryClientModule from "../api/query-client";
import { clearCookies, installFakeCore } from "./core-mock";
import { installMatchMedia, setViewport } from "./media";

installMatchMedia();
// jsdom has no layout; scroll restoration after navigation is a no-op in tests.
window.scrollTo = () => undefined;

// Queries fail fast in tests; the retry policy itself is tested in query-client.test.ts.
vi.mock("../api/query-client", async (importOriginal) => {
  const actual = await importOriginal<typeof QueryClientModule>();
  return {
    ...actual,
    createQueryClient: () =>
      new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      }),
  };
});

beforeEach(() => {
  setViewport("desktop");
  // No test talks to a real server: a fake Core answers, signed in with an active profile.
  installFakeCore();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  clearCookies();
});
