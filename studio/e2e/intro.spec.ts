import { type Page } from "@playwright/test";

import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

/** Turns the intro and the start sound on, and counts how often a sound starts playing. */
async function turnStartOn(page: Page) {
  await page.addInitScript(() => {
    window.localStorage.setItem("framehall.start-intro", "on");
    window.localStorage.setItem("framehall.start-sound", "on");
    const counted = window as unknown as { soundsStarted: number };
    counted.soundsStarted = 0;
    const proto = AudioBufferSourceNode.prototype;
    const start = Reflect.get(proto, "start") as (...args: unknown[]) => void;
    proto.start = function (this: AudioBufferSourceNode, ...args: unknown[]) {
      counted.soundsStarted += 1;
      start.apply(this, args);
    };
  });
}

async function signIn(page: Page) {
  await page.goto("/");
  await page.getByRole("textbox", { name: "Username" }).fill("anna");
  const password = page.getByLabel("Password", { exact: true });
  await password.fill("a-long-test-passphrase");
  // Enter is a user gesture too, so the start sound may play.
  await password.press("Enter");
}

const soundsStarted = (page: Page) =>
  page.evaluate(() => (window as unknown as { soundsStarted: number }).soundsStarted);

test.describe("intro after sign-in", () => {
  test.use({ coreOptions: { signedIn: false } });

  test("shows the hall on the sign-in page without accessibility violations or overflow", async ({
    page,
  }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    await expect
      .poll(() =>
        page
          .locator("picture img")
          .first()
          .evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0),
      )
      .toBe(true);
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
  });

  test("plays the intro into the profile hall, and the only profile opens by itself", async ({
    page,
    core,
  }) => {
    await turnStartOn(page);
    await signIn(page);

    const skip = page.getByRole("button", { name: "Skip intro" });
    await expect(skip).toBeFocused();
    await expect(page).toHaveURL(/\/profiles/);
    await expect
      .poll(() => page.locator("video").evaluate((video: HTMLVideoElement) => video.currentTime))
      .toBeGreaterThan(0.5);
    expect(await soundsStarted(page)).toBe(1);
    await expectNoAxeViolations(page);

    // About 3.9 s of video, the lockup, the corners onto the doorway, then the door opens.
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible({
      timeout: 12_000,
    });
    expect(core.requests.filter((r) => r.endsWith("/select"))).toHaveLength(1);
    expect(await soundsStarted(page)).toBe(1);
  });

  test("plays into the profiles; the frame follows the arrow keys and opens a door", async ({
    page,
    core,
  }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    core.profilesOf(anna).push(core.makeProfile("Kids", { pin: "2468", isChild: true }));
    core.profilesOf(anna).push(core.makeProfile("Ben"));
    await turnStartOn(page);
    await signIn(page);

    await expect(page.getByRole("button", { name: "Anna", exact: true })).toBeFocused({
      timeout: 12_000,
    });
    await expect(page.getByRole("button", { name: "Skip intro" })).toHaveCount(0);
    await expect(page.locator("[data-motion]")).toHaveAttribute("data-motion", "idle");
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("button", { name: "Kids, PIN protected" })).toBeFocused();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("button", { name: "Ben" })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    expect(core.activeProfile).toBe(core.profilesOf(anna)[2]?.id);
  });

  test("skips with Escape", async ({ page, core }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    core.profilesOf(anna).push(core.makeProfile("Ben"));
    await turnStartOn(page);
    await signIn(page);

    await expect(page.getByRole("button", { name: "Skip intro" })).toBeFocused();
    const started = Date.now();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Anna", exact: true })).toBeFocused();
    // The profiles leave the doorway 1.15 s after the skip, not after the whole intro.
    expect(Date.now() - started).toBeLessThan(4000);
  });

  test("shows a still image with reduced motion, then the profiles without motion", async ({
    page,
    core,
  }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    core.profilesOf(anna).push(core.makeProfile("Ben"));
    await page.emulateMedia({ reducedMotion: "reduce" });
    await turnStartOn(page);
    await signIn(page);

    await expect(page.getByRole("button", { name: "Skip intro" })).toBeFocused();
    await expect(page.locator("video")).toHaveCount(0);
    await expect(page.locator("img").first()).toBeVisible();
    await expect.poll(() => soundsStarted(page)).toBe(1);

    // The still holds for the length of the intro, then the picker fades in.
    await expect(page.getByRole("button", { name: "Anna", exact: true })).toBeFocused({
      timeout: 8000,
    });
    await expect(page.locator("[data-motion]")).toHaveAttribute("data-motion", "idle");
    await expectNoAxeViolations(page);
    await page.keyboard.press("Enter");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
  });

  test("plays as an overlay when the password must be changed first", async ({ page, core }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    anna.passwordChangeRequired = true;
    await turnStartOn(page);
    await signIn(page);

    const intro = page.getByRole("dialog", { name: "Intro" });
    await expect(intro).toBeVisible();
    await expect(intro.getByRole("button", { name: "Skip intro" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(intro).toBeHidden();
    await expect(page).toHaveURL(/change-password/);
  });

  test("plays nothing when both are off", async ({ page }) => {
    await signIn(page);
    await expect(page).not.toHaveURL(/sign-in/);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    await expect(page.getByRole("dialog", { name: "Intro" })).toHaveCount(0);
  });
});

test("keeps the intro and sound settings in this browser", async ({ page, isMobile }) => {
  await page.goto("/");
  await page.getByRole("heading", { level: 1, name: "Living room" }).waitFor();
  const openMenu = async () => {
    if (isMobile) await page.getByRole("button", { name: "Account: Anna" }).click();
    else await page.getByRole("button", { name: /Anna/ }).first().click();
  };

  await openMenu();
  const intro = page.getByRole("menuitemcheckbox", { name: "Play the intro" });
  await expect(intro).toHaveAttribute("aria-checked", "false");
  await intro.click();
  await expect(intro).toHaveAttribute("aria-checked", "true");
  await expectNoAxeViolations(page);

  await page.reload();
  await page.getByRole("heading", { level: 1, name: "Living room" }).waitFor();
  await openMenu();
  await expect(page.getByRole("menuitemcheckbox", { name: "Play the intro" })).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await expect(
    page.getByRole("menuitemcheckbox", { name: "Play the start sound" }),
  ).toHaveAttribute("aria-checked", "false");
});
