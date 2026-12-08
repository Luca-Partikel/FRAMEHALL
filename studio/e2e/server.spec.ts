import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

// Lost connections are retried twice (1 s, then 2 s) before Studio reports them.
const UNREACHABLE_TIMEOUT = 15_000;

test.describe("server status", () => {
  test("shows the connected server on the overview and in the shell", async ({
    page,
  }, testInfo) => {
    await page.goto("/");
    const overview = page.getByRole("region", { name: "Your server" });
    await expect(overview.getByRole("heading", { level: 3, name: "Living room" })).toBeVisible();
    await expect(overview.getByText("FRAMEHALL Core 0.1.0 · API v1")).toBeVisible();
    await expect(overview.getByText("Ready", { exact: true })).toBeVisible();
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
    }

    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);
  });

  test("names the failing check when the server needs attention", async ({ page, core }) => {
    core.state = "not_ready";
    core.failingChecks = { redis: { status: "error", detail: "Connection refused" } };
    await page.goto("/");

    const overview = page.getByRole("region", { name: "Your server" });
    await expect(overview.getByText("Needs attention")).toBeVisible();
    await expect(overview.getByText("Not working (Connection refused)")).toBeVisible();
    await expectNoAxeViolations(page);
  });

  test("explains an unreachable server and recovers when asked to try again", async ({
    page,
    core,
  }) => {
    core.state = "unreachable";
    await page.goto("/");

    const overview = page.getByRole("region", { name: "Your server" });
    await expect(
      overview.getByRole("heading", { level: 3, name: "Studio cannot reach the server" }),
    ).toBeVisible({ timeout: UNREACHABLE_TIMEOUT });
    await expectNoAxeViolations(page);
    await expectNoHorizontalOverflow(page);

    // While the server is still down, a retry keeps the explanation on screen.
    const retry = overview.getByRole("button", { name: "Try again" });
    await retry.click();
    await expect(overview.getByRole("progressbar", { name: "Trying again" })).toBeVisible();
    await expect(overview.getByText("Loading server status")).toHaveCount(0);
    await expect(overview.getByRole("progressbar")).toHaveCount(0, {
      timeout: UNREACHABLE_TIMEOUT,
    });
    await expect(
      overview.getByRole("heading", { level: 3, name: "Studio cannot reach the server" }),
    ).toBeVisible();

    core.state = "healthy";
    await retry.click();
    await expect(overview.getByRole("heading", { level: 3, name: "Living room" })).toBeVisible();
  });
});
