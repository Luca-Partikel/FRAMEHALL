import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { routes } from "../../../app/routes";
import { setStartPreference } from "../../../brand/preferences";
import { expectNoAxeViolations } from "../../../test/axe";
import { FakeCore, installFakeCore } from "../../../test/core-mock";
import { setReducedMotion } from "../../../test/media";
import { renderRoutes } from "../../../test/render";

const OVERVIEW = { level: 1, name: "Living room" } as const;
type User = ReturnType<typeof userEvent.setup>;

/** Signed out, with Anna's own profile plus the named extra ones. */
function core(...extra: string[]) {
  const fake = new FakeCore({ signedIn: false });
  const anna = fake.users[0];
  if (!anna) throw new Error("fake Core has no user");
  const profiles = fake.profilesOf(anna);
  for (const name of extra) profiles.push(fake.makeProfile(name));
  installFakeCore(fake);
  return fake;
}

async function signIn(user: User) {
  const view = renderRoutes(routes, "/");
  await screen.findByRole("heading", { level: 1, name: "Welcome back." });
  await user.type(screen.getByLabelText("Username"), "anna");
  await user.type(screen.getByLabelText("Password"), "a-long-test-passphrase");
  await user.keyboard("{Enter}");
  return view;
}

const focusedTile = () =>
  waitFor(
    () => {
      const active = document.activeElement;
      expect(active?.closest("ul")).toBeTruthy();
      return active?.getAttribute("aria-label");
    },
    { timeout: 3000 },
  );

describe("profile hall", () => {
  it("plays the intro into the profiles after sign-in; any key skips it", async () => {
    setStartPreference("intro", true);
    const user = userEvent.setup();
    core("Kids");
    const { container } = await signIn(user);

    const skip = await screen.findByRole("button", { name: "Skip intro" });
    await waitFor(() => {
      expect(skip).toHaveFocus();
    });
    expect(container.querySelector("video")).not.toBeNull();
    // Until the profiles arrive, the picker behind the intro can be neither used nor read.
    const heading = screen.getByRole("heading", { level: 1, hidden: true });
    expect(heading.closest("[inert]")).not.toBeNull();
    expect(screen.queryByRole("dialog", { name: "Intro" })).not.toBeInTheDocument();

    await user.keyboard("a");
    expect(await focusedTile()).toBe("Anna");
    expect(screen.queryByRole("button", { name: "Skip intro" })).not.toBeInTheDocument();
    expect(container.querySelector("[inert]")).toBeNull();
    expect(screen.getByRole("list", { name: "Who is watching?" })).toBeInTheDocument();
    expect(container.querySelector("svg path.stroke-accent")?.getAttribute("d")).toMatch(/^M/);
    await expectNoAxeViolations(container);
  });

  it("moves between profiles with the arrow keys and opens the chosen one's door", async () => {
    const user = userEvent.setup();
    const fake = core("Kids", "Ben");
    const { router } = await signIn(user);

    expect(await focusedTile()).toBe("Anna");
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toHaveAccessibleName("Kids");
    await user.keyboard("{ArrowRight}{ArrowRight}");
    expect(document.activeElement).toHaveAccessibleName("Ben");
    await user.keyboard("{ArrowLeft}{ArrowDown}");
    expect(document.activeElement).toHaveAccessibleName("Kids");

    await user.keyboard("{Enter}");
    // The door opens to the screen first, then Studio follows.
    await waitFor(() => {
      expect(fake.requests.some((r) => r.endsWith("/select"))).toBe(true);
    });
    expect(router.state.location.pathname).toBe("/profiles");
    expect(await screen.findByRole("heading", OVERVIEW, { timeout: 3000 })).toBeVisible();
    const kids = fake.users[0] && fake.profilesOf(fake.users[0])[1];
    expect(fake.activeProfile).toBe(kids?.id);
  });

  it("opens the only profile's doorway at the end of the intro", async () => {
    setStartPreference("intro", true);
    const user = userEvent.setup();
    const fake = core();
    const { router } = await signIn(user);

    await screen.findByRole("button", { name: "Skip intro" });
    expect(router.state.location.pathname).toBe("/profiles");
    await user.keyboard("{Escape}");
    expect(await screen.findByRole("heading", OVERVIEW, { timeout: 4000 })).toBeVisible();
    expect(fake.activeProfile).not.toBeNull();
    // No profiles to choose from: the picker never showed.
    expect(fake.requests.filter((r) => r.endsWith("/select"))).toHaveLength(1);
  });

  it("shows the still image and puts the profiles in place with reduced motion", async () => {
    setStartPreference("intro", true);
    setReducedMotion(true);
    const user = userEvent.setup();
    core("Kids");
    const { container } = await signIn(user);

    const skip = await screen.findByRole("button", { name: "Skip intro" });
    expect(container.querySelector("video")).toBeNull();
    expect(container.querySelector("img")).not.toBeNull();
    await user.click(skip);

    expect(await focusedTile()).toBe("Anna");
    const list = within(screen.getByRole("list", { name: "Who is watching?" }));
    expect(list.getAllByRole("button")).toHaveLength(2);
  });
});
