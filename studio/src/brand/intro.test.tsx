import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { routes } from "../app/routes";
import { expectNoAxeViolations } from "../test/axe";
import { installFakeCore } from "../test/core-mock";
import { setReducedMotion } from "../test/media";
import { renderRoutes } from "../test/render";
import { isStartPreferenceOn, setStartPreference } from "./preferences";

type User = ReturnType<typeof userEvent.setup>;

/**
 * Signs in an account that must change its password first: Studio opens on the password
 * change, with the intro over it. (Sessions that choose a profile next play the intro in the
 * profile hall: pages/auth/hall/hall.test.tsx.)
 */
async function signIn(user: User) {
  const core = installFakeCore({ signedIn: false });
  const anna = core.users[0];
  if (anna) anna.passwordChangeRequired = true;
  const view = renderRoutes(routes, "/");
  await screen.findByRole("heading", { level: 1, name: "Welcome back." });
  await user.type(screen.getByLabelText("Username"), "anna");
  await user.type(screen.getByLabelText("Password"), "a-long-test-passphrase");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return view;
}

const introGone = () =>
  waitFor(() => {
    expect(screen.queryByRole("dialog", { name: "Intro" })).not.toBeInTheDocument();
  });

describe("intro after sign-in", () => {
  it("plays after sign-in with the page behind it inert, and ends with Skip", async () => {
    setStartPreference("intro", true);
    const user = userEvent.setup();
    const { container } = await signIn(user);

    const intro = await screen.findByRole("dialog", { name: "Intro" });
    const skip = within(intro).getByRole("button", { name: "Skip intro" });
    await waitFor(() => {
      expect(skip).toHaveFocus();
    });
    expect(intro.querySelector("video")).not.toBeNull();
    const page = container.querySelector("[inert]");
    expect(page).not.toBeNull();
    expect(page).not.toContainElement(intro);
    await expectNoAxeViolations(intro);

    await user.click(skip);
    await introGone();
    expect(container.querySelector("[inert]")).toBeNull();
  });

  it("ends with Escape", async () => {
    setStartPreference("intro", true);
    const user = userEvent.setup();
    await signIn(user);

    await screen.findByRole("dialog", { name: "Intro" });
    await user.keyboard("{Escape}");
    await introGone();
  });

  it("shows a still image instead of the video with reduced motion, and ends by itself", async () => {
    setStartPreference("intro", true);
    setReducedMotion(true);
    const user = userEvent.setup();
    await signIn(user);

    const intro = await screen.findByRole("dialog", { name: "Intro" });
    expect(intro.querySelector("video")).toBeNull();
    expect(intro.querySelector("img")).not.toBeNull();
    await waitFor(
      () => {
        expect(screen.queryByRole("dialog", { name: "Intro" })).not.toBeInTheDocument();
      },
      { timeout: 6000 },
    );
  }, 10_000);

  it("does not play when turned off", async () => {
    const user = userEvent.setup();
    const { router } = await signIn(user);

    await waitFor(() => {
      expect(router.state.location.pathname).not.toBe("/sign-in");
    });
    expect(screen.queryByRole("dialog", { name: "Intro" })).not.toBeInTheDocument();
  });
});

describe("start settings in the account menu", () => {
  it("turns the intro and the start sound off and on for this browser", async () => {
    setStartPreference("intro", true);
    setStartPreference("sound", true);
    const user = userEvent.setup();
    installFakeCore();
    renderRoutes(routes, "/");
    await screen.findByRole("heading", { level: 1, name: "Living room" });

    await user.click(await screen.findByRole("button", { name: /Anna/ }));
    const intro = await screen.findByRole("menuitemcheckbox", { name: "Play the intro" });
    const sound = screen.getByRole("menuitemcheckbox", { name: "Play the start sound" });
    expect(intro).toHaveAttribute("aria-checked", "true");
    expect(sound).toHaveAttribute("aria-checked", "true");

    await user.click(intro);
    expect(isStartPreferenceOn("intro")).toBe(false);
    expect(isStartPreferenceOn("sound")).toBe(true);
    expect(window.localStorage.getItem("framehall.start-intro")).toBe("off");
    // The menu stays open for the other setting.
    expect(intro).toHaveAttribute("aria-checked", "false");

    await user.click(sound);
    expect(isStartPreferenceOn("sound")).toBe(false);
    await user.click(intro);
    expect(isStartPreferenceOn("intro")).toBe(true);
  });
});
