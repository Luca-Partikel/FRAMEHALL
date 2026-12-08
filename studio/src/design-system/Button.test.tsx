import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { renderWithRouter } from "../test/render";
import { Button, IconButton, LinkButton } from "./Button";

describe("Button", () => {
  it("runs its action on click, Enter and Space", async () => {
    const user = userEvent.setup();
    const onPress = vi.fn();
    render(<Button onPress={onPress}>Play</Button>);
    const button = screen.getByRole("button", { name: "Play" });

    await user.click(button);
    await user.keyboard("{Enter}");
    await user.keyboard(" ");

    expect(onPress).toHaveBeenCalledTimes(3);
  });

  it("does nothing while disabled", async () => {
    const user = userEvent.setup();
    const onPress = vi.fn();
    render(
      <Button onPress={onPress} isDisabled>
        Play
      </Button>,
    );
    await user.click(screen.getByRole("button", { name: "Play" }));
    expect(onPress).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Play" })).toBeDisabled();
  });

  it("announces progress and ignores presses while pending", async () => {
    const user = userEvent.setup();
    const onPress = vi.fn();
    render(
      <Button onPress={onPress} isPending pendingLabel="Saving">
        Save
      </Button>,
    );
    expect(screen.getByRole("progressbar", { name: "Saving" })).toBeInTheDocument();
    await user.click(screen.getByRole("button"));
    expect(onPress).not.toHaveBeenCalled();
  });

  it("marks keyboard focus so the focus ring is drawn", async () => {
    const user = userEvent.setup();
    render(<Button>Play</Button>);
    const button = screen.getByRole("button", { name: "Play" });

    await user.tab();

    expect(button).toHaveFocus();
    expect(button).toHaveAttribute("data-focus-visible", "true");
    expect(button).toHaveClass("focus-ring");
  });

  it("gives icon buttons an accessible name", async () => {
    const { container } = render(
      <IconButton aria-label="Add to favourites" icon={<svg aria-hidden="true" />} />,
    );
    expect(screen.getByRole("button", { name: "Add to favourites" })).toBeInTheDocument();
    await expectNoAxeViolations(container);
  });

  it("renders link buttons as links", async () => {
    renderWithRouter(<LinkButton href="/design-system">Open the gallery</LinkButton>);
    expect(await screen.findByRole("link", { name: "Open the gallery" })).toHaveAttribute(
      "href",
      "/design-system",
    );
  });

  it("has no accessibility violations in any variant", async () => {
    const { container } = render(
      <div>
        <Button variant="primary">Primary</Button>
        <Button variant="secondary">Secondary</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="danger">Danger</Button>
        <Button isDisabled>Disabled</Button>
        <Button isPending>Pending</Button>
      </div>,
    );
    await expectNoAxeViolations(container);
  });
});
