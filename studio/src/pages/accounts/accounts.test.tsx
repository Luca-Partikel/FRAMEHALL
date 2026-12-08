import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { routes } from "../../app/routes";
import { expectNoAxeViolations } from "../../test/axe";
import { FakeCore, installFakeCore } from "../../test/core-mock";
import { renderRoutes } from "../../test/render";

type User = ReturnType<typeof userEvent.setup>;

function annaOf(core: FakeCore) {
  const anna = core.users[0];
  if (!anna) throw new Error("fake Core has no user");
  return anna;
}

/** Opens the options menu of a profile row and picks an action. */
async function profileAction(user: User, profile: string, action: string) {
  await user.click(await screen.findByRole("button", { name: `Options for ${profile}` }));
  await user.click(await screen.findByRole("menuitem", { name: action }));
}

function jpeg(name = "portrait.jpg", size = 64): File {
  const bytes = new Uint8Array(size);
  bytes.set([0xff, 0xd8, 0xff, 0xe0]);
  return new File([bytes], name, { type: "image/jpeg" });
}

describe("profiles", () => {
  it("adds a kids profile with an age limit and renames it", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container } = renderRoutes(routes, "/");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    await user.click(await within(nav).findByRole("link", { name: "Profiles" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Profiles" })).toBeVisible();
    expect(await screen.findByText("Current profile")).toBeVisible();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("button", { name: "Add profile" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a profile" });
    await user.type(within(dialog).getByLabelText("Name"), "Kids");
    await user.click(within(dialog).getByRole("switch", { name: "Kids profile" }));
    await user.click(within(dialog).getByRole("radio", { name: "Up to 6" }));
    await user.click(within(dialog).getByRole("button", { name: "Add profile" }));

    expect(await screen.findByText("Kids profile · Up to 6")).toBeVisible();
    const kids = core.profilesOf(annaOf(core)).find((p) => p.displayName === "Kids");
    expect(kids).toMatchObject({ isChild: true, maxAgeRating: 6 });

    await profileAction(user, "Kids", "Edit profile");
    const edit = await screen.findByRole("dialog", { name: "Edit Kids" });
    const name = within(edit).getByLabelText("Name");
    await user.clear(name);
    await user.type(name, "Anna");
    await user.click(within(edit).getByRole("button", { name: "Save profile" }));
    expect(
      await within(edit).findByText("This account already has a profile with this name."),
    ).toBeVisible();
    await user.clear(name);
    await user.type(name, "Mila");
    await user.click(within(edit).getByRole("button", { name: "Save profile" }));
    expect(await screen.findByText("Mila saved")).toBeVisible();
    expect(kids?.displayName).toBe("Mila");
  });

  it("asks for the password, refuses an obvious PIN and saves a good one", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const anna = annaOf(core);
    core.profilesOf(anna).push(core.makeProfile("Ben"));
    core.recentPassword = false;
    renderRoutes(routes, "/account/profiles");

    await profileAction(user, "Ben", "Set a PIN");
    const dialog = await screen.findByRole("dialog", { name: "PIN for Ben" });
    await user.type(within(dialog).getByLabelText("New PIN"), "1234");

    const confirm = await screen.findByRole("dialog", { name: "Confirm it's you" });
    const password = within(confirm).getByLabelText("Your account password");
    await user.type(password, "wrong password");
    await user.click(within(confirm).getByRole("button", { name: "Confirm" }));
    expect(await within(confirm).findByText("That password is not correct.")).toBeVisible();
    await user.type(
      within(confirm).getByLabelText("Your account password"),
      "a-long-test-passphrase",
    );
    await user.click(within(confirm).getByRole("button", { name: "Confirm" }));

    // The PIN is sent again once, and Core refuses it as too obvious.
    const pin = await screen.findByLabelText("New PIN");
    await waitFor(() => {
      expect(pin).toHaveAccessibleDescription(/Choose a less obvious PIN/);
    });
    await user.type(pin, "2468");
    expect(await screen.findByText("PIN for Ben saved")).toBeVisible();
    expect(core.profilesOf(anna).find((p) => p.displayName === "Ben")?.pin).toBe("2468");

    await profileAction(user, "Ben", "Remove the PIN");
    const remove = await screen.findByRole("alertdialog", { name: "Remove the PIN of Ben?" });
    await user.click(within(remove).getByRole("button", { name: "Remove the PIN" }));
    expect(await screen.findByText("PIN of Ben removed")).toBeVisible();
    expect(core.profilesOf(anna).find((p) => p.displayName === "Ben")?.pin).toBeNull();
  });

  it("sets and removes a profile picture, and explains refused files", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const anna = annaOf(core);
    const { container } = renderRoutes(routes, "/account/profiles");

    await profileAction(user, "Anna", "Profile picture");
    const dialog = await screen.findByRole("dialog", { name: "Picture for Anna" });
    await expectNoAxeViolations(container.ownerDocument.body);
    const input = dialog.ownerDocument.querySelector<HTMLInputElement>('input[type="file"]');
    if (!input) throw new Error("no file input");

    // A browser's file picker can still hand over other files ("All files").
    await userEvent
      .setup({ applyAccept: false })
      .upload(input, new File(["GIF89a"], "anim.gif", { type: "image/gif" }));
    expect(await within(dialog).findByText("Use a JPEG, PNG or WebP picture.")).toBeVisible();

    core.avatarsUnavailable = true;
    await user.upload(input, jpeg());
    expect(
      await within(dialog).findByText("Profile pictures can't be set on this server."),
    ).toBeVisible();

    core.avatarsUnavailable = false;
    await user.upload(input, jpeg());
    expect(await screen.findByText("New picture for Anna")).toBeVisible();
    expect(core.profilesOf(anna)[0]?.avatarVersion).toBe(1);
    await waitFor(() => {
      expect(
        dialog.querySelector(
          'img[src="/api/v1/profiles/' + (core.profilesOf(anna)[0]?.id ?? "") + '/avatar?v=1"]',
        ),
      ).not.toBeNull();
    });

    await user.click(within(dialog).getByRole("button", { name: "Remove picture" }));
    expect(await screen.findByText("Picture of Anna removed")).toBeVisible();
    expect(core.profilesOf(anna)[0]?.avatarVersion).toBeNull();
  });

  it("deletes a profile but never the one in use", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const anna = annaOf(core);
    core.profilesOf(anna).push(core.makeProfile("Guest"));
    renderRoutes(routes, "/account/profiles");

    await user.click(await screen.findByRole("button", { name: "Options for Anna" }));
    expect(await screen.findByRole("menuitem", { name: "Delete profile" })).toHaveAttribute(
      "aria-disabled",
      "true",
    );
    await user.keyboard("{Escape}");

    await profileAction(user, "Guest", "Delete profile");
    const confirm = await screen.findByRole("alertdialog", { name: "Delete Guest?" });
    await user.click(within(confirm).getByRole("button", { name: "Delete profile" }));
    expect(await screen.findByText("Guest deleted")).toBeVisible();
    expect(core.profilesOf(anna).map((p) => p.displayName)).toEqual(["Anna"]);
  });
});

describe("signed-in devices", () => {
  it("lists this device first and signs another one out", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.addSession(annaOf(core), { deviceName: "Living room TV" });
    const { container } = renderRoutes(routes, "/account/devices");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Signed-in devices" }),
    ).toBeVisible();
    const [current, other] = await within(screen.getByRole("main")).findAllByRole("listitem");
    if (!current || !other) throw new Error("expected two devices");
    expect(current).toHaveTextContent("This device");
    expect(other).toHaveTextContent("Living room TV");
    expect(other).toHaveTextContent("Apple TV · 192.0.2.20");
    expect(within(current).queryByRole("button")).not.toBeInTheDocument();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("button", { name: "Sign out Living room TV" }));
    expect(await screen.findByText("Living room TV is signed out")).toBeVisible();
    expect(core.sessions).toEqual([]);
  });
});

describe("users", () => {
  it("adds a member, and asks for the password before adding an administrator", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container } = renderRoutes(routes, "/");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    await user.click(await within(nav).findByRole("link", { name: "Users" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Users" })).toBeVisible();
    expect(await screen.findByRole("link", { name: /^anna\s*You.*Owner/ })).toBeVisible();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("button", { name: "Add user" }));
    let dialog = await screen.findByRole("dialog", { name: "Add a user" });
    await user.type(within(dialog).getByLabelText("Username"), "ben");
    await user.type(within(dialog).getByLabelText("Temporary password"), "short");
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));
    expect(await within(dialog).findByText("Use at least 12 characters.")).toBeVisible();
    await user.clear(within(dialog).getByLabelText("Temporary password"));
    await user.type(within(dialog).getByLabelText("Temporary password"), "paper boats drift");
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));
    expect(await screen.findByText("ben added")).toBeVisible();
    expect(
      await screen.findByRole("link", { name: /^ben\s*Temporary password.*Member/ }),
    ).toBeVisible();

    core.recentPassword = false;
    await user.click(screen.getByRole("button", { name: "Add user" }));
    dialog = await screen.findByRole("dialog", { name: "Add a user" });
    await user.type(within(dialog).getByLabelText("Username"), "carla");
    await user.click(within(dialog).getByRole("radio", { name: /^Administrator/ }));
    await user.type(within(dialog).getByLabelText("Temporary password"), "lantern quay");
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));
    // Administrators need 15 characters.
    expect(await within(dialog).findByText("Use at least 15 characters.")).toBeVisible();
    await user.type(within(dialog).getByLabelText("Temporary password"), " away");
    await user.click(within(dialog).getByRole("button", { name: "Add user" }));

    const confirm = await screen.findByRole("dialog", { name: "Confirm it's you" });
    await user.type(
      within(confirm).getByLabelText("Your account password"),
      "a-long-test-passphrase",
    );
    await user.click(within(confirm).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("carla added")).toBeVisible();
    expect(core.users.find((u) => u.username === "carla")?.role).toBe("admin");
  });

  it("changes a member's role, disables, resets and deletes the account", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const ben = core.addUser({ username: "ben", password: "paper boats drift" });
    core.profilesOf(ben).push(core.makeProfile("Ben"));
    core.addSession(ben, { deviceName: "Ben's iPad", platform: "ipados" });
    const { container, router } = renderRoutes(routes, `/users/${ben.id}`);

    expect(await screen.findByRole("heading", { level: 1, name: "ben" })).toBeVisible();
    expect(await screen.findByText("Ben's iPad")).toBeVisible();
    expect(await screen.findByRole("button", { name: "Options for Ben" })).toBeVisible();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("radio", { name: /^Child account/ }));
    await user.click(screen.getByRole("button", { name: "Change role" }));
    expect(await screen.findByText("ben is now Child account")).toBeVisible();
    expect(ben.role).toBe("child");
    // Every profile of a child account becomes a kids profile.
    expect(await screen.findByText("Kids profile · All ages")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Disable" }));
    const disable = await screen.findByRole("alertdialog", { name: "Disable ben?" });
    await user.click(within(disable).getByRole("button", { name: "Disable" }));
    expect(await screen.findByText("ben is disabled")).toBeVisible();
    expect(ben.disabled).toBe(true);
    await waitFor(() => {
      expect(screen.queryByText("Ben's iPad")).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Set a temporary password" }));
    const reset = await screen.findByRole("dialog", { name: "Temporary password for ben" });
    await user.type(within(reset).getByLabelText("Temporary password"), "lantern harbour mist");
    await user.click(within(reset).getByRole("button", { name: "Set password" }));
    expect(await screen.findByText("ben chooses a new password at the next sign-in")).toBeVisible();
    expect(ben.passwordChangeRequired).toBe(true);

    await user.click(screen.getByRole("button", { name: "Delete account" }));
    const remove = await screen.findByRole("alertdialog", { name: "Delete ben?" });
    await user.click(within(remove).getByRole("button", { name: "Delete account" }));
    expect(await screen.findByText("ben deleted")).toBeVisible();
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/users");
    });
    expect(core.users.map((u) => u.username)).toEqual(["anna"]);
  });

  it("lets nobody change their own role or delete themselves", async () => {
    const core = installFakeCore();
    renderRoutes(routes, `/users/${annaOf(core).id}`);
    expect(await screen.findByRole("heading", { level: 1, name: "anna" })).toBeVisible();
    expect(
      await screen.findByText("You can't change your own role. Another owner can."),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Delete account" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Disable" })).not.toBeInTheDocument();
  });

  it("explains an account that no longer exists", async () => {
    installFakeCore();
    const { container } = renderRoutes(routes, "/users/0d5a3c1e-0000-4000-8000-000000000000");
    expect(
      await screen.findByRole("heading", { name: "This account no longer exists." }),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "All users" })).toBeVisible();
    await expectNoAxeViolations(container);
  });

  it("shows administrators that only an owner changes an owner", async () => {
    const core = new FakeCore({ signedIn: false });
    const anna = annaOf(core);
    const carla = core.addUser({ username: "carla", password: "x".repeat(16), role: "admin" });
    const profile = core.makeProfile("Carla");
    core.profilesOf(carla).push(profile);
    core.signIn(carla);
    core.activeProfile = profile.id;
    installFakeCore(core);
    renderRoutes(routes, `/users/${anna.id}`);

    expect(await screen.findByRole("heading", { level: 1, name: "anna" })).toBeVisible();
    expect(screen.getByText("Only an owner can change this account.")).toBeVisible();
    expect(screen.queryByRole("heading", { name: "Profiles" })).not.toBeInTheDocument();
    expect(core.requests).not.toContain(`GET /api/v1/users/${anna.id}/profiles`);
  });

  it("are not listed for members, and nothing is while a child profile is active", async () => {
    const core = new FakeCore({ signedIn: false });
    const ben = core.addUser({ username: "ben", password: "paper boats drift" });
    const own = core.makeProfile("Ben");
    const kids = core.makeProfile("Kids", { isChild: true });
    core.profilesOf(ben).push(own, kids);
    core.signIn(ben);
    core.activeProfile = own.id;
    installFakeCore(core);
    const { unmount } = renderRoutes(routes, "/users");

    expect(
      await screen.findByRole("heading", { name: "Only administrators can open this page" }),
    ).toBeVisible();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Profiles" })).toBeVisible();
    expect(within(nav).queryByRole("link", { name: "Users" })).not.toBeInTheDocument();
    unmount();

    core.activeProfile = kids.id;
    renderRoutes(routes, "/account/profiles");
    expect(
      await screen.findByRole("heading", { name: "Only administrators can open this page" }),
    ).toBeVisible();
    const kidsNav = screen.getByRole("navigation", { name: "Main" });
    expect(within(kidsNav).queryByRole("link", { name: "Profiles" })).not.toBeInTheDocument();
    expect(within(kidsNav).queryByRole("link", { name: "Devices" })).not.toBeInTheDocument();
  });
});
