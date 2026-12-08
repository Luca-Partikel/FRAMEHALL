import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { permissionsOf } from "../../api/permissions";
import { type ServerSettings, settingsChanges } from "../../api/settings";
import { routes } from "../../app/routes";
import { expectNoAxeViolations } from "../../test/axe";
import { FakeCore, installFakeCore } from "../../test/core-mock";
import { renderRoutes } from "../../test/render";

const SETTINGS = { level: 1, name: "Settings" } as const;

function loaded(overrides: Partial<ServerSettings> = {}): ServerSettings {
  return {
    version: 4,
    updated_at: "2026-12-08T09:30:00Z",
    updated_by: null,
    settings: { server_name: "Den", download_roles: ["superadmin", "admin"] },
    defaults: {
      server_name: "Living room",
      download_roles: ["superadmin", "admin", "user", "child"],
    },
    customised: ["download_roles", "server_name"],
    ...overrides,
  };
}

describe("settingsChanges", () => {
  it("sends only what changed, in Core's role order", () => {
    expect(settingsChanges(loaded(), "Den", ["admin", "superadmin"])).toBeUndefined();
    expect(settingsChanges(loaded(), "  The   den ", ["admin", "superadmin"])).toEqual({
      server_name: "The den",
    });
    expect(settingsChanges(loaded(), "Den", ["user", "superadmin"])).toEqual({
      download_roles: ["superadmin", "user"],
    });
  });

  it("returns a setting to its default when the default is chosen again", () => {
    expect(
      settingsChanges(loaded(), "Living room", ["child", "user", "admin", "superadmin"]),
    ).toEqual({ server_name: null, download_roles: null });
  });

  it("can take the download from every role", () => {
    expect(settingsChanges(loaded(), "Den", [])).toEqual({ download_roles: [] });
  });
});

describe("permissionsOf", () => {
  it("follows Core's roles and permissions", () => {
    expect(permissionsOf("superadmin").has("audit.read")).toBe(true);
    expect(permissionsOf("admin").has("settings.manage")).toBe(true);
    expect(permissionsOf("admin").has("audit.read")).toBe(false);
    expect([...permissionsOf("user")]).toEqual(["profiles.manage", "sessions.own"]);
    expect([...permissionsOf("child")]).toEqual(["sessions.own"]);
  });

  it("allows nothing while a child profile is active", () => {
    expect(permissionsOf("superadmin", true).size).toBe(0);
  });
});

describe("settings page", () => {
  it("is listed for administrators and changes the server name", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container } = renderRoutes(routes, "/");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    await user.click(await within(nav).findByRole("link", { name: "Settings" }));
    expect(await screen.findByRole("heading", SETTINGS)).toBeVisible();
    expect(document.title).toBe("Settings · FRAMEHALL Studio");

    const name = await screen.findByLabelText("Server name");
    expect(name).toHaveValue("Living room");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(screen.getByText("No unsaved changes.")).toBeVisible();
    await expectNoAxeViolations(container);

    await user.clear(name);
    await user.type(name, "Den");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByText("Settings saved")).toBeVisible();
    expect(core.settings.values).toEqual({ server_name: "Den" });
    // The shell shows the new name: the public server information was loaded again.
    const sidebar = screen.getByRole("complementary");
    expect(await within(sidebar).findByText("Den")).toBeVisible();

    // The configured name can be restored, which returns the setting to its default.
    // Saving starts the form from the saved version.
    await user.click(screen.getByRole("button", { name: "Use the configured name: Living room" }));
    expect(screen.getByLabelText("Server name")).toHaveValue("Living room");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(core.settings.values).toEqual({});
    });
    expect(
      screen.queryByRole("button", { name: /Use the configured name/ }),
    ).not.toBeInTheDocument();
  });

  it("chooses who can download", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    renderRoutes(routes, "/settings");

    const roles = await screen.findByRole("group", {
      name: "Who can download for offline viewing",
    });
    for (const role of ["Owner", "Administrator", "Member", "Child account"]) {
      expect(within(roles).getByRole("checkbox", { name: role })).toBeChecked();
    }
    await user.click(within(roles).getByRole("checkbox", { name: "Child account" }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => {
      expect(core.settings.values.download_roles).toEqual(["superadmin", "admin", "user"]);
    });
    expect(screen.getByRole("checkbox", { name: "Child account" })).not.toBeChecked();
  });

  it("shows the current settings when someone else changed them first", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    renderRoutes(routes, "/settings");

    const name = await screen.findByLabelText("Server name");
    await waitFor(() => {
      expect(name).toHaveValue("Living room");
    });
    core.changeSettingsElsewhere({ server_name: "Attic" });
    await user.clear(name);
    await user.type(name, "Den");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(
      await screen.findByText("Someone else changed these settings", { selector: "p" }),
    ).toBeVisible();
    await waitFor(() => {
      expect(screen.getByLabelText("Server name")).toHaveValue("Attic");
    });
    expect(core.settings.values.server_name).toBe("Attic");
  });

  it("explains Core's message for a name it refuses", async () => {
    const user = userEvent.setup();
    installFakeCore();
    renderRoutes(routes, "/settings");

    const name = await screen.findByLabelText("Server name");
    await waitFor(() => {
      expect(name).toHaveValue("Living room");
    });
    await user.clear(name);
    await user.type(name, "x".repeat(100));
    // Core counts after collapsing spaces; Studio cannot always tell beforehand.
    name.setAttribute("maxlength", "200");
    await user.type(name, "y");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => {
      expect(name).toHaveAccessibleDescription(/Use 1 to 100 characters\./);
    });
  });

  it("is not offered to members", async () => {
    const core = new FakeCore({ signedIn: false });
    const ben = core.addUser({ username: "ben", password: "a-long-test-passphrase" });
    const profile = core.makeProfile("Ben");
    core.profilesOf(ben).push(profile);
    core.signIn(ben);
    core.activeProfile = profile.id;
    installFakeCore(core);
    const { container } = renderRoutes(routes, "/settings");

    expect(
      await screen.findByRole("heading", { name: "Only administrators can open this page" }),
    ).toBeVisible();
    expect(document.title).toBe("Not allowed · FRAMEHALL Studio");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByRole("link", { name: "Settings" })).not.toBeInTheDocument();
    expect(core.requests).not.toContain("GET /api/v1/settings");
    await expectNoAxeViolations(container);
  });

  it("is not offered while an administrator uses a child profile", async () => {
    const core = new FakeCore();
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    const kids = core.makeProfile("Kids", { isChild: true });
    core.profilesOf(anna).push(kids);
    core.activeProfile = kids.id;
    installFakeCore(core);
    renderRoutes(routes, "/settings");

    expect(
      await screen.findByRole("heading", { name: "Only administrators can open this page" }),
    ).toBeVisible();
    expect(core.requests).not.toContain("GET /api/v1/settings");
  });
});
