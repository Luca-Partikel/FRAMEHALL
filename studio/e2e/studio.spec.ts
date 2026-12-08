import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const FOCUS_COLOUR = "rgb(240, 215, 166)"; // --color-focus

async function expectNoAxeViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
    .analyze();
  const violations = results.violations.map(
    (v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(", ")})`,
  );
  expect(violations).toEqual([]);
}

async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

async function expectVisibleFocusRing(page: Page) {
  // Polls because colours transition briefly when focus arrives.
  await expect
    .poll(() =>
      page.evaluate(() => {
        const el = document.activeElement;
        if (!el || el === document.body) return null;
        const style = getComputedStyle(el);
        return { style: style.outlineStyle, width: style.outlineWidth, color: style.outlineColor };
      }),
    )
    .toEqual({ style: "solid", width: "2px", color: FOCUS_COLOUR });
}

test.describe("overview", () => {
  test("renders in the shell without accessibility violations or overflow", async ({ page }) => {
    await page.goto("/");
    await expect(
      page.getByRole("heading", { level: 1, name: "Your Personal Cinema." }),
    ).toBeVisible();
    await expect(page).toHaveTitle("Overview · FRAMEHALL Studio");
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
  });

  test("shows a visible focus ring for keyboard users", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("heading", { level: 1 }).waitFor();

    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to content" });
    await expect(skip).toBeFocused();
    await expect(skip).toBeInViewport();
    await expectVisibleFocusRing(page);

    await page.keyboard.press("Tab");
    await expectVisibleFocusRing(page);
  });

  test("does not show the focus ring after a mouse click", async ({ page, isMobile }) => {
    test.skip(isMobile, "pointer-only check");
    await page.goto("/");
    await page.getByRole("link", { name: "Open the gallery" }).hover();
    await page.mouse.down();
    const outline = await page.evaluate(
      () => getComputedStyle(document.activeElement ?? document.body).outlineStyle,
    );
    await page.mouse.up();
    expect(outline).toBe("none");
  });
});

test.describe("design-system gallery", () => {
  test("renders every section without accessibility violations or overflow", async ({ page }) => {
    await page.goto("/design-system");
    await expect(
      page.getByRole("heading", { level: 1, name: "The FRAMEHALL design language" }),
    ).toBeVisible();
    for (const section of [
      "Colour",
      "Typography",
      "Buttons",
      "Inputs",
      "Artwork",
      "Dialogs",
      "Navigation",
      "Feedback",
    ]) {
      await expect(page.getByRole("heading", { level: 2, name: section })).toBeAttached();
    }
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
  });

  test("opens and closes a dialog with the keyboard and restores focus", async ({ page }) => {
    await page.goto("/design-system");
    const trigger = page.getByRole("button", { name: "Edit library" });
    await trigger.focus();
    await page.keyboard.press("Enter");

    const dialog = page.getByRole("dialog", { name: "Edit library" });
    await expect(dialog).toBeVisible();
    await expectNoAxeViolations(page);

    await page.keyboard.press("Escape");
    await expect(dialog).toBeHidden();
    await expect(trigger).toBeFocused();
  });

  test("shows and dismisses a toast", async ({ page }) => {
    await page.goto("/design-system");
    await page.getByRole("button", { name: "Show error" }).click();
    const region = page.getByRole("region", { name: "Notifications" });
    await expect(region.getByText("Could not reach the server")).toBeVisible();
    await region.getByRole("button", { name: "Dismiss" }).click();
    await expect(region.getByText("Could not reach the server")).toBeHidden();
  });
});

test.describe("navigation", () => {
  test("uses the layout that fits the viewport", async ({ page }, testInfo) => {
    await page.goto("/");
    await page.getByRole("heading", { level: 1 }).waitFor();
    const nav = page.getByRole("navigation", { name: "Main" });

    if (testInfo.project.name === "phone") {
      await expect(nav).toBeHidden();
      await page.getByRole("button", { name: "Open navigation" }).click();
      const sheet = page.getByRole("dialog", { name: "Navigation" });
      await expect(sheet).toBeVisible();
      await sheet.getByRole("link", { name: "Design system" }).click();
      await expect(sheet).toBeHidden();
    } else {
      await expect(nav).toBeVisible();
      await nav.getByRole("link", { name: "Design system" }).click();
    }

    await expect(page).toHaveURL(/\/design-system$/);
    await expect(
      page.getByRole("heading", { level: 1, name: "The FRAMEHALL design language" }),
    ).toBeVisible();
    await expect(page.getByRole("main")).toBeFocused();
  });

  test("shows a not-found page for unknown addresses", async ({ page }) => {
    await page.goto("/does-not-exist");
    await expect(page.getByRole("heading", { name: "This page does not exist" })).toBeVisible();
    await page.getByRole("link", { name: "Go to the overview" }).click();
    await expect(page).toHaveURL(/\/$/);
  });
});
