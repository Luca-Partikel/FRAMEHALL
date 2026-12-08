import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { healthyCore, mockCore } from "../test/core-mock";
import { setViewport } from "../test/media";
import { renderRoutes } from "../test/render";
import { routes } from "./routes";

describe("routes", () => {
  it("renders the overview inside the shell at /", async () => {
    const { container } = renderRoutes(routes, "/");
    expect(
      await screen.findByRole("heading", { level: 1, name: "Your Personal Cinema." }),
    ).toBeVisible();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(document.title).toBe("Overview · FRAMEHALL Studio");
    await expectNoAxeViolations(container);
  });

  it("loads the design-system gallery on demand", async () => {
    const { container } = renderRoutes(routes, "/design-system");
    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: "The FRAMEHALL design language" },
        { timeout: 5000 },
      ),
    ).toBeVisible();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Design system" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expectNoAxeViolations(container);
  });

  it("shows the connected server in the sidebar and on the overview", async () => {
    mockCore(healthyCore);
    renderRoutes(routes, "/");
    expect(await screen.findByRole("heading", { level: 3, name: "Living room" })).toBeVisible();
    const sidebar = screen.getByRole("complementary");
    expect(within(sidebar).getByText("Living room")).toBeVisible();
    expect(within(sidebar).getByRole("status")).toHaveTextContent("Online");
  });

  it("renders a not-found page for unknown paths", async () => {
    renderRoutes(routes, "/does-not-exist");
    expect(await screen.findByRole("heading", { name: "This page does not exist" })).toBeVisible();
    expect(screen.getByRole("link", { name: "Go to the overview" })).toHaveAttribute("href", "/");
  });
});

describe("app shell", () => {
  it("offers a skip link to the main content", async () => {
    const user = userEvent.setup();
    renderRoutes(routes, "/");
    await screen.findByRole("heading", { level: 1 });

    await user.tab();
    const skip = screen.getByRole("link", { name: "Skip to content" });
    expect(skip).toHaveFocus();
    expect(skip).toHaveAttribute("href", "#main");
    expect(screen.getByRole("main")).toHaveAttribute("id", "main");
  });

  it("shows a sidebar with labels on desktop and an icon rail on tablets", async () => {
    renderRoutes(routes, "/");
    const nav = await screen.findByRole("navigation", { name: "Main" });
    expect(within(nav).getByText("Overview")).toBeVisible();

    setViewport("tablet");
    const rail = await screen.findByRole("navigation", { name: "Main" });
    const overview = within(rail).getByRole("link", { name: "Overview" });
    expect(overview).toHaveAttribute("aria-label", "Overview");
    expect(within(rail).queryByText("Overview")).not.toBeInTheDocument();
  });

  it("opens the navigation as a sheet on phones and closes it after navigating", async () => {
    const user = userEvent.setup();
    setViewport("phone");
    const { router } = renderRoutes(routes, "/");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("navigation", { name: "Main" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Open navigation" }));
    const sheet = await screen.findByRole("dialog", { name: "Navigation" });
    await user.click(within(sheet).getByRole("link", { name: "Design system" }));

    expect(router.state.location.pathname).toBe("/design-system");
    expect(screen.queryByRole("dialog", { name: "Navigation" })).not.toBeInTheDocument();
    expect(
      await screen.findByRole(
        "heading",
        { level: 1, name: "The FRAMEHALL design language" },
        { timeout: 5000 },
      ),
    ).toBeVisible();
  });

  it("moves focus to the main region after client-side navigation", async () => {
    const user = userEvent.setup();
    renderRoutes(routes, "/");
    await screen.findByRole("heading", { level: 1 });
    await user.click(screen.getByRole("link", { name: "Open the gallery" }));
    await screen.findByRole(
      "heading",
      { level: 1, name: "The FRAMEHALL design language" },
      {
        timeout: 5000,
      },
    );
    expect(screen.getByRole("main")).toHaveFocus();
  });
});
