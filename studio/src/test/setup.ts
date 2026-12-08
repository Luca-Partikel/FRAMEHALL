import "@testing-library/jest-dom/vitest";

import { QueryClient } from "@tanstack/react-query";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

import type * as QueryClientModule from "../api/query-client";
import { endIntro } from "../brand/start";
import { i18n } from "../i18n";
import { resetLanguageChoice } from "../i18n/languages";
import { clearCookies, installFakeCore } from "./core-mock";
import { installMatchMedia, setReducedMotion, setViewport } from "./media";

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
        defaultOptions: { queries: { retry: false }, mutations: { retry: false, gcTime: 0 } },
      }),
  };
});

beforeEach(() => {
  setViewport("desktop");
  setReducedMotion(false);
  // The intro and start sound are on for real users; tests that cover them turn them on.
  window.localStorage.clear();
  window.localStorage.setItem("framehall.start-intro", "off");
  window.localStorage.setItem("framehall.start-sound", "off");
  // Tests read English unless they choose another language.
  resetLanguageChoice();
  void i18n.changeLanguage("en");
  // No test talks to a real server: a fake Core answers, signed in with an active profile.
  installFakeCore();
});

afterEach(() => {
  endIntro();
  cleanup();
  vi.unstubAllGlobals();
  clearCookies();
});
