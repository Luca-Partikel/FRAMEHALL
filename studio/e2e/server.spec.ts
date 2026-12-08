import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

// Lost connections are retried twice (1 s, then 2 s) before Studio reports them.
const UNREACHABLE_TIMEOUT = 15_000;

test.describe("server status", () => {
  test("shows the connected server on the overview and in the shell", async ({
    page,
  }, testInfo) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    await expect(page.getByText("FRAMEHALL Core 0.1.0, API v1")).toBeVisible();
    const overview = page.getByRole("region", { name: "Health" });
    await expect(overview.getByText("Ready", { exact: true })).toBeVisible();
    await expect(overview.getByText("All 3 checks pass.")).toBeVisible();
    await expect(
      overview.getByRole("list", { name: "Readiness checks" }).getByRole("listitem"),
    ).toHaveText(["DatabaseWorking", "Cache and eventsWorking", "Database schemaWorking"]);

    const project = testInfo.project.name;
    if (project === "desktop") {
      const sidebar = page.getByRole("complementary");
      await expect(sidebar.getByText("Living room")).toBeVisible();
      await expect(sidebar.getByRole("status")).toHaveText("Online");
    } else if (project === "tablet") {
      await expect(page.getByRole("complementary").getByRole("status")).toHaveText(
        "Server Living room: Online",
      );
    } else {
      await page.getByRole("button", { name: "Open navigation" }).click();
      const sheet = page.getByRole("dialog", { name: "Navigation" });
      await expect(sheet.getByRole("status")).toHaveText("Online");
      await page.keyboard.press("Escape");
      await expect(sheet).toBeHidden();
    }

    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
  });

  test("names the failing check when the server needs attention", async ({ page, core }) => {
    core.state = "not_ready";
    core.failingChecks = { redis: { status: "error", detail: "Connection refused" } };
    await page.goto("/");

    const overview = page.getByRole("region", { name: "Health" });
    await expect(overview.getByText("Needs attention")).toBeVisible();
    await expect(overview.getByText("One check fails.")).toBeVisible();
    await expect(overview.getByText("Not working (Connection refused)")).toBeVisible();
    await expectNoAxeViolations(page);
  });

  test("explains an unreachable server at startup and recovers when asked to try again", async ({
    page,
    core,
  }) => {
    core.state = "unreachable";
    await page.goto("/");

    // Without Core, Studio cannot know the session: the whole page explains the problem.
    const main = page.getByRole("main");
    const explanation = main.getByRole("heading", { name: "Studio cannot reach the server" });
    await expect(explanation).toBeVisible({ timeout: UNREACHABLE_TIMEOUT });
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    // While the server is still down, a retry keeps the explanation on screen.
    const retry = main.getByRole("button", { name: "Try again" });
    await retry.click();
    await expect(main.getByRole("progressbar", { name: "Trying again" })).toBeVisible();
    await expect(main.getByRole("progressbar")).toHaveCount(0, { timeout: UNREACHABLE_TIMEOUT });
    await expect(explanation).toBeVisible();

    core.state = "healthy";
    await retry.click();
    await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
    await expect(
      page.getByRole("region", { name: "Health" }).getByText("Ready", { exact: true }),
    ).toBeVisible();
  });
});
