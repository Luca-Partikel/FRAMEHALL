import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { renderWithRouter } from "../test/render";
import { ProgressBar } from "./ProgressBar";
import { Select, SelectItem } from "./Select";
import { TabNav } from "./TabNav";

describe("Select", () => {
  it("opens a list box, picks with the keyboard and names the button by value and label", async () => {
    const user = userEvent.setup();
    function Language() {
      const [value, setValue] = useState<string>("en");
      return (
        <Select
          label="Language"
          description="Used for titles and descriptions."
          value={value}
          onChange={(key) => {
            setValue(String(key));
          }}
        >
          <SelectItem id="de">German</SelectItem>
          <SelectItem id="en">English</SelectItem>
        </Select>
      );
    }
    const { container } = render(<Language />);
    const button = screen.getByRole("button", { name: /English.*Language/ });
    expect(button).toHaveAccessibleDescription("Used for titles and descriptions.");
    await expectNoAxeViolations(container);

    await user.click(button);
    const list = await screen.findByRole("listbox");
    expect(within(list).getByRole("option", { name: "English" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    await user.keyboard("{ArrowUp}{Enter}");
    expect(screen.getByRole("button", { name: /German.*Language/ })).toBeVisible();
  });
});

describe("ProgressBar", () => {
  it("reads its own value text and clamps the value", async () => {
    const { container } = render(
      <ProgressBar label="Heat (1995)" value={5_000} maxValue={4_000} valueText="4 GB of 4 GB" />,
    );
    const bar = screen.getByRole("progressbar", { name: "Heat (1995)" });
    expect(bar).toHaveAttribute("aria-valuetext", "4 GB of 4 GB");
    expect(bar).toHaveAttribute("aria-valuenow", "4000");
    expect(screen.getByText("4 GB of 4 GB")).toBeVisible();
    await expectNoAxeViolations(container);
  });
});

describe("TabNav", () => {
  it("is a named navigation of real links that marks the current page", async () => {
    const { container } = renderWithRouter(
      <TabNav
        label="Sources"
        items={[
          { to: "/sources", label: "Find", end: true },
          { to: "/sources/downloads", label: "Downloads" },
        ]}
      />,
      "/sources/downloads",
    );
    const nav = screen.getByRole("navigation", { name: "Sources" });
    expect(within(nav).getByRole("link", { name: "Downloads" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(within(nav).getByRole("link", { name: "Find" })).not.toHaveAttribute("aria-current");
    await expectNoAxeViolations(container);
  });
});
