import { type Page, type TestInfo } from "@playwright/test";

import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, type FakeCore, test } from "./fixtures";

/** Opens a page from the main navigation, wherever the layout puts it. */
async function openFromNavigation(page: Page, testInfo: TestInfo, name: string) {
  if (testInfo.project.name === "phone") {
    await page.getByRole("button", { name: "Open navigation" }).click();
    await page.getByRole("dialog", { name: "Navigation" }).getByRole("link", { name }).click();
    // The sheet fades out after the choice; checks run once it is gone.
    await expect(page.getByRole("dialog", { name: "Navigation" })).toHaveCount(0);
    return;
  }
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name }).click();
}

async function expectPageFits(page: Page) {
  await expectNoAxeViolations(page);
  await expectNoHorizontalOverflow(page);
}

function annaOf(core: FakeCore) {
  const anna = core.users[0];
  if (!anna) throw new Error("fake Core has no user");
  return anna;
}

/** Enough of a JPEG for Core's type check; the picture Core sends back is a real one. */
const JPEG_START = Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46]);

test.describe("profiles", () => {
  test("adds a kids profile, sets a picture and a PIN", async ({ page, core }, testInfo) => {
    const anna = annaOf(core);
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    await openFromNavigation(page, testInfo, "Profiles");
    await expect(page.getByRole("heading", { level: 1, name: "Profiles" })).toBeVisible();
    await expect(page).toHaveTitle("Profiles · FRAMEHALL Studio");
    await expect(page.getByText("Current profile")).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Add profile" }).click();
    const add = page.getByRole("dialog", { name: "Add a profile" });
    await add.getByLabel("Name").fill("Kids");
    // Switches and radios hide their inputs behind drawn controls: press the labels.
    await add.locator("label").filter({ hasText: "Kids profile" }).click();
    await add.locator("label").filter({ hasText: "Up to 6" }).click();
    await expect(add.getByRole("radio", { name: "Up to 6" })).toBeChecked();
    await expectPageFits(page);
    await add.getByRole("button", { name: "Add profile" }).click();
    await expect(page.getByText("Kids profile · Up to 6")).toBeVisible();
    expect(core.profilesOf(anna).find((p) => p.displayName === "Kids")).toMatchObject({
      isChild: true,
      maxAgeRating: 6,
    });

    await page.getByRole("button", { name: "Options for Anna" }).click();
    await page.getByRole("menuitem", { name: "Profile picture" }).click();
    const picture = page.getByRole("dialog", { name: "Picture for Anna" });
    const chooser = page.waitForEvent("filechooser");
    await picture.getByRole("button", { name: "Choose a picture" }).click();
    await (
      await chooser
    ).setFiles({ name: "anna.jpg", mimeType: "image/jpeg", buffer: JPEG_START });
    await expect(page.getByText("New picture for Anna")).toBeVisible();
    await expect(picture.getByRole("button", { name: "Remove picture" })).toBeVisible();
    expect(core.profilesOf(anna)[0]?.avatarVersion).toBe(1);
    await expectPageFits(page);
    await picture.getByRole("button", { name: "Close", exact: true }).first().click();

    // The password was entered a while ago: Core asks for it again before the PIN.
    core.recentPassword = false;
    await page.getByRole("button", { name: "Options for Kids" }).click();
    await page.getByRole("menuitem", { name: "Set a PIN" }).click();
    const pin = page.getByRole("dialog", { name: "PIN for Kids" });
    await expect(pin.getByRole("textbox", { name: "New PIN" })).toBeFocused();
    await page.keyboard.type("2468");
    const confirm = page.getByRole("dialog", { name: "Confirm it's you" });
    await expect(confirm.getByLabel("Your account password")).toBeFocused();
    await expectPageFits(page);
    await confirm.getByLabel("Your account password").fill("a-long-test-passphrase");
    await confirm.getByRole("button", { name: "Confirm" }).click();
    await expect(page.getByText("PIN for Kids saved")).toBeVisible();
    expect(core.profilesOf(anna).find((p) => p.displayName === "Kids")?.pin).toBe("2468");
  });
});

test.describe("signed-in devices", () => {
  test("signs out another device", async ({ page, core }, testInfo) => {
    core.addSession(annaOf(core), { deviceName: "Living room TV" });
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    await openFromNavigation(page, testInfo, "Devices");
    await expect(page.getByRole("heading", { level: 1, name: "Signed-in devices" })).toBeVisible();
    await expect(page.getByText("This device")).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Sign out Living room TV" }).click();
    await expect(page.getByText("Living room TV is signed out")).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign out Living room TV" })).toHaveCount(0);
    expect(core.sessions).toEqual([]);
  });
});

test.describe("users", () => {
  test("adds a member and makes it a child account", async ({ page, core }, testInfo) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    await openFromNavigation(page, testInfo, "Users");
    await expect(page.getByRole("heading", { level: 1, name: "Users" })).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Add user" }).click();
    const add = page.getByRole("dialog", { name: "Add a user" });
    await add.getByLabel("Username").fill("ben");
    await add.getByLabel("Temporary password").fill("paper boats drift");
    await expectPageFits(page);
    await add.getByRole("button", { name: "Add user" }).click();
    await expect(page.getByText("ben added")).toBeVisible();

    await page.getByRole("link", { name: /^ben/ }).click();
    await expect(page.getByRole("heading", { level: 1, name: "ben" })).toBeVisible();
    await expect(page.getByRole("heading", { level: 2, name: "Profiles" })).toBeVisible();
    await expectPageFits(page);
    await page
      .locator("label")
      .filter({ hasText: /^Child account/ })
      .click();
    await page.getByRole("button", { name: "Change role" }).click();
    await expect(page.getByText("ben is now Child account")).toBeVisible();
    expect(core.users.find((u) => u.username === "ben")?.role).toBe("child");
    await expectPageFits(page);
  });
});

test.describe("members", () => {
  test.use({ coreOptions: { signedIn: false } });

  test("manage their own profiles and devices, not users", async ({ page, core }, testInfo) => {
    const ben = core.addUser({ username: "ben", password: "a-long-test-passphrase" });
    const profile = core.makeProfile("Ben");
    core.profilesOf(ben).push(profile);
    core.signIn(ben);
    core.activeProfile = profile.id;

    await page.goto("/users");
    await expect(
      page.getByRole("heading", { name: "Only administrators can open this page" }),
    ).toBeVisible();
    await expectPageFits(page);
    expect(core.requests).not.toContain("GET /api/v1/users");

    await openFromNavigation(page, testInfo, "Profiles");
    await expect(page.getByRole("heading", { level: 1, name: "Profiles" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Options for Ben" })).toBeVisible();
    await expectPageFits(page);
  });
});
