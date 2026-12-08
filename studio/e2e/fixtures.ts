import { test as base, type Page } from "@playwright/test";

export { expect } from "@playwright/test";

export const systemInfo = {
  product: "FRAMEHALL",
  version: "0.1.0",
  api_version: "v1",
  server_name: "Living room",
};

type CheckStatus = { status: "ok" } | { status: "error"; detail?: string };

const allOk: Record<string, CheckStatus> = {
  database: { status: "ok" },
  redis: { status: "ok" },
  migrations: { status: "ok" },
};

/**
 * A stand-in for FRAMEHALL Core's public endpoints, served through Playwright request
 * interception so browser tests do not need a running server. Change `state` (or the
 * failing checks) at any time; the next request sees the new answer.
 */
export class FakeCore {
  state: "healthy" | "not_ready" | "unreachable" = "healthy";
  failingChecks: Record<string, CheckStatus> = {};

  async install(page: Page) {
    await page.route("**/api/v1/system/info", (route) =>
      this.state === "unreachable"
        ? route.abort("connectionrefused")
        : route.fulfill({ json: systemInfo }),
    );
    await page.route("**/health/ready", (route) => {
      if (this.state === "unreachable") return route.abort("connectionrefused");
      const ready = this.state === "healthy";
      return route.fulfill({
        status: ready ? 200 : 503,
        json: {
          status: ready ? "ready" : "not_ready",
          checks: ready ? allOk : { ...allOk, ...this.failingChecks },
        },
      });
    });
  }
}

/** Every test starts with a healthy Core; `core` lets a test change that. */
export const test = base.extend<{ core: FakeCore }>({
  core: [
    async ({ page }, use) => {
      const core = new FakeCore();
      await core.install(page);
      await use(core);
    },
    { auto: true },
  ],
});
