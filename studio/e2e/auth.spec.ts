import { type Page, type TestInfo } from "@playwright/test";

import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

const OVERVIEW = { level: 1, name: "Your Personal Cinema." } as const;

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

    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.currentUser?.username).toBe("anna");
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

    await expect(
      page.getByRole("heading", { level: 1, name: "The FRAMEHALL design language" }),
    ).toBeVisible();

    const menu = await openAccountMenu(page, testInfo);
    await menu.getByRole("menuitem", { name: "Sign out" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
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
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await page.getByRole("button", { name: /Kids/ }).click();
    const dialog = page.getByRole("dialog", { name: "Enter the PIN for Kids" });
    await expect(dialog.getByLabel("PIN")).toBeFocused();
    await dialog.getByLabel("PIN").fill("1357");
    await dialog.getByLabel("PIN").press("Enter");
    await expect(dialog.getByText("That PIN is not correct. Try again.")).toBeVisible();
    await expectNoAxeViolations(page);

    await dialog.getByLabel("PIN").fill("2468");
    await dialog.getByRole("button", { name: "Open profile" }).click();
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.activeProfile).toBe(kids.id);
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
    await expect(page.getByRole("button", { name: /Jonas/ })).toContainText("Current profile");
    await page.getByRole("button", { name: /Anna/ }).click();
    await expect(page.getByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.activeProfile).toBe(own?.id);
  });
});
