import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { Checkbox } from "./Checkbox";
import { SearchField } from "./SearchField";
import { Switch } from "./Switch";
import { TextField } from "./TextField";

describe("TextField", () => {
  it("connects label and description to the input", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(
      <TextField label="Server name" description="Shown on every device." onChange={onChange} />,
    );
    const input = screen.getByRole("textbox", { name: "Server name" });
    expect(input).toHaveAccessibleDescription("Shown on every device.");

    await user.type(input, "Cinema");
    expect(onChange).toHaveBeenLastCalledWith("Cinema");
  });

  it("shows the error message and marks the input invalid", async () => {
    const { container } = render(
      <TextField
        label="Email"
        defaultValue="nope"
        isInvalid
        errorMessage="Enter an email address."
      />,
    );
    const input = screen.getByRole("textbox", { name: "Email" });
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("Enter an email address.");
    await expectNoAxeViolations(container);
  });

  it("shows errors from a validate function while typing", async () => {
    const user = userEvent.setup();
    render(
      <TextField
        label="Port"
        validationBehavior="aria"
        validate={(value) => (/^\d*$/.test(value) ? null : "Use digits only.")}
      />,
    );
    const input = screen.getByRole("textbox", { name: "Port" });
    await user.type(input, "80a");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByText("Use digits only.")).toBeInTheDocument();
  });
});

describe("SearchField", () => {
  it("clears with the clear button and with Escape", async () => {
    const user = userEvent.setup();
    render(<SearchField label="Search the library" />);
    const input = screen.getByRole("searchbox", { name: "Search the library" });

    await user.type(input, "harbour");
    await user.click(screen.getByRole("button", { name: "Clear search" }));
    expect(input).toHaveValue("");

    await user.type(input, "meridian");
    await user.keyboard("{Escape}");
    expect(input).toHaveValue("");
  });
});

describe("Switch and Checkbox", () => {
  it("toggle with the keyboard and report their state", async () => {
    const user = userEvent.setup();
    const { container } = render(
      <div>
        <Switch>Remote access</Switch>
        <Checkbox>Download subtitles</Checkbox>
        <Checkbox isIndeterminate>All libraries</Checkbox>
      </div>,
    );
    const toggle = screen.getByRole("switch", { name: "Remote access" });
    const checkbox = screen.getByRole("checkbox", { name: "Download subtitles" });

    await user.tab();
    expect(toggle).toHaveFocus();
    await user.keyboard(" ");
    expect(toggle).toBeChecked();

    await user.tab();
    expect(checkbox).toHaveFocus();
    await user.keyboard(" ");
    expect(checkbox).toBeChecked();

    expect(screen.getByRole("checkbox", { name: "All libraries" })).toBePartiallyChecked();
    await expectNoAxeViolations(container);
  });
});
