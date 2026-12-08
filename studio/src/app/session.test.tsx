import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { expectNoAxeViolations } from "../test/axe";
import { FakeCore, installFakeCore } from "../test/core-mock";
import { setReducedMotion } from "../test/media";
import { renderRoutes } from "../test/render";
import { routes } from "./routes";

const OVERVIEW = { level: 1, name: "Living room" } as const;

/** A signed-in session without an active profile, with a second, PIN-protected profile. */
function coreWithKidsProfile() {
  const core = new FakeCore({ profileSelected: false });
  const anna = core.users[0];
  if (!anna) throw new Error("fake Core has no user");
  const profiles = core.profilesOf(anna);
  const own = profiles[0];
  if (!own) throw new Error("fake Core user has no profile");
  const kids = core.makeProfile("Kids", { pin: "2468", isChild: true });
  profiles.push(kids);
  installFakeCore(core);
  return { core, own, kids };
}

/** Enters the setup token and creates the administrator "anna". */
async function completeAdministratorSteps(
  user: ReturnType<typeof userEvent.setup>,
  core: FakeCore,
) {
  await user.type(await screen.findByLabelText("Setup token"), core.setupToken);
  await user.click(screen.getByRole("button", { name: "Continue" }));
  await user.type(await screen.findByLabelText("Username"), "anna");
  await user.type(screen.getByLabelText("Password"), "quiet lantern harbour");
  await user.type(screen.getByLabelText("Repeat the password"), "quiet lantern harbour");
  await user.click(screen.getByRole("button", { name: "Create account and sign in" }));
}

describe("first-run setup", () => {
  it("sends visitors to setup while the server has no administrator", async () => {
    installFakeCore({ setupRequired: true });
    const { router, container } = renderRoutes(routes, "/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Set up your server." }),
    ).toBeVisible();
    expect(router.state.location.pathname).toBe("/setup");
    await expectNoAxeViolations(container);
  });

  it("creates the administrator, signs in and opens Studio", async () => {
    const user = userEvent.setup();
    const core = installFakeCore({ setupRequired: true });
    renderRoutes(routes, "/setup");

    await user.type(await screen.findByLabelText("Setup token"), "fhs_wrong");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Create the administrator." }),
    ).toBeVisible();
    await user.type(screen.getByLabelText("Username"), "Anna");
    await user.type(screen.getByLabelText("Your name"), "Anna Weber");
    await user.type(screen.getByLabelText("Password"), "too short");
    await user.type(screen.getByLabelText("Repeat the password"), "too short");
    await user.click(screen.getByRole("button", { name: "Create account and sign in" }));
    expect(await screen.findByText("Use at least 15 characters.")).toBeVisible();
    expect(core.requests).not.toContain("POST /api/v1/setup");

    await user.clear(screen.getByLabelText("Password"));
    await user.type(screen.getByLabelText("Password"), "quiet lantern harbour");
    await user.clear(screen.getByLabelText("Repeat the password"));
    await user.type(screen.getByLabelText("Repeat the password"), "quiet lantern harbour");
    await user.click(screen.getByRole("button", { name: "Create account and sign in" }));

    // The wrong token sends the user back to the first step, with the account kept.
    const token = await screen.findByLabelText("Setup token");
    expect(token).toHaveAccessibleDescription(/This setup token is not valid/);
    await user.clear(token);
    await user.type(token, core.setupToken);
    await user.click(screen.getByRole("button", { name: "Continue" }));
    expect(screen.getByLabelText("Username")).toHaveValue("Anna");
    await user.click(screen.getByRole("button", { name: "Create account and sign in" }));

    // Signed in, the administrator names the server, starting from the configured name.
    expect(
      await screen.findByRole("heading", { level: 1, name: "Name your server." }),
    ).toBeVisible();
    expect(core.currentUser?.username).toBe("anna");
    expect(screen.getByText("First-run setup, step 3 of 3")).toBeVisible();
    const name = screen.getByLabelText("Server name");
    await waitFor(() => {
      expect(name).toHaveValue("Living room");
    });
    await user.clear(name);
    await user.type(name, "  Anna's   cinema ");
    await user.click(screen.getByRole("button", { name: "Finish setup" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Anna's cinema" })).toBeVisible();
    expect(core.settings.values.server_name).toBe("Anna's cinema");
    expect(core.activeProfile).not.toBeNull();
  });

  it("keeps the configured server name without saving it", async () => {
    const user = userEvent.setup();
    const core = installFakeCore({ setupRequired: true });
    renderRoutes(routes, "/setup");
    await completeAdministratorSteps(user, core);

    const name = await screen.findByLabelText("Server name");
    await waitFor(() => {
      expect(name).toHaveValue("Living room");
    });
    await user.click(screen.getByRole("button", { name: "Finish setup" }));

    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.requests).not.toContain("PATCH /api/v1/settings");
  });

  it("finishes setup when the server name cannot be saved", async () => {
    const user = userEvent.setup();
    const core = installFakeCore({ setupRequired: true });
    const { container } = renderRoutes(routes, "/setup");
    await completeAdministratorSteps(user, core);

    const name = await screen.findByLabelText("Server name");
    await waitFor(() => {
      expect(name).toHaveValue("Living room");
    });
    await expectNoAxeViolations(container);
    await user.clear(name);
    await user.click(screen.getByRole("button", { name: "Finish setup" }));
    expect(name).toHaveAccessibleDescription(/Fill in this field\./);
    expect(core.requests).not.toContain("PATCH /api/v1/settings");

    await user.type(name, "Den");
    core.state = "unreachable";
    await user.click(screen.getByRole("button", { name: "Finish setup" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("The name was not saved");
    expect(alert).toHaveTextContent("You can also name the server later in Settings.");

    core.state = "healthy";
    await user.click(within(alert).getByRole("button", { name: "Finish without saving the name" }));
    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.settings.values.server_name).toBeUndefined();
  });

  it("sends people to sign-in when the server is already set up", async () => {
    installFakeCore({ signedIn: false });
    const { router } = renderRoutes(routes, "/setup");
    expect(await screen.findByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(screen.getByRole("status")).toHaveTextContent("This server is already set up.");
  });
});

describe("sign-in", () => {
  it("signs in and returns to the page that was asked for", async () => {
    const user = userEvent.setup();
    const core = installFakeCore({ signedIn: false });
    const { router, container } = renderRoutes(routes, "/design-system");

    expect(await screen.findByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    expect(router.state.location.search).toBe("?next=%2Fdesign-system");
    await expectNoAxeViolations(container);

    await user.type(screen.getByLabelText("Username"), "anna");
    await user.type(screen.getByLabelText("Password"), "not the password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "The username or password is not correct.",
    );
    expect(screen.getByLabelText("Password")).toHaveValue("");

    await user.type(screen.getByLabelText("Password"), "a-long-test-passphrase");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(
      await screen.findByRole("heading", { level: 1, name: "Design system" }, { timeout: 5000 }),
    ).toBeVisible();
    expect(core.requests).toContain("POST /api/v1/auth/login");
  });

  it("explains a session that the server ended", async () => {
    const core = installFakeCore();
    core.sessionRevoked = true;
    renderRoutes(routes, "/");
    expect(await screen.findByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    expect(screen.getByRole("status")).toHaveTextContent("Your session has ended.");
  });

  it("asks for a new password when the current one is temporary", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const anna = core.currentUser;
    if (!anna) throw new Error("not signed in");
    anna.passwordChangeRequired = true;
    const { router } = renderRoutes(routes, "/");

    expect(
      await screen.findByRole("heading", { level: 1, name: "Choose your own password." }),
    ).toBeVisible();
    expect(router.state.location.pathname).toBe("/change-password");

    await user.type(screen.getByLabelText("Current password"), "wrong");
    await user.type(screen.getByLabelText("New password"), "a fresh long passphrase");
    await user.type(screen.getByLabelText("Repeat the new password"), "a fresh long passphrase");
    await user.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByLabelText("Current password")).toHaveAccessibleDescription(
      /This is not the current password/,
    );

    await user.type(screen.getByLabelText("Current password"), "a-long-test-passphrase");
    await user.click(screen.getByRole("button", { name: "Save and continue" }));
    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(anna.password).toBe("a fresh long passphrase");
  });

  it("signs out from the account menu", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { router } = renderRoutes(routes, "/");
    await screen.findByRole("heading", OVERVIEW);

    await user.click(await screen.findByRole("button", { name: /Anna/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Welcome back." })).toBeVisible();
    expect(router.state.location.pathname).toBe("/sign-in");
    expect(await screen.findByText("You are signed out.")).toBeVisible();
    expect(core.session).toBeNull();
  });

  it("ends the session at the server after the access cookie has expired", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    // The browser keeps the readable CSRF cookie (30 days) after the access cookie (15 minutes).
    document.cookie = "framehall_csrf=fhc_test; path=/";
    renderRoutes(routes, "/");
    await screen.findByRole("heading", OVERVIEW);
    core.accessExpired = true;

    await user.click(await screen.findByRole("button", { name: /Anna/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    expect(await screen.findByText("You are signed out.")).toBeVisible();
    expect(core.requests.filter((r) => r.startsWith("POST /api/v1/auth/"))).toEqual([
      "POST /api/v1/auth/logout",
      "POST /api/v1/auth/refresh",
      "POST /api/v1/auth/logout",
    ]);
    expect(core.session).toBeNull();
    expect(document.cookie).not.toContain("framehall_csrf");
  });

  it("says when the server could not end the session, and signs out again", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container } = renderRoutes(routes, "/");
    await screen.findByRole("heading", OVERVIEW);
    core.state = "unreachable";

    await user.click(await screen.findByRole("button", { name: /Anna/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Sign out" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Sign-out did not finish.");
    expect(alert).toHaveTextContent("your session may still be active on this device");
    expect(screen.queryByText("You are signed out.")).not.toBeInTheDocument();
    expect(core.session).not.toBeNull();
    await expectNoAxeViolations(container);

    await user.click(within(alert).getByRole("button", { name: "Sign out again" }));
    expect(await within(alert).findByText("Sign-out still did not finish.")).toBeVisible();

    core.state = "healthy";
    await user.click(within(alert).getByRole("button", { name: "Sign out again" }));
    expect(await screen.findByText("You are signed out.")).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(core.session).toBeNull();
  });
});

describe("profiles", () => {
  // These cover choosing and PINs; the hall's motion has its own tests (hall/hall.test.tsx).
  beforeEach(() => {
    setReducedMotion(true);
  });

  it("selects the only profile without asking", async () => {
    const core = installFakeCore({ profileSelected: false });
    renderRoutes(routes, "/");
    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.requests.some((r) => r.endsWith("/select"))).toBe(true);
  });

  it("asks who is watching and checks the PIN of protected profiles", async () => {
    const user = userEvent.setup();
    const { core, kids } = coreWithKidsProfile();
    const { container } = renderRoutes(routes, "/");

    const heading = await screen.findByRole("heading", { level: 1, name: "Who is watching?" });
    await waitFor(() => {
      expect(heading).toBeVisible();
    });
    const list = within(await screen.findByRole("list", { name: "Who is watching?" }));
    expect(list.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Anna",
      "Kids, PIN protected",
    ]);
    await expectNoAxeViolations(container);

    await user.click(list.getByRole("button", { name: /Kids/ }));
    const dialog = await screen.findByRole("form", { name: "Enter the PIN for Kids" });
    const pin = within(dialog).getByLabelText("PIN");
    // No button: the fourth digit starts the check, and Enter only explains a short PIN.
    expect(within(dialog).queryByRole("button", { name: "Open profile" })).not.toBeInTheDocument();
    await user.type(pin, "24{Enter}");
    expect(await within(dialog).findByText("Enter all 4 digits.")).toBeVisible();
    expect(core.requests.filter((r) => r.endsWith("/select"))).toHaveLength(0);
    await user.clear(pin);

    await user.type(pin, "1111");
    expect(await within(dialog).findByText("That PIN is not correct. Try again.")).toBeVisible();
    expect(pin).toHaveValue("");

    await user.type(pin, "2468");

    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.activeProfile).toBe(kids.id);
  });

  it("unlocks a locked profile with the account password", async () => {
    const user = userEvent.setup();
    const { core, kids } = coreWithKidsProfile();
    core.pinAttemptsBeforeLock = 2;
    renderRoutes(routes, "/");

    const list = within(await screen.findByRole("list", { name: "Who is watching?" }));
    await user.click(list.getByRole("button", { name: /Kids/ }));
    let dialog = await screen.findByRole("form", { name: "Enter the PIN for Kids" });
    await user.type(within(dialog).getByLabelText("PIN"), "1111");
    await within(dialog).findByText("That PIN is not correct. Try again.");
    await user.type(within(dialog).getByLabelText("PIN"), "2222");

    dialog = await screen.findByRole("form", { name: "Kids is locked" });
    await user.type(within(dialog).getByLabelText("Account password"), "wrong password");
    await user.click(within(dialog).getByRole("button", { name: "Unlock profile" }));
    expect(await within(dialog).findByText("That password is not correct.")).toBeVisible();
    await user.type(within(dialog).getByLabelText("Account password"), "a-long-test-passphrase");
    await user.click(within(dialog).getByRole("button", { name: "Unlock profile" }));

    dialog = await screen.findByRole("form", { name: "Enter the PIN for Kids" });
    await user.type(within(dialog).getByLabelText("PIN"), "2468");
    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(core.activeProfile).toBe(kids.id);
  });

  it("waits out a PIN rate limit instead of counting more tries toward the lock", async () => {
    const user = userEvent.setup();
    const { core, kids } = coreWithKidsProfile();
    core.pinAttemptsBeforeRateLimit = 1;
    core.pinRetryAfterSeconds = 1;
    renderRoutes(routes, "/");

    const list = within(await screen.findByRole("list", { name: "Who is watching?" }));
    await user.click(list.getByRole("button", { name: /Kids/ }));
    const dialog = within(await screen.findByRole("form", { name: "Enter the PIN for Kids" }));
    const pin = dialog.getByLabelText("PIN");
    await user.type(pin, "1111");
    await dialog.findByText("That PIN is not correct. Try again.");
    await user.type(pin, "2222");

    const alert = await dialog.findByRole("alert");
    expect(alert).toHaveTextContent("Too many attempts");
    expect(alert).toHaveTextContent(/You can try again at .+\. Until then, every try would count/);
    // Read-only, not disabled: focus stays in the entry while it waits.
    expect(pin).toHaveAttribute("readonly");
    expect(pin).toHaveFocus();
    await user.type(pin, "2468");
    expect(core.requests.filter((r) => r.endsWith("/select"))).toHaveLength(2);
    expect(kids.locked).toBe(false);

    await waitFor(
      () => {
        expect(pin).not.toHaveAttribute("readonly");
      },
      { timeout: 2000 },
    );
    expect(dialog.queryByRole("alert")).not.toBeInTheDocument();
    core.pinAttemptsBeforeRateLimit = null;
    await user.type(pin, "2468");
    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
  });

  it("switches profiles from the account menu and can keep the current one", async () => {
    const user = userEvent.setup();
    const { core, own } = coreWithKidsProfile();
    core.activeProfile = own.id;
    const { router } = renderRoutes(routes, "/");
    await screen.findByRole("heading", OVERVIEW);

    await user.click(await screen.findByRole("button", { name: /Anna/ }));
    await user.click(await screen.findByRole("menuitem", { name: "Switch profile" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Who is watching?" }),
    ).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Anna, current profile" })).toHaveFocus();

    await user.click(screen.getByRole("button", { name: "Keep the current profile" }));
    expect(await screen.findByRole("heading", OVERVIEW)).toBeVisible();
    expect(router.state.location.pathname).toBe("/");
  });
});
