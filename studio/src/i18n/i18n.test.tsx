import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiProblem, describeError, NetworkError } from "../api/problem";
import { routes } from "../app/routes";
import { expectNoAxeViolations } from "../test/axe";
import { FakeCore, installFakeCore } from "../test/core-mock";
import { renderRoutes } from "../test/render";
import { formatters } from "./format";
import { chooseLanguage, i18n } from "./index";
import { formatLocale, languageChoice, resetLanguageChoice, systemLanguage } from "./languages";

function preferLanguages(...tags: string[]) {
  vi.spyOn(navigator, "languages", "get").mockReturnValue(tags);
  vi.spyOn(navigator, "language", "get").mockReturnValue(tags[0] ?? "");
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("language of the device", () => {
  it("takes the first language Studio has, with the device's own locale for formats", () => {
    preferLanguages("fr-FR", "de-AT", "en-GB");
    expect(systemLanguage()).toBe("de");
    expect(formatLocale("de")).toBe("de-AT");
    expect(formatLocale("en")).toBe("en-GB");

    preferLanguages("fr-FR");
    expect(systemLanguage()).toBe("en");
    expect(formatLocale("en")).toBe("en-US");
    expect(formatLocale("de")).toBe("de-DE");
  });

  it("formats times and shares the way the language writes them", () => {
    preferLanguages("de-DE");
    const german = formatters("de");
    const evening = new Date(2026, 11, 8, 20, 15);
    expect(german.time(evening)).toBe("20:15");
    expect(german.percent(0.62)).toBe("62 %");
    preferLanguages("en-US");
    expect(formatters("en").percent(0.62)).toBe("62%");
  });
});

describe("choosing a language", () => {
  it("switches Studio, the page language and the stored choice", async () => {
    installFakeCore();
    const { container } = renderRoutes(routes, "/");
    await screen.findByRole("heading", { level: 1, name: "Living room" });
    expect(document.documentElement.lang).toBe("en");

    chooseLanguage("de");
    const nav = await screen.findByRole("navigation", { name: "Hauptnavigation" });
    expect(within(nav).getByRole("link", { name: "Übersicht" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(document.documentElement.lang).toBe("de");
    await waitFor(() => {
      expect(document.title).toBe("Übersicht · FRAMEHALL Studio");
    });
    expect(window.localStorage.getItem("framehall.language")).toBe("de");
    expect(screen.getByRole("heading", { level: 2, name: "Zustand" })).toBeVisible();
    await expectNoAxeViolations(container);

    chooseLanguage("system");
    expect(window.localStorage.getItem("framehall.language")).toBeNull();
    expect(languageChoice()).toBe("system");
  });

  it("offers the languages in the account menu, each under its own name", async () => {
    const user = userEvent.setup();
    installFakeCore();
    renderRoutes(routes, "/");
    await screen.findByRole("heading", { level: 1, name: "Living room" });

    await user.click(await screen.findByRole("button", { name: /Anna/ }));
    const system = await screen.findByRole("menuitemradio", { name: "Same as this device" });
    expect(system).toHaveAttribute("aria-checked", "true");
    const german = screen.getByRole("menuitemradio", { name: "Deutsch" });
    expect(within(german).getByText("Deutsch")).toHaveAttribute("lang", "de");

    await user.click(german);
    expect(await screen.findByRole("navigation", { name: "Hauptnavigation" })).toBeInTheDocument();
    expect(window.localStorage.getItem("framehall.language")).toBe("de");
  });

  it("offers the language before sign-in and keeps it after a reload", async () => {
    const user = userEvent.setup();
    installFakeCore(new FakeCore({ signedIn: false }));
    const first = renderRoutes(routes, "/sign-in");
    await screen.findByRole("heading", { level: 1, name: "Welcome back." });

    await user.click(screen.getByRole("button", { name: "Language: English" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "Deutsch" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Willkommen zurück." }),
    ).toBeVisible();
    expect(screen.getByRole("textbox", { name: "Benutzername" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sprache: Deutsch" })).toBeInTheDocument();
    await expectNoAxeViolations(first.container);
    first.unmount();

    // A new page load reads the stored choice.
    resetLanguageChoice();
    await i18n.changeLanguage("en");
    expect(languageChoice()).toBe("de");
  });
});

describe("German", () => {
  it("names the profiles and asks for the PIN in German", async () => {
    const user = userEvent.setup();
    chooseLanguage("de");
    const core = new FakeCore({ profileSelected: false });
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    core.profilesOf(anna).push(core.makeProfile("Kids", { pin: "2468", isChild: true }));
    installFakeCore(core);
    const { container } = renderRoutes(routes, "/");

    const list = within(await screen.findByRole("list", { name: "Wer schaut gerade?" }));
    expect(list.getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Anna",
      "Kids, mit PIN geschützt",
    ]);
    await user.click(list.getByRole("button", { name: "Kids, mit PIN geschützt" }));
    const form = await screen.findByRole("form", { name: "PIN für Kids eingeben" });
    expect(form).toHaveTextContent("Dieses Profil ist mit einer 4-stelligen PIN geschützt.");
    await user.type(within(form).getByLabelText("PIN"), "1111");
    expect(
      await within(form).findByText("Diese PIN stimmt nicht. Versuch es noch einmal."),
    ).toBeVisible();
    await expectNoAxeViolations(container);
  });

  it("explains errors in German and leaves Core's English details out", () => {
    chooseLanguage("de");
    expect(describeError(new NetworkError()).title).toBe("Studio erreicht den Server nicht");
    const problem = new ApiProblem({
      status: 422,
      code: "validation_error",
      title: "Unprocessable Content",
      detail: "display_name is too long",
    });
    expect(describeError(problem)).toEqual({
      title: "Der Server hat das abgelehnt",
      description: "Prüf deine Angaben und versuch es noch einmal.",
      code: "validation_error",
    });
    const limited = new ApiProblem({
      status: 429,
      code: "rate_limited",
      title: "Too Many Requests",
      retryAfterSeconds: 1,
    });
    expect(describeError(limited).description).toBe("Versuch es in 1 Sekunde noch einmal.");

    chooseLanguage("en");
    expect(describeError(problem).description).toBe("display_name is too long");
  });
});
