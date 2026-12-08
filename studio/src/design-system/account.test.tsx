import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { Avatar } from "./Avatar";
import { Button } from "./Button";
import { Menu, MenuItem, MenuSeparator, MenuTrigger } from "./Menu";
import { PasswordField } from "./PasswordField";

describe("PasswordField", () => {
  it("hides the password until the user asks to see it", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <PasswordField label="Password" description="At least 15 characters." />,
    );
    const input = screen.getByLabelText("Password");
    expect(input).toHaveAttribute("type", "password");
    expect(input).toHaveAttribute("autocomplete", "current-password");
    expect(input).toHaveAccessibleDescription("At least 15 characters.");

    const toggle = screen.getByRole("button", { name: "Show password" });
    await user.click(toggle);
    expect(input).toHaveAttribute("type", "text");
    expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expectNoAxeViolations(container);
  });

  it("shows validation errors", async () => {
    const user = userEvent.setup();
    render(
      <form>
        <PasswordField
          label="New password"
          autoComplete="new-password"
          validate={(value) => (value.length >= 15 ? null : "Use at least 15 characters.")}
          validationBehavior="aria"
        />
      </form>,
    );
    await user.type(screen.getByLabelText("New password"), "short");
    expect(screen.getByLabelText("New password")).toHaveAccessibleDescription(
      "Use at least 15 characters.",
    );
  });
});

describe("Avatar", () => {
  it("shows initials and hides itself from assistive technology", () => {
    const { container } = render(<Avatar name="anna weber" locked />);
    const avatar = container.firstElementChild;
    expect(avatar).toHaveTextContent("AW");
    expect(avatar).toHaveAttribute("aria-hidden", "true");
  });

  it("gives the same name the same tone", () => {
    const first = render(<Avatar name="Kids" />).container.firstElementChild?.className;
    const second = render(<Avatar name="Kids" />).container.firstElementChild?.className;
    expect(first).toBe(second);
  });
});

describe("Menu", () => {
  it("opens from its trigger with the keyboard, runs an action and closes", async () => {
    const user = userEvent.setup();
    const onAction = vi.fn();
    render(
      <MenuTrigger>
        <Button>Account</Button>
        <Menu aria-label="Account" onAction={onAction}>
          <MenuItem id="switch">Switch profile</MenuItem>
          <MenuSeparator />
          <MenuItem id="sign-out" tone="danger">
            Sign out
          </MenuItem>
        </Menu>
      </MenuTrigger>,
    );

    await user.tab();
    await user.keyboard("{Enter}");
    const menu = await screen.findByRole("menu", { name: "Account" });
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Switch profile",
      "Sign out",
    ]);
    await expectNoAxeViolations(menu);

    await user.keyboard("{ArrowDown}{Enter}");
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction.mock.calls[0]?.[0]).toBe("sign-out");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });
});
