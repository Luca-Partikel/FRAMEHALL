import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { routes } from "../../app/routes";
import { expectNoAxeViolations } from "../../test/axe";
import { installFakeCore } from "../../test/core-mock";
import { subscriptionItem } from "../../test/fake-media";
import { renderRoutes } from "../../test/render";

type User = ReturnType<typeof userEvent.setup>;

/** Picks an option of a Select: a button named by its value and then its label. */
async function choose(user: User, within_: HTMLElement, label: string, option: string) {
  await user.click(within(within_).getByRole("button", { name: new RegExp(`${label}$`) }));
  await user.click(await screen.findByRole("option", { name: option }));
}

describe("finding and downloading", () => {
  it("looks up a YouTube link and downloads it with a rights basis", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.media.provider("youtube").enabled = true;
    const library = core.media.addLibrary({
      name: "YouTube",
      kind: "videos",
      roots: ["/srv/framehall/media/YouTube"],
    });
    const { container } = renderRoutes(routes, "/");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    await user.click(await within(nav).findByRole("link", { name: "Sources" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Sources" })).toBeVisible();
    const tabs = screen.getByRole("navigation", { name: "Sources" });
    expect(within(tabs).getByRole("link", { name: "Find" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    await expectNoAxeViolations(container);

    // An address no provider takes is refused before anything is looked up.
    const link = screen.getByLabelText("Link");
    await user.type(link, "https://example.org/page.html");
    await user.click(screen.getByRole("button", { name: "Look up" }));
    expect(
      await screen.findByText(
        "No provider handles this link. Try a YouTube link or a direct link to a video or audio file.",
      ),
    ).toBeVisible();

    await user.clear(link);
    await user.type(link, "https://www.youtube.com/watch?v=cabin1");
    await user.click(screen.getByRole("button", { name: "Look up" }));
    const result = await screen.findByRole("heading", { name: "Building a cabin, part 1" });
    expect(result).toBeVisible();
    expect(screen.getByText("Needs a rights basis: say why you may store a copy.")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Download Building a cabin, part 1" }));
    const dialog = await screen.findByRole("dialog", { name: "Download" });
    // A library's import folder comes first.
    expect(within(dialog).getByRole("button", { name: /Save to/ })).toHaveTextContent(
      "Library YouTube",
    );
    await user.click(within(dialog).getByRole("radio", { name: /I have written permission/ }));
    await expectNoAxeViolations(container);
    await user.click(within(dialog).getByRole("button", { name: "Start download" }));

    expect(await screen.findByText("Downloading Building a cabin, part 1")).toBeVisible();
    expect(core.media.downloads[0]).toMatchObject({
      title: "Building a cabin, part 1",
      destination: "/srv/framehall/media/YouTube",
      libraryId: library.id,
      rightsBasis: "written_permission",
      rightsRecordedBy: "anna",
    });
  });

  it("names a provider that is off and why a provider refuses a link", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container } = renderRoutes(routes, "/sources");

    // YouTube is off by default: Core names it, and the owner gets a way to turn it on.
    const link = await screen.findByLabelText("Link");
    await user.type(link, "https://www.youtube.com/watch?v=cabin1");
    await user.click(screen.getByRole("button", { name: "Look up" }));
    expect(
      await screen.findByText("YouTube is turned off. Turn it on under Providers."),
    ).toBeVisible();
    expect(screen.getByRole("link", { name: "Open providers" })).toHaveAttribute(
      "href",
      "/sources/providers",
    );
    await expectNoAxeViolations(container);

    // YouTube's bot check is a lasting answer: no retry button.
    core.media.provider("youtube").enabled = true;
    core.media.holdTasks = true;
    await user.click(screen.getByRole("button", { name: "Look up" }));
    const blocked = await waitFor(() => {
      const task = core.media.tasks.at(-1);
      if (!task) throw new Error("no lookup yet");
      return task;
    });
    core.media.finishTask(blocked.id, "item_unavailable", "sign_in_required");
    expect(
      await screen.findByText(
        "YouTube is blocking this server right now and asks for a sign-in to prove the server is not a bot. FRAMEHALL never signs in to providers.",
        {},
        { timeout: 3000 },
      ),
    ).toBeVisible();
    expect(screen.getByRole("heading", { name: "The lookup didn't work" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    await expectNoAxeViolations(container);

    // Other failures can be tried again.
    await user.click(screen.getByRole("button", { name: "Look up" }));
    const slow = await waitFor(() => {
      const task = core.media.tasks.at(-1);
      if (!task || task.id === blocked.id) throw new Error("no new lookup yet");
      return task;
    });
    core.media.finishTask(slow.id, "timeout");
    // Lookups are polled every second.
    expect(
      await screen.findByRole("button", { name: "Try again" }, { timeout: 3000 }),
    ).toBeVisible();
  }, 15_000);

  it("offers broadcasters' programmes only once private copies are confirmed", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const { container } = renderRoutes(routes, "/sources");

    const search = await screen.findByLabelText("Search MediathekView");
    await user.type(search, "e");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(
      await screen.findByRole("heading", { name: "Tatort: Borowski und der Schatten" }),
    ).toBeVisible();
    expect(screen.getByText("Private copies are not confirmed for this server yet.")).toBeVisible();
    expect(screen.getByText("This provider only offers a link to it, no download.")).toBeVisible();
    expect(screen.queryByRole("button", { name: /^Download / })).toBeNull();
    expect(screen.getByText("Film list: MediathekView (https://mediathekview.de)")).toBeVisible();

    await user.click(screen.getByRole("link", { name: "Open providers" }));
    const section = await screen.findByRole("region", { name: "Private copies" });
    expect(within(section).getByRole("button", { name: "Confirm private use" })).toBeDisabled();
    await user.type(within(section).getByLabelText("Server's country"), "de");
    expect(within(section).getByLabelText("Server's country")).toHaveAccessibleDescription(
      "Germany",
    );
    await user.click(within(section).getByRole("button", { name: "Save country" }));
    expect(await screen.findByText("Country saved")).toBeVisible();
    expect(core.media.provider("mediathekview").config).toMatchObject({ server_country: "DE" });

    await user.click(within(section).getByRole("button", { name: "Confirm private use" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Confirm private use?" });
    expect(
      within(confirm).getByText("FRAMEHALL never bypasses geo-blocking or copy protection."),
    ).toBeVisible();
    await expectNoAxeViolations(container);
    await user.click(within(confirm).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Private copies confirmed")).toBeVisible();
    expect(
      await within(section).findByText(/^Confirmed by anna on .* for Germany\.$/),
    ).toBeVisible();
    expect(core.media.provider("mediathekview").confirmedBy).toBe("anna");

    await user.click(screen.getByRole("link", { name: "Find" }));
    await user.type(await screen.findByLabelText("Search MediathekView"), "Tatort");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(
      await screen.findByRole("button", { name: "Download Tatort: Borowski und der Schatten" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Download" });
    // Private copies need no rights basis, and no library takes them yet.
    expect(within(dialog).queryByRole("radiogroup", { name: "Rights basis" })).toBeNull();
    expect(
      within(dialog).getByText(
        "An import folder that belongs to no library is not offered. Add it to a library under Libraries.",
      ),
    ).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Start download" }));
    // Studio sends no destination for the downloads folder: Core refuses its path.
    expect(await screen.findByText("Downloading Tatort: Borowski und der Schatten")).toBeVisible();
    expect(core.media.downloads[0]).toMatchObject({
      destination: "/srv/framehall/downloads",
      rightsBasis: null,
    });
  });

  it("follows, pauses, resumes and cancels downloads", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.media.provider("youtube").enabled = true;
    renderRoutes(routes, "/sources");

    for (const id of ["cabin1", "cabin2"]) {
      const link = await screen.findByLabelText("Link");
      await user.clear(link);
      await user.type(link, `https://www.youtube.com/watch?v=${id}`);
      await user.click(screen.getByRole("button", { name: "Look up" }));
      await user.click(
        await screen.findByRole("button", { name: "Download Building a cabin, part 1" }),
      );
      const dialog = await screen.findByRole("dialog", { name: "Download" });
      await user.click(within(dialog).getByRole("radio", { name: /I hold the rights/ }));
      await user.click(within(dialog).getByRole("button", { name: "Start download" }));
      await waitFor(() => {
        expect(screen.queryByRole("dialog", { name: "Download" })).toBeNull();
      });
      if (id === "cabin1") core.media.finishDownload(core.media.downloads[0]?.id ?? "");
    }
    const running = core.media.downloads[1];
    if (!running) throw new Error("no download");
    core.media.progress(running.id, 250_000_000, 1_000_000_000);

    await user.click(screen.getByRole("link", { name: "Downloads" }));
    expect(
      await screen.findByRole("progressbar", { name: "Building a cabin, part 1" }),
    ).toHaveAttribute("aria-valuetext", "250 MB of 1 GB");
    expect(screen.getByText("Saved as Building a cabin, part 1.mp4")).toBeVisible();
    expect(screen.getAllByText("I hold the rights, recorded by anna")).toHaveLength(2);

    await user.click(screen.getByRole("button", { name: "Pause Building a cabin, part 1" }));
    expect(await screen.findByText("Paused Building a cabin, part 1")).toBeVisible();
    expect(running.state).toBe("paused");
    await user.click(
      await screen.findByRole("button", { name: "Resume Building a cabin, part 1" }),
    );
    expect(await screen.findByText("Resumed Building a cabin, part 1")).toBeVisible();

    await user.click(
      await screen.findByRole("button", { name: "Cancel Building a cabin, part 1" }),
    );
    const confirm = await screen.findByRole("alertdialog", {
      name: "Cancel Building a cabin, part 1?",
    });
    await user.click(within(confirm).getByRole("button", { name: "Cancel" }));
    expect(await screen.findByText("Cancelled Building a cabin, part 1")).toBeVisible();
    expect(running.state).toBe("cancelled");
    expect(
      await screen.findByRole("button", { name: "Try Building a cabin, part 1 again" }),
    ).toBeVisible();
  });
});

describe("providers", () => {
  it("tests a provider while it is off and turns it on after the password", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.recentPassword = false;
    const { container } = renderRoutes(routes, "/sources/providers");

    const youtube = await screen.findByRole("region", { name: "YouTube" });
    expect(within(youtube).getByText("Off")).toBeVisible();
    expect(
      within(youtube).getByText(
        "The test contacts the provider once, even while it is turned off.",
      ),
    ).toBeVisible();
    expect(within(youtube).getByRole("link", { name: /Terms of YouTube/ })).toHaveAttribute(
      "rel",
      "noreferrer",
    );
    await expectNoAxeViolations(container);

    await user.click(within(youtube).getByRole("button", { name: "Test connection" }));
    expect(await within(youtube).findByText("The test passed.")).toBeVisible();

    await user.click(within(youtube).getByRole("switch", { name: "Use YouTube" }));
    const password = await screen.findByRole("dialog", { name: "Confirm it's you" });
    await user.type(
      within(password).getByLabelText("Your account password"),
      "a-long-test-passphrase",
    );
    await user.click(within(password).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("YouTube is on")).toBeVisible();
    expect(core.media.provider("youtube").enabled).toBe(true);
    expect(within(youtube).getByRole("switch", { name: "Use YouTube" })).toBeChecked();
  });

  it("changes settings from the provider's schema", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    renderRoutes(routes, "/sources/providers");

    const section = await screen.findByRole("region", { name: "MediathekView" });
    await user.click(within(section).getByRole("button", { name: "Settings for MediathekView" }));
    const dialog = await screen.findByRole("dialog", { name: "Settings for MediathekView" });
    // The country is changed in the private-copy section only.
    expect(within(dialog).queryByLabelText(/Server_country|Server country/)).toBeNull();
    expect(within(dialog).getByRole("button", { name: /Programme index/ })).toHaveTextContent(
      "Film list on this server",
    );
    const hours = within(dialog).getByLabelText("Update every (hours)");
    await user.clear(hours);
    await user.type(hours, "500");
    await user.click(within(dialog).getByRole("button", { name: "Save settings" }));
    expect(await within(dialog).findByText("Enter a whole number from 1 to 168.")).toBeVisible();

    await user.clear(hours);
    await user.type(hours, "12");
    await user.type(within(dialog).getByLabelText("Channels"), "ARD, ZDF");
    await user.click(within(dialog).getByRole("button", { name: "Save settings" }));
    expect(await screen.findByText("Settings for MediathekView saved")).toBeVisible();
    expect(core.media.provider("mediathekview").config).toMatchObject({
      backend: "filmlist",
      refresh_interval_hours: 12,
      channels: ["ARD", "ZDF"],
      allow_local_network: false,
    });
  });

  it("shows administrators the rules without the owner's switches", async () => {
    const core = installFakeCore();
    const admin = core.addUser({
      username: "mila",
      password: "another-long-passphrase",
      role: "admin",
    });
    const profile = core.makeProfile("Mila");
    core.profilesOf(admin).push(profile);
    core.signIn(admin);
    core.activeProfile = profile.id;
    renderRoutes(routes, "/sources/providers");

    expect(
      await screen.findByText(
        "Only the owner can turn providers on and off or change their settings.",
      ),
    ).toBeVisible();
    expect(screen.queryAllByRole("switch")).toHaveLength(0);
    const copies = screen.getByRole("region", { name: "Private copies" });
    expect(within(copies).getByText("Only the owner can confirm private copies.")).toBeVisible();
    expect(within(copies).queryByRole("button")).toBeNull();
  });
});

describe("subscriptions", () => {
  it("adds a playlist subscription and picks an item from it", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.media.provider("youtube").enabled = true;
    const { container, router } = renderRoutes(routes, "/sources/subscriptions");

    expect(await screen.findByText("No subscriptions yet")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Add subscription" }));
    const dialog = await screen.findByRole("dialog", { name: "Add a subscription" });
    await choose(user, dialog, "Provider", "YouTube");
    await user.type(
      within(dialog).getByLabelText("Playlist link"),
      "https://www.youtube.com/watch?v=cabin1",
    );
    await user.type(within(dialog).getByLabelText("Name"), "Cabin");
    await user.click(within(dialog).getByRole("radio", { name: /I hold the rights/ }));
    await expectNoAxeViolations(container);
    await user.click(within(dialog).getByRole("button", { name: "Add subscription" }));
    expect(
      await within(dialog).findByText(
        "This is a different kind of link. A playlist needs a playlist link, a channel a channel link.",
      ),
    ).toBeVisible();

    const link = within(dialog).getByLabelText("Playlist link");
    await user.clear(link);
    await user.type(link, "https://www.youtube.com/playlist?list=PLcabin");
    await user.click(within(dialog).getByRole("button", { name: "Add subscription" }));
    expect(await screen.findByText("Cabin added")).toBeVisible();
    const subscription = core.media.subscriptions[0];
    if (!subscription) throw new Error("no subscription");
    expect(subscription).toMatchObject({
      kind: "playlist",
      importMode: "future",
      intervalMinutes: 360,
      rightsBasis: "rights_holder",
      destination: null,
    });
    expect(router.state.location.pathname).toBe(`/sources/subscriptions/${subscription.id}`);
    expect(await screen.findByRole("heading", { level: 2, name: "Cabin" })).toBeVisible();
    expect(screen.getByText("Checking for new items now.")).toBeVisible();

    // The check finds two items.
    subscription.items.push(
      subscriptionItem("Cabin, part 2", { state: "seen" }),
      subscriptionItem("Cabin, part 3", { state: "wanted" }),
    );
    subscription.checking = false;
    subscription.checks = 1;
    subscription.lastCheckedAt = "2026-12-08T09:35:00Z";
    expect(
      await screen.findByRole("heading", { level: 4, name: "Cabin, part 2" }, { timeout: 5000 }),
    ).toBeVisible();
    await expectNoAxeViolations(container);

    await user.click(screen.getByRole("button", { name: "Download Cabin, part 2" }));
    expect(await screen.findByText("Downloading Cabin, part 2")).toBeVisible();
    expect(core.media.downloads[0]).toMatchObject({
      title: "Cabin, part 2",
      subscriptionId: subscription.id,
      rightsBasis: "rights_holder",
    });
    await user.click(screen.getByRole("button", { name: "Skip Cabin, part 3" }));
    expect(await screen.findByText("Skipped Cabin, part 3")).toBeVisible();

    await choose(user, document.body, "Show", "Skipped");
    await waitFor(() => {
      expect(screen.queryByRole("heading", { level: 4, name: "Cabin, part 2" })).toBeNull();
    });
    expect(screen.getByRole("heading", { level: 4, name: "Cabin, part 3" })).toBeVisible();
  }, 15_000);

  it("pauses, changes and deletes a subscription", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.media.provider("youtube").enabled = true;
    core.media.addLibrary({
      name: "YouTube",
      kind: "videos",
      roots: ["/srv/framehall/media/YouTube"],
    });
    const subscription = core.media.addSubscription({
      name: "Lectures",
      destination: "/srv/framehall/media/YouTube",
      rightsBasis: "written_permission",
      rightsRecordedBy: "anna",
      lastError: "check_lost",
    });
    const { router } = renderRoutes(routes, "/sources/subscriptions");

    await user.click(await screen.findByRole("link", { name: /Lectures/ }));
    expect(await screen.findByRole("heading", { level: 2, name: "Lectures" })).toBeVisible();
    expect(
      screen.getByText(
        "Last problem: The last check was interrupted. The next one runs as planned.",
      ),
    ).toBeVisible();

    await user.click(screen.getByRole("switch", { name: "Check automatically" }));
    expect(await screen.findByText("Lectures paused")).toBeVisible();
    expect(subscription.enabled).toBe(false);
    expect(screen.getByRole("button", { name: "Check now" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Edit subscription" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit Lectures" });
    await choose(user, dialog, "Check", "Once a day");
    await choose(user, dialog, "Save to", "Downloads folder");
    await user.click(within(dialog).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Lectures saved")).toBeVisible();
    expect(subscription.intervalMinutes).toBe(1440);
    // The downloads folder is "no destination" for Core.
    expect(subscription.destination).toBeNull();
    expect(subscription.rightsBasis).toBe("written_permission");

    await user.click(screen.getByRole("button", { name: "Delete subscription" }));
    const confirm = await screen.findByRole("alertdialog", { name: "Delete Lectures?" });
    await user.click(within(confirm).getByRole("button", { name: "Delete subscription" }));
    expect(await screen.findByText("Lectures deleted")).toBeVisible();
    expect(core.media.subscriptions).toHaveLength(0);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/sources/subscriptions");
    });
  });
});
