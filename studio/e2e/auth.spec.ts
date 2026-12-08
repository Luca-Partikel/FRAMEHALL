import { type Page, type TestInfo } from "@playwright/test";

import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

const OVERVIEW = { level: 1, name: "Living room" } as const;

/** Opens the account menu wherever the layout puts it. */
async function openAccountMenu(page: Page, testInfo: TestInfo, profile = "Anna") {
  // The sidebar shows the profile, username and role; the rail and top bar only an avatar.
  const name =
    testInfo.project.name === "desktop" ? `${profile} anna · Owner` : `Account: ${profile}`;
  await page.getByRole("button", { name, exact: true }).click();
  return page.getByRole("menu", { name });
}

test.describe("first-run setup", () => {
  test.use({ coreOptions: { setupRequired: true } });

  test("creates the administrator and opens Studio", async ({ page, core }) => {
    await page.goto("/");
    await expect(
      page.getByRole("heading", { level: 1, name: "Set up your server." }),
    ).toBeVisible();
    await expect(page).toHaveURL(/\/setup$/);
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await page.getByLabel("Setup token").fill(core.setupToken);
    await page.getByRole("button", { name: "Continue" }).click();

    await expect(
      page.getByRole("heading", { level: 1, name: "Create the administrator." }),
    ).toBeVisible();
    await page.getByLabel("Username").fill("anna");
    await page.getByLabel("Your name").fill("Anna Weber");
    await page.getByLabel("Password", { exact: true }).fill("quiet lantern harbour");
    await page.getByLabel("Repeat the password").fill("quiet lantern harbour");
    await expectNoAxeViolations(page);
    await page.getByRole("button", { name: "Create account and sign in" }).click();

    await expect(page.getByRole("heading", { level: 1, name: "Name your server." })).toBeVisible();
    await expect(page.getByLabel("Server name")).toHaveValue("Living room");
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
    await page.getByLabel("Server name").fill("Anna's cinema");
    await page.getByRole("button", { name: "Finish setup" }).click();

    await expect(page.getByRole("heading", { level: 1, name: "Anna's cinema" })).toBeVisible();
    expect(core.currentUser?.username).toBe("anna");
    expect(core.settings.values.server_name).toBe("Anna's cinema");
  });
});

test.describe("sign-in", () => {
  test.use({ coreOptions: { signedIn: false } });

  test("signs in, returns to the page asked for and signs out", async ({
    page,
    core,
  }, testInfo) => {
    await page.goto("/design-system");
    await expect(page.getByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    await expect(page).toHaveTitle("Sign in · FRAMEHALL Studio");
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await page.getByLabel("Username").fill("anna");
    await page.getByLabel("Password", { exact: true }).fill("wrong");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("alert")).toHaveText("The username or password is not correct.");

    await page.getByLabel("Password", { exact: true }).fill("a-long-test-passphrase");
    await page.getByRole("button", { name: "Show password" }).click();
    await expect(page.getByLabel("Password", { exact: true })).toHaveAttribute("type", "text");
    await page.getByLabel("Password", { exact: true }).press("Enter");

    await expect(page.getByRole("heading", { level: 1, name: "Design system" })).toBeVisible();

    const menu = await openAccountMenu(page, testInfo);
    await menu.getByRole("menuitem", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    await expect(page.getByRole("status").filter({ hasText: "You are signed out." })).toBeVisible();
    expect(core.session).toBeNull();
  });

  test("ends the session at the server after the access cookie has expired", async ({
    page,
    core,
  }, testInfo) => {
    await page.goto("/");
    await page.getByLabel("Username").fill("anna");
    await page.getByLabel("Password", { exact: true }).fill("a-long-test-passphrase");
    await page.getByRole("button", { name: "Sign in" }).click();
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    const cookieNames = async () => (await page.context().cookies()).map((c) => c.name);
    expect(await cookieNames()).toContain("framehall_csrf");

    // 15 minutes later the browser has dropped the access cookie; the others live on.
    core.accessExpired = true;
    const menu = await openAccountMenu(page, testInfo);
    await menu.getByRole("menuitem", { name: "Sign out" }).click();

    await expect(page.getByRole("status").filter({ hasText: "You are signed out." })).toBeVisible();
    expect(core.session).toBeNull();
    expect(core.requests.filter((r) => r.startsWith("POST /api/v1/auth/"))).toEqual([
      "POST /api/v1/auth/login",
      "POST /api/v1/auth/logout",
      "POST /api/v1/auth/refresh",
      "POST /api/v1/auth/logout",
    ]);
    expect(await cookieNames()).not.toContain("framehall_csrf");

    await page.reload();
    await expect(page.getByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    await expect(page).toHaveURL(/\/sign-in$/);
  });

  test("ignores a return address that leads away from Studio", async ({ page }) => {
    // The URL parser drops the tab: without the check, this would resolve to //evil.example.
    await page.goto("/sign-in?next=%2F%09%2Fevil.example");
    await page.getByLabel("Username").fill("anna");
    await page.getByLabel("Password", { exact: true }).fill("a-long-test-passphrase");
    await page.getByRole("button", { name: "Sign in" }).click();

    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    await expect(page).toHaveURL(/\/$/);
  });
});

test.describe("sign-out", () => {
  test("says when the server could not end the session, and signs out again", async ({
    page,
    core,
  }, testInfo) => {
    await page.goto("/");
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    await page.route("**/api/v1/auth/logout", (route) => route.abort("connectionrefused"));

    const menu = await openAccountMenu(page, testInfo);
    await menu.getByRole("menuitem", { name: "Sign out" }).click();

    const alert = page.getByRole("alert");
    await expect(alert).toContainText("Sign-out did not finish.");
    await expect(alert).toContainText("your session may still be active on this device");
    expect(core.session).not.toBeNull();
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await page.unroute("**/api/v1/auth/logout");
    await alert.getByRole("button", { name: "Sign out again" }).click();
    await expect(page.getByRole("status").filter({ hasText: "You are signed out." })).toBeVisible();
    await expect(alert).toBeHidden();
    expect(core.session).toBeNull();
  });
});

test.describe("profiles", () => {
  test.use({ coreOptions: { profileSelected: false } });

  test("asks who is watching and opens a PIN-protected profile", async ({ page, core }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    const kids = core.makeProfile("Kids", { pin: "2468", isChild: true });
    core.profilesOf(anna).push(kids);

    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Who is watching?" })).toBeVisible();
    // Contrast checks need the profiles at rest, not mid-flight.
    await expect(page.locator("[data-motion]")).toHaveAttribute("data-motion", "idle");
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await page.getByRole("button", { name: /Kids/ }).click();
    const dialog = page.getByRole("form", { name: "Enter the PIN for Kids" });
    const pinField = dialog.getByRole("textbox", { name: "PIN" });
    await expect(pinField).toBeFocused();
    // Four slots and no button: the fourth digit starts the check.
    await expect(dialog.locator("[data-slot]")).toHaveCount(4);
    await expect(dialog.getByRole("button", { name: "Open profile" })).toHaveCount(0);
    await page.keyboard.type("135");
    await expect(dialog.locator('[data-slot="filled"]')).toHaveCount(3);
    await page.keyboard.type("7");
    await expect(dialog.getByText("That PIN is not correct. Try again.")).toBeVisible();
    await expect(pinField).toHaveValue("");
    await expect(pinField).toBeFocused();
    await expectNoAxeViolations(page);

    await pinField.fill("2468");
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.activeProfile).toBe(kids.id);
  });

  test("waits out a PIN rate limit before the next try", async ({ page, core }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    const kids = core.makeProfile("Kids", { pin: "2468", isChild: true });
    core.profilesOf(anna).push(kids);
    core.pinAttemptsBeforeRateLimit = 1;

    await page.goto("/");
    await page.getByRole("button", { name: /Kids/ }).click();
    const dialog = page.getByRole("form", { name: "Enter the PIN for Kids" });
    const pinField = dialog.getByRole("textbox", { name: "PIN" });
    for (const pin of ["1357", "9753"]) {
      await pinField.fill(pin);
      await expect(pinField).toHaveValue("");
    }

    await expect(dialog.getByRole("alert")).toContainText("Too many attempts");
    await expect(pinField).not.toBeEditable();
    await expect(pinField).toBeFocused();
    await expectNoAxeViolations(page);
    await page.keyboard.type("2468");
    await page.keyboard.press("Enter");
    expect(core.requests.filter((r) => r.endsWith("/select"))).toHaveLength(2);
    expect(kids.locked).toBe(false);
  });

  test("switches profiles through the account menu", async ({ page, core }, testInfo) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    const own = core.profilesOf(anna)[0];
    core.profilesOf(anna).push(core.makeProfile("Jonas"));

    await page.goto("/");
    await page.getByRole("button", { name: /Jonas/ }).click();
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();

    const menu = await openAccountMenu(page, testInfo, "Jonas");
    await menu.getByRole("menuitem", { name: "Switch profile" }).click();
    await expect(page.getByRole("button", { name: "Jonas, current profile" })).toBeFocused();
    await page.getByRole("button", { name: /Anna/ }).click();
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.activeProfile).toBe(own?.id);
  });
});
