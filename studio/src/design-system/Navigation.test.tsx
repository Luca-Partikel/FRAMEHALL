import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { renderWithRouter } from "../test/render";
import { NavItem, NavSection } from "./Navigation";

describe("Navigation", () => {
  it("marks the current page and names compact items", async () => {
    const user = userEvent.setup();
    const { container } = renderWithRouter(
      <nav aria-label="Main">
        <NavSection label="Studio">
          <li>
            <NavItem href="/" label="Overview" icon={<svg />} isCurrent />
          </li>
          <li>
            <NavItem href="/design-system" label="Design system" icon={<svg />} compact />
          </li>
        </NavSection>
      </nav>,
    );

    const current = await screen.findByRole("link", { name: "Overview" });
    expect(current).toHaveAttribute("aria-current", "page");
    const compact = screen.getByRole("link", { name: "Design system" });
    expect(compact).not.toHaveAttribute("aria-current");
    expect(screen.getByRole("list", { name: "Studio" })).toBeInTheDocument();

    await user.tab();
    expect(current).toHaveFocus();
    expect(current).toHaveAttribute("data-focus-visible", "true");
    await expectNoAxeViolations(container);
  });
});
