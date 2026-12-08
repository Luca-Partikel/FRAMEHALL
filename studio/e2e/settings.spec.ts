import { type Page, type TestInfo } from "@playwright/test";

import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

/** Opens Settings from the main navigation, wherever the layout puts it. */
async function openSettings(page: Page, testInfo: TestInfo) {
  if (testInfo.project.name === "phone") {
    await page.getByRole("button", { name: "Open navigation" }).click();
    await page
      .getByRole("dialog", { name: "Navigation" })
      .getByRole("link", { name: "Settings" })
      .click();
    return;
  }
  await page
    .getByRole("navigation", { name: "Main" })
    .getByRole("link", { name: "Settings" })
    .click();
}

test.describe("server settings", () => {
  test("names the server and chooses who can download", async ({ page, core }, testInfo) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    await openSettings(page, testInfo);

    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
    await expect(page).toHaveTitle("Settings · FRAMEHALL Studio");
    const name = page.getByLabel("Server name");
    await expect(name).toHaveValue("Living room");
    await expect(page.getByRole("button", { name: "Save changes" })).toBeDisabled();
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    await name.fill("Den");
    // The input is visually hidden behind its drawn box: press the label, as people do.
    await page.locator("label").filter({ hasText: "Child account" }).click();
    await expect(page.getByRole("checkbox", { name: "Child account" })).not.toBeChecked();
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("Settings saved")).toBeVisible();
    expect(core.settings.values).toEqual({
      server_name: "Den",
      download_roles: ["superadmin", "admin", "user"],
    });
    await expect(
      page.getByRole("button", { name: "Use the configured name: Living room" }),
    ).toBeVisible();
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    // Someone else changes the settings before the next save.
    core.changeSettingsElsewhere({ server_name: "Attic" });
    await page.getByLabel("Server name").fill("Cellar");
    await page.getByRole("button", { name: "Save changes" }).click();
    await expect(page.getByText("Someone else changed these settings")).toBeVisible();
    await expect(page.getByLabel("Server name")).toHaveValue("Attic");
    await expectNoAxeViolations(page);
  });
});

test.describe("members", () => {
  test.use({ coreOptions: { signedIn: false } });

  test("do not get the settings", async ({ page, core }) => {
    const ben = core.addUser({ username: "ben", password: "a-long-test-passphrase" });
    const profile = core.makeProfile("Ben");
    core.profilesOf(ben).push(profile);
    core.signIn(ben);
    core.activeProfile = profile.id;

    await page.goto("/settings");
    await expect(
      page.getByRole("heading", { name: "Only administrators can open this page" }),
    ).toBeVisible();
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
    expect(core.requests).not.toContain("GET /api/v1/settings");
  });
});
