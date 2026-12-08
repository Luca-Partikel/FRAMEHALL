import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { Button } from "./Button";
import { ConfirmDialog, Dialog, DialogTrigger } from "./Dialog";

function EditDialog() {
  return (
    <DialogTrigger>
      <Button>Edit library</Button>
      <Dialog
        title="Edit library"
        description="Changes apply to every profile."
        footer={(close) => <Button onPress={close}>Done</Button>}
      >
        <input aria-label="Name" />
      </Dialog>
    </DialogTrigger>
  );
}

describe("Dialog", () => {
  it("opens from its trigger, is named by its title and has no violations", async () => {
    const user = userEvent.setup();
    render(<EditDialog />);

    await user.click(screen.getByRole("button", { name: "Edit library" }));

    const dialog = await screen.findByRole("dialog", { name: "Edit library" });
    expect(dialog).toHaveAccessibleDescription("Changes apply to every profile.");
    expect(dialog).toContainElement(document.activeElement as HTMLElement);
    await expectNoAxeViolations(document.body);
  });

  it("closes on Escape and returns focus to the trigger", async () => {
    const user = userEvent.setup();
    render(<EditDialog />);
    const trigger = screen.getByRole("button", { name: "Edit library" });

    await user.click(trigger);
    await screen.findByRole("dialog");
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await waitFor(() => {
      expect(trigger).toHaveFocus();
    });
  });

  it("closes from the close button and from footer actions", async () => {
    const user = userEvent.setup();
    render(<EditDialog />);

    await user.click(screen.getByRole("button", { name: "Edit library" }));
    await user.click(await screen.findByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Edit library" }));
    await user.click(await screen.findByRole("button", { name: "Done" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps keyboard focus inside while open", async () => {
    const user = userEvent.setup();
    render(<EditDialog />);
    await user.click(screen.getByRole("button", { name: "Edit library" }));
    const dialog = await screen.findByRole("dialog");

    for (let i = 0; i < 6; i += 1) {
      await user.tab();
      expect(dialog).toContainElement(document.activeElement as HTMLElement);
    }
  });
});

describe("ConfirmDialog", () => {
  it("is an alert dialog that focuses the safe choice and confirms on request", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onOpenChange = vi.fn();
    render(
      <ConfirmDialog
        isOpen
        onOpenChange={onOpenChange}
        title="Remove the library?"
        confirmLabel="Remove library"
        tone="danger"
        onConfirm={onConfirm}
      >
        Your media files stay untouched.
      </ConfirmDialog>,
    );

    const dialog = await screen.findByRole("alertdialog", { name: "Remove the library?" });
    expect(screen.getByRole("button", { name: "Cancel" })).toHaveFocus();
    await expectNoAxeViolations(dialog);

    await user.click(screen.getByRole("button", { name: "Remove library" }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });

  it("does not confirm when cancelled", async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    const onOpenChange = vi.fn();
    render(
      <ConfirmDialog
        isOpen
        onOpenChange={onOpenChange}
        title="Remove?"
        confirmLabel="Remove"
        onConfirm={onConfirm}
      >
        Body
      </ConfirmDialog>,
    );
    await user.click(await screen.findByRole("button", { name: "Cancel" }));
    expect(onConfirm).not.toHaveBeenCalled();
    expect(onOpenChange).toHaveBeenCalledWith(false);
  });
});
