import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { routes } from "../../app/routes";
import { expectNoAxeViolations } from "../../test/axe";
import { installFakeCore } from "../../test/core-mock";
import { renderRoutes } from "../../test/render";

describe("libraries", () => {
  it("adds a library with the folder picker and follows its scan", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container, router } = renderRoutes(routes, "/");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    await user.click(await within(nav).findByRole("link", { name: "Libraries" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Libraries" })).toBeVisible();
    expect(await screen.findByText("No libraries yet")).toBeVisible();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("button", { name: "Add library" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a library" });
    await user.type(within(dialog).getByLabelText("Name"), "Filme");
    expect(within(dialog).getByRole("radio", { name: /^Films/ })).toBeChecked();

    // Submitting without a folder asks for one; Core is not asked.
    await user.click(within(dialog).getByRole("button", { name: "Add library" }));
    expect(await within(dialog).findByText("Choose at least one folder.")).toBeVisible();

    await user.click(within(dialog).getByRole("button", { name: "Add folder" }));
    const picker = await screen.findByRole("dialog", { name: "Choose a folder" });
    expect(within(picker).getByRole("button", { name: "Open a folder first" })).toBeDisabled();
    await user.click(
      await within(picker).findByRole("button", { name: /\/srv\/framehall\/media/ }),
    );
    await user.click(await within(picker).findByRole("button", { name: /^Filme/ }));
    expect(await within(picker).findByRole("button", { name: /^Klassiker/ })).toBeVisible();
    await user.click(within(picker).getByRole("button", { name: "Choose Filme" }));

    expect(await within(dialog).findByText("/srv/framehall/media/Filme")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Add library" }));

    expect(
      await screen.findByText("Filme added. FRAMEHALL is looking through its folders."),
    ).toBeVisible();
    const library = core.media.libraries.find((l) => l.name === "Filme");
    expect(library).toMatchObject({ kind: "movies", roots: ["/srv/framehall/media/Filme"] });
    expect(router.state.location.pathname).toBe(`/libraries/${library?.id ?? ""}`);
    expect(await screen.findByRole("heading", { level: 1, name: "Filme" })).toBeVisible();
    expect(screen.getByText(/^Waiting to scan\./)).toBeVisible();
    expect(screen.getByRole("button", { name: "Scan for new files" })).toBeDisabled();

    // Studio asks again while the scan waits or runs, and shows the result.
    core.media.finishScan(library?.id ?? "", { items: 12 });
    await waitFor(
      () => {
        expect(screen.getByText(/^Last scanned/)).toBeVisible();
      },
      { timeout: 5000 },
    );
    expect(screen.getByText("Films · 12 films")).toBeVisible();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("button", { name: "Scan for new files" }));
    expect(await screen.findByText("Scanning Filme")).toBeVisible();
    expect(library?.scan.state).toBe("queued");
  }, 15_000);

  it("names the library that already uses a folder", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.media.addLibrary({
      name: "Serien",
      kind: "shows",
      roots: ["/srv/framehall/media/Serien"],
    });
    renderRoutes(routes, "/libraries");

    expect(await screen.findByRole("link", { name: /Serien.*Series · 0 series/ })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Add library" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a library" });
    await user.click(within(dialog).getByRole("button", { name: "Add folder" }));
    const picker = await screen.findByRole("dialog", { name: "Choose a folder" });
    await user.click(
      await within(picker).findByRole("button", { name: /\/srv\/framehall\/media/ }),
    );
    await user.click(await within(picker).findByRole("button", { name: /^Serien/ }));

    expect(
      await within(picker).findByText(
        "This folder is part of Serien already. A folder can belong to one library only.",
      ),
    ).toBeVisible();
    expect(within(picker).getByRole("button", { name: "Choose Serien" })).toBeDisabled();
    await user.click(within(picker).getByRole("button", { name: "Up one folder" }));
    expect(await within(picker).findByRole("button", { name: /^Musik/ })).toBeVisible();
  });

  it("asks for the password before deleting a library", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const library = core.media.addLibrary({
      name: "Musik",
      kind: "music",
      roots: ["/srv/framehall/media/Musik"],
    });
    core.recentPassword = false;
    const { router } = renderRoutes(routes, `/libraries/${library.id}`);

    expect(await screen.findByRole("heading", { level: 1, name: "Musik" })).toBeVisible();
    // Music has no online details to refresh.
    expect(screen.queryByRole("button", { name: "Refresh details and artwork" })).toBeNull();
    await user.click(screen.getByRole("button", { name: "Delete library" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Delete Musik?" });
    await user.click(within(confirm).getByRole("button", { name: "Delete library" }));

    const password = await screen.findByRole("dialog", { name: "Confirm it's you" });
    await user.type(
      within(password).getByLabelText("Your account password"),
      "a-long-test-passphrase",
    );
    await user.click(within(password).getByRole("button", { name: "Confirm" }));

    expect(await screen.findByText("Musik deleted")).toBeVisible();
    expect(core.media.libraries).toHaveLength(0);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/libraries");
    });
  });

  it("shows a missing library", async () => {
    installFakeCore();
    renderRoutes(routes, "/libraries/00000000-0000-4000-8000-000000000000");
    expect(await screen.findByText("This library no longer exists.")).toBeVisible();
  });
});
