import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { routes } from "../../app/routes";
import { expectNoAxeViolations } from "../../test/axe";
import { installFakeCore } from "../../test/core-mock";
import { candidate } from "../../test/fake-media";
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

describe("library folders", () => {
  it("keeps the entries of an empty folder until the administrator removes them", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.recentPassword = false;
    const library = core.media.addLibrary({
      name: "Filme",
      roots: ["/srv/framehall/media/Filme", "/srv/framehall/media/Filme/Klassiker"],
      itemCount: 5,
      rootProblems: [
        { path: "/srv/framehall/media/Filme", problem: "empty", items: 3 },
        { path: "/srv/framehall/media/Filme/Klassiker", problem: "unavailable", items: 2 },
      ],
    });
    const { container } = renderRoutes(routes, `/libraries/${library.id}`);

    const folders = await screen.findByRole("region", { name: "Folders" });
    expect(within(folders).getByText("Folder is empty, entries kept")).toBeVisible();
    expect(
      within(folders).getByText(
        "FRAMEHALL keeps 3 entries from this folder in case the folder is only unreachable for now, for example a network share that isn't mounted.",
      ),
    ).toBeVisible();
    expect(within(folders).getByText("Folder can't be reached, entries kept")).toBeVisible();
    // An unreachable folder is never emptied from Studio.
    expect(within(folders).getAllByRole("button", { name: /^Remove the entries of/ })).toHaveLength(
      1,
    );
    await expectNoAxeViolations(container);

    await user.click(
      within(folders).getByRole("button", {
        name: "Remove the entries of /srv/framehall/media/Filme",
      }),
    );
    const confirm = await screen.findByRole("alertdialog", {
      name: "Remove the entries of this folder?",
    });
    expect(
      within(confirm).getByText(
        /^3 entries leave FRAMEHALL with their watch progress.*If this is a network share, mount it first\.$/,
      ),
    ).toBeVisible();
    await user.click(within(confirm).getByRole("button", { name: "Remove entries" }));
    const password = await screen.findByRole("dialog", { name: "Confirm it's you" });
    await user.type(
      within(password).getByLabelText("Your account password"),
      "a-long-test-passphrase",
    );
    await user.click(within(password).getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Scanning Filme to remove the entries")).toBeVisible();
    expect(library.removeWhenEmpty).toEqual(["/srv/framehall/media/Filme"]);

    core.media.finishScan(library.id);
    await waitFor(
      () => {
        expect(within(folders).queryByText("Folder is empty, entries kept")).toBeNull();
      },
      { timeout: 5000 },
    );
    expect(within(folders).getByText("Folder can't be reached, entries kept")).toBeVisible();
    expect(screen.getByText("Films · 2 films")).toBeVisible();
  }, 15_000);
});

describe("matching titles", () => {
  it("confirms an uncertain match and picks another entry by its link", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const library = core.media.addLibrary({ name: "Filme", roots: ["/srv/framehall/media/Filme"] });
    const matrix = core.media.addTitle({
      libraryId: library.id,
      title: "Matrix",
      year: 1999,
      metadataState: "needs_confirmation",
      candidates: [
        candidate("The Matrix", "603", {
          year: 1999,
          score: 0.71,
          overview: "A hacker learns what the world really is.",
        }),
        candidate("The Matrix Reloaded", "604", { year: 2003, score: 0.52 }),
      ],
    });
    const unknown = core.media.addTitle({ libraryId: library.id, title: "Urlaub 2019" });
    core.media.addTitle({
      libraryId: library.id,
      title: "Heat",
      metadataState: "matched",
      provider: "tmdb",
      providerId: "949",
    });
    const { container } = renderRoutes(routes, `/libraries/${library.id}`);

    const section = await screen.findByRole("region", { name: "Titles to check" });
    expect(await within(section).findByRole("heading", { name: "Matrix (1999)" })).toBeVisible();
    expect(within(section).getByText("Needs your check")).toBeVisible();
    expect(within(section).getByText("No match found")).toBeVisible();
    expect(within(section).queryByRole("heading", { name: "Heat" })).toBeNull();
    await expectNoAxeViolations(container);

    // The best entry is chosen; Core applies it in a job.
    await user.click(
      within(section).getByRole("button", { name: "Check match for Matrix (1999)" }),
    );
    const dialog = await screen.findByRole("dialog", { name: "Match Matrix" });
    const best = await within(dialog).findByRole("radio", { name: /^The Matrix \(1999\)/ });
    expect(best).toBeChecked();
    expect(within(dialog).getByText("TMDB · 71 % fit")).toBeVisible();
    expect(within(dialog).getByText("A hacker learns what the world really is.")).toBeVisible();
    await expectNoAxeViolations(container);
    await user.click(within(dialog).getByRole("button", { name: "Use this entry" }));
    expect(await screen.findByText("Fetching details for Matrix")).toBeVisible();
    expect(await screen.findByText("Matrix is matched", {}, { timeout: 5000 })).toBeVisible();
    expect(matrix).toMatchObject({ metadataState: "matched", provider: "tmdb", providerId: "603" });
    await waitFor(() => {
      expect(within(section).queryByRole("heading", { name: "Matrix (1999)" })).toBeNull();
    });

    // Nothing found: the administrator pastes the entry's link.
    await user.click(within(section).getByRole("button", { name: "Check match for Urlaub 2019" }));
    const other = await screen.findByRole("dialog", { name: "Match Urlaub 2019" });
    expect(
      await within(other).findByText(
        "FRAMEHALL found no entry for this title. Search for it, or paste the link of its page at TMDB or TVmaze.",
      ),
    ).toBeVisible();
    expect(within(other).getByRole("radio", { name: /^Another entry/ })).toBeChecked();
    const link = within(other).getByLabelText("Link or TMDB ID");
    await user.type(link, "https://www.themoviedb.org/tv/1399-game-of-thrones");
    await user.click(within(other).getByRole("button", { name: "Use this entry" }));
    expect(
      await within(other).findByText("This link is for a series. Paste the link of a film."),
    ).toBeVisible();
    await user.clear(link);
    await user.type(link, "https://www.themoviedb.org/movie/550-fight-club?language=de");
    await user.click(within(other).getByRole("button", { name: "Use this entry" }));
    expect(await screen.findByText("Urlaub 2019 is matched", {}, { timeout: 5000 })).toBeVisible();
    expect(unknown).toMatchObject({ metadataState: "matched", providerId: "550" });
    expect(await within(section).findByText("Every film and series is matched.")).toBeVisible();
  }, 15_000);

  it("searches the providers by title and year", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    const library = core.media.addLibrary({ name: "Filme", roots: ["/srv/framehall/media/Filme"] });
    const boot = core.media.addTitle({ libraryId: library.id, title: "boot.1981.dc" });
    core.media.searchResults = [
      candidate("Das Boot", "387", { year: 1981, score: 0.93, original_title: "Das Boot" }),
      candidate("Das Boot", "1003", { year: 1985, score: 0.4 }),
    ];
    const { container } = renderRoutes(routes, `/libraries/${library.id}`);

    await user.click(await screen.findByRole("button", { name: "Check match for boot.1981.dc" }));
    const dialog = await screen.findByRole("dialog", { name: "Match boot.1981.dc" });
    const title = await within(dialog).findByLabelText("Title");
    expect(title).toHaveValue("boot.1981.dc");
    await user.clear(title);
    await user.type(title, "Das Boot");
    const year = within(dialog).getByLabelText("Year (optional)");
    await user.type(year, "81");
    await user.click(within(dialog).getByRole("button", { name: "Search" }));
    expect(
      await within(dialog).findByText("Enter a year from 1800 to 2200, like 1999."),
    ).toBeVisible();
    await user.clear(year);
    await user.type(year, "1981");
    await user.click(within(dialog).getByRole("button", { name: "Search" }));
    const found = await within(dialog).findByRole("radio", { name: /^Das Boot \(1981\)/ });
    expect(found).toBeChecked();
    expect(within(dialog).queryByRole("radio", { name: /^Das Boot \(1985\)/ })).toBeNull();
    await expectNoAxeViolations(container);
    await user.click(within(dialog).getByRole("button", { name: "Use this entry" }));
    expect(await screen.findByText("boot.1981.dc is matched", {}, { timeout: 5000 })).toBeVisible();
    expect(boot).toMatchObject({ metadataState: "matched", providerId: "387", title: "Das Boot" });
  }, 15_000);

  it("says when no metadata provider is set up", async () => {
    const user = userEvent.setup();
    const core = installFakeCore();
    core.media.metadataProviders = [];
    const library = core.media.addLibrary({
      name: "Serien",
      kind: "shows",
      roots: ["/srv/framehall/media/Serien"],
    });
    core.media.addTitle({
      libraryId: library.id,
      kind: "show",
      title: "Dark",
      metadataState: "needs_confirmation",
      candidates: [candidate("Dark", "70523", { media_type: "show", year: 2017 })],
    });
    renderRoutes(routes, `/libraries/${library.id}`);

    await user.click(await screen.findByRole("button", { name: "Check match for Dark" }));
    const dialog = await screen.findByRole("dialog", { name: "Match Dark" });
    await user.click(await within(dialog).findByRole("button", { name: "Use this entry" }));
    expect(
      await within(dialog).findByText(
        "No metadata provider is set up on this server. Add a TMDB key to look titles up.",
      ),
    ).toBeVisible();
  });
});
