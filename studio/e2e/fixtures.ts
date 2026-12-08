import { test as base, type Page } from "@playwright/test";

import { FakeCore, type FakeCoreOptions } from "../src/test/fake-core";

export { expect } from "@playwright/test";
export { FakeCore };

/**
 * Answers Studio's requests to Core from the fake Core (src/test/fake-core.ts), through
 * Playwright request interception, so browser tests need no running server.
 */
export async function serveFakeCore(page: Page, core: FakeCore) {
  await page.route(/\/(api|health)\//, async (route) => {
    const request = route.request();
    // Bytes, not text: profile pictures are uploaded as raw image bodies.
    const body = request.postDataBuffer();
    let response: Response;
    try {
      response = await core.handle(
        new Request(request.url(), {
          method: request.method(),
          headers: request.headers(),
          ...(body !== null && { body: new Uint8Array(body) }),
        }),
      );
    } catch {
      await route.abort("connectionrefused");
      return;
    }
    await route.fulfill({
      status: response.status,
      headers: Object.fromEntries(response.headers),
      body: Buffer.from(await response.arrayBuffer()),
    });
  });
}

/**
 * Every test starts with a healthy Core, signed in as "anna" with an active profile.
 * Tests that need another start set `coreOptions` with `test.use`, or change `core`.
 */
export const test = base.extend<{ coreOptions: FakeCoreOptions; core: FakeCore }>({
  coreOptions: [{}, { option: true }],
  core: [
    async ({ page, coreOptions }, use) => {
      // The intro and start sound are on for real users; e2e/intro.spec.ts turns them on.
      await page.addInitScript(() => {
        for (const key of ["framehall.start-intro", "framehall.start-sound"]) {
          if (window.localStorage.getItem(key) === null) window.localStorage.setItem(key, "off");
        }
      });
      const core = new FakeCore(coreOptions);
      await serveFakeCore(page, core);
      await use(core);
    },
    { auto: true },
  ],
});
