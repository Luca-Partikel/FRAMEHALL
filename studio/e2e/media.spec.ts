import { type Locator, type Page, type TestInfo } from "@playwright/test";

import { candidate, subscriptionItem } from "../src/test/fake-media";
import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

/** Opens a page from the main navigation, wherever the layout puts it. */
async function openFromNavigation(page: Page, testInfo: TestInfo, name: string) {
  if (testInfo.project.name === "phone") {
    await page.getByRole("button", { name: "Open navigation" }).click();
    await page.getByRole("dialog", { name: "Navigation" }).getByRole("link", { name }).click();
    await expect(page.getByRole("dialog", { name: "Navigation" })).toHaveCount(0);
    return;
  }
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name }).click();
}

async function expectPageFits(page: Page) {
  await expectNoAxeViolations(page);
  await expectNoHorizontalOverflow(page);
}

/** Picks an option of a Select: a button named by its value and then its label. */
async function choose(page: Page, scope: Locator, label: string, option: string) {
  await scope.getByRole("button", { name: new RegExp(`${label}$`) }).click();
  await page.getByRole("option", { name: option }).click();
}

test.describe("libraries", () => {
  test("adds a library with the folder picker and scans it", async ({ page, core }, testInfo) => {
    await page.goto("/");
    await openFromNavigation(page, testInfo, "Libraries");
    await expect(page.getByRole("heading", { level: 1, name: "Libraries" })).toBeVisible();
    await expect(page).toHaveTitle("Libraries · FRAMEHALL Studio");
    await expect(page.getByText("No libraries yet")).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Add library" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a library" });
    await dialog.getByLabel("Name").fill("Filme");
    await dialog.locator("label").filter({ hasText: "Series" }).click();
    await expect(dialog.getByRole("radio", { name: /^Series/ })).toBeChecked();
    await dialog.locator("label").filter({ hasText: "Films" }).click();
    await choose(page, dialog, "Language for details", "German");
    await expectPageFits(page);

    await dialog.getByRole("button", { name: "Add folder" }).click();
    const picker = page.getByRole("dialog", { name: "Choose a folder" });
    await picker.getByRole("button", { name: /\/srv\/framehall\/media/ }).click();
    await picker.getByRole("button", { name: /^Filme/ }).click();
    await expect(picker.getByRole("button", { name: /^Klassiker/ })).toBeVisible();
    await expectPageFits(page);
    await picker.getByRole("button", { name: "Choose Filme" }).click();
    await expect(dialog.getByText("/srv/framehall/media/Filme")).toBeVisible();
    await dialog.getByRole("button", { name: "Add library" }).click();

    await expect(page.getByRole("heading", { level: 1, name: "Filme" })).toBeVisible();
    const library = core.media.libraries.find((l) => l.name === "Filme");
    expect(library).toMatchObject({ language: "de", roots: ["/srv/framehall/media/Filme"] });
    await expect(page.getByText(/^Waiting to scan\./)).toBeVisible();
    core.media.finishScan(library?.id ?? "", { items: 3 });
    await expect(page.getByText(/^Last scanned/)).toBeVisible();
    await expect(page.getByText("Films · 3 films")).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Edit library" }).click();
    const edit = page.getByRole("dialog", { name: "Edit Filme" });
    await expect(edit.getByText("/srv/framehall/media/Filme")).toBeVisible();
    await expectPageFits(page);
    await edit.getByRole("button", { name: "Cancel" }).click();

    await page.getByRole("link", { name: "All libraries" }).click();
    await expect(page.getByRole("link", { name: /Filme.*Films · 3 films/ })).toBeVisible();
    await expectPageFits(page);
  });
});

test.describe("library folders", () => {
  test("removes the entries of an empty folder", async ({ page, core }) => {
    const library = core.media.addLibrary({
      name: "Filme",
      roots: ["/srv/framehall/media/Filme"],
      itemCount: 3,
      rootProblems: [{ path: "/srv/framehall/media/Filme", problem: "empty", items: 3 }],
    });
    await page.goto(`/libraries/${library.id}`);
    const folders = page.getByRole("region", { name: "Folders" });
    await expect(folders.getByText("Folder is empty, entries kept")).toBeVisible();
    await expectPageFits(page);

    await folders
      .getByRole("button", { name: "Remove the entries of /srv/framehall/media/Filme" })
      .click();
    const confirm = page.getByRole("alertdialog", { name: "Remove the entries of this folder?" });
    await expect(confirm.getByText(/^3 entries leave FRAMEHALL/)).toBeVisible();
    await expectPageFits(page);
    await confirm.getByRole("button", { name: "Remove entries" }).click();
    await expect(page.getByText("Scanning Filme to remove the entries")).toBeVisible();
    core.media.finishScan(library.id);
    await expect(folders.getByText("Folder is empty, entries kept")).toHaveCount(0);
    await expect(page.getByText("Films · 0 films")).toBeVisible();
  });
});

test.describe("matching titles", () => {
  test("confirms a match, and searches for another title", async ({ page, core }) => {
    const library = core.media.addLibrary({ name: "Filme", roots: ["/srv/framehall/media/Filme"] });
    core.media.addTitle({
      libraryId: library.id,
      title: "Matrix",
      year: 1999,
      metadataState: "needs_confirmation",
      candidates: [
        candidate("The Matrix", "603", {
          year: 1999,
          score: 0.71,
          original_title: "The Matrix",
          overview: "A hacker learns what the world really is, and joins the fight against it.",
        }),
        candidate("The Matrix Reloaded", "604", { year: 2003, score: 0.52 }),
      ],
    });
    core.media.addTitle({ libraryId: library.id, title: "boot.1981.dc" });
    core.media.searchResults = [candidate("Das Boot", "387", { year: 1981, score: 0.93 })];
    await page.goto(`/libraries/${library.id}`);

    const section = page.getByRole("region", { name: "Titles to check" });
    await expect(section.getByRole("heading", { name: "Matrix (1999)" })).toBeVisible();
    await expectPageFits(page);

    await section.getByRole("button", { name: "Check match for Matrix (1999)" }).click();
    const dialog = page.getByRole("dialog", { name: "Match Matrix" });
    await expect(dialog.getByRole("radio", { name: /^The Matrix \(1999\)/ })).toBeChecked();
    await expectPageFits(page);
    await dialog.getByRole("button", { name: "Use this entry" }).click();
    await expect(page.getByText("Matrix is matched")).toBeVisible();
    await expect(section.getByRole("heading", { name: "Matrix (1999)" })).toHaveCount(0);

    await section.getByRole("button", { name: "Check match for boot.1981.dc" }).click();
    const search = page.getByRole("dialog", { name: "Match boot.1981.dc" });
    await search.getByLabel("Title", { exact: true }).fill("Das Boot");
    await search.getByLabel("Year (optional)").fill("1981");
    await search.getByRole("button", { name: "Search", exact: true }).click();
    await expect(search.getByRole("radio", { name: /^Das Boot \(1981\)/ })).toBeChecked();
    await expectPageFits(page);
    await search.getByRole("button", { name: "Use this entry" }).click();
    await expect(page.getByText("boot.1981.dc is matched")).toBeVisible();
    await expect(section.getByText("Every film and series is matched.")).toBeVisible();
  });
});

test.describe("sources", () => {
  test("finds a YouTube video and downloads it with a rights basis", async ({
    page,
    core,
  }, testInfo) => {
    core.media.provider("youtube").enabled = true;
    core.media.addLibrary({
      name: "YouTube",
      kind: "videos",
      roots: ["/srv/framehall/media/YouTube"],
    });
    await page.goto("/");
    await openFromNavigation(page, testInfo, "Sources");
    await expect(page.getByRole("heading", { level: 1, name: "Sources" })).toBeVisible();
    await expect(page).toHaveTitle("Find media · FRAMEHALL Studio");
    await expectPageFits(page);

    await page
      .getByRole("textbox", { name: "Link" })
      .fill("https://www.youtube.com/watch?v=cabin1");
    await page.getByRole("button", { name: "Look up" }).click();
    await expect(page.getByRole("heading", { name: "Building a cabin, part 1" })).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Download Building a cabin, part 1" }).click();
    const dialog = page.getByRole("dialog", { name: "Download" });
    await dialog.locator("label").filter({ hasText: "I hold the rights" }).click();
    await expectPageFits(page);
    await dialog.getByRole("button", { name: "Start download" }).click();
    await expect(page.getByText("Downloading Building a cabin, part 1")).toBeVisible();

    const download = core.media.downloads[0];
    if (!download) throw new Error("no download");
    core.media.progress(download.id, 300_000_000, 900_000_000);
    await page.getByRole("link", { name: "Downloads" }).click();
    await expect(
      page.getByRole("progressbar", { name: "Building a cabin, part 1" }),
    ).toHaveAttribute("aria-valuetext", "300 MB of 900 MB");
    await expectPageFits(page);
    core.media.finishDownload(download.id);
    await expect(page.getByText("Saved as Building a cabin, part 1.mp4")).toBeVisible();
  });

  test("confirms private copies and downloads a programme", async ({ page, core }) => {
    await page.goto("/sources");
    await page.getByLabel("Search MediathekView").fill("Tatort");
    await page.getByRole("button", { name: "Search" }).click();
    await expect(
      page.getByText("Private copies are not confirmed for this server yet."),
    ).toBeVisible();
    await page.getByRole("link", { name: "Open providers" }).click();

    await expect(page.getByRole("region", { name: "YouTube" })).toBeVisible();
    await expectPageFits(page);
    const copies = page.getByRole("region", { name: "Private copies" });
    await copies.getByLabel("Server's country").fill("DE");
    await copies.getByRole("button", { name: "Save country" }).click();
    await expect(page.getByText("Country saved")).toBeVisible();
    await copies.getByRole("button", { name: "Confirm private use" }).click();
    const confirm = page.getByRole("alertdialog", { name: "Confirm private use?" });
    await expectPageFits(page);
    await confirm.getByRole("button", { name: "Confirm" }).click();
    await expect(copies.getByText(/^Confirmed by anna on .* for Germany\.$/)).toBeVisible();
    expect(core.media.provider("mediathekview").confirmedBy).toBe("anna");

    const mediathek = page.getByRole("region", { name: "MediathekView" });
    await mediathek.getByRole("button", { name: "Settings for MediathekView" }).click();
    const settings = page.getByRole("dialog", { name: "Settings for MediathekView" });
    await expect(settings.getByLabel("Update every (hours)")).toHaveValue("6");
    await expectPageFits(page);
    await settings.getByRole("button", { name: "Cancel" }).click();

    await page.getByRole("link", { name: "Find" }).click();
    await page.getByLabel("Search MediathekView").fill("Tatort");
    await page.getByRole("button", { name: "Search" }).click();
    await page.getByRole("button", { name: "Download Tatort: Borowski und der Schatten" }).click();
    await page
      .getByRole("dialog", { name: "Download" })
      .getByRole("button", { name: "Start download" })
      .click();
    await expect(page.getByText("Downloading Tatort: Borowski und der Schatten")).toBeVisible();
  });

  test("adds a subscription and picks its items", async ({ page, core }) => {
    core.media.provider("youtube").enabled = true;
    await page.goto("/sources/subscriptions");
    await expect(page.getByText("No subscriptions yet")).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Add subscription" }).click();
    const dialog = page.getByRole("dialog", { name: "Add a subscription" });
    await choose(page, dialog, "Provider", "YouTube");
    await dialog.getByLabel("Playlist link").fill("https://www.youtube.com/playlist?list=PLcabin");
    await dialog.getByLabel("Name").fill("Cabin");
    await dialog.locator("label").filter({ hasText: "Since a date" }).click();
    await choose(page, dialog, "Since", "Last 3 months");
    await dialog.locator("label").filter({ hasText: "I hold the rights" }).click();
    await expectPageFits(page);
    await dialog.getByRole("button", { name: "Add subscription" }).click();

    await expect(page.getByRole("heading", { level: 2, name: "Cabin" })).toBeVisible();
    const subscription = core.media.subscriptions[0];
    if (!subscription) throw new Error("no subscription");
    expect(subscription).toMatchObject({ importMode: "new", rightsBasis: "rights_holder" });
    subscription.items.push(
      subscriptionItem("Cabin, part 2", { state: "wanted" }),
      subscriptionItem("Cabin, part 3", { state: "seen" }),
    );
    subscription.checking = false;
    subscription.lastCheckedAt = "2026-12-08T09:35:00Z";
    await expect(page.getByRole("heading", { level: 4, name: "Cabin, part 2" })).toBeVisible();
    await expectPageFits(page);

    await page.getByRole("button", { name: "Download Cabin, part 3" }).click();
    await expect(page.getByText("Downloading Cabin, part 3")).toBeVisible();
    await page.getByRole("link", { name: "All subscriptions" }).click();
    await expect(page.getByRole("link", { name: /Cabin/ })).toBeVisible();
    await expectPageFits(page);
  });
});
