import { type Page, type TestInfo } from "@playwright/test";

import { candidate } from "../src/test/fake-media";
import { expectNoAxeViolations, expectNoHorizontalOverflow } from "./checks";
import { expect, test } from "./fixtures";

/** German words run long: every German screen must still fit and pass axe. */
async function expectGermanScreenFits(page: Page) {
  await expect(page.locator("html")).toHaveAttribute("lang", "de");
  await expectNoAxeViolations(page);
  await expectNoHorizontalOverflow(page);
}

/** The account menu's button, wherever the layout puts it. */
function accountButton(page: Page, testInfo: TestInfo) {
  const name = testInfo.project.name === "desktop" ? "Anna anna · Eigentümer" : "Konto: Anna";
  return page.getByRole("button", { name, exact: true });
}

test.describe("on a German device", () => {
  test.use({ locale: "de-DE" });

  test.describe("first-run setup", () => {
    test.use({ coreOptions: { setupRequired: true } });

    test("speaks German from the first screen", async ({ page, core }) => {
      await page.goto("/");
      await expect(
        page.getByRole("heading", { level: 1, name: "Richte deinen Server ein." }),
      ).toBeVisible();
      await expect(page.getByText("Ersteinrichtung, Schritt 1 von 3")).toBeVisible();
      await expectGermanScreenFits(page);

      // An empty required field speaks Studio's language, not the browser's.
      await page.getByRole("button", { name: "Weiter" }).click();
      await expect(page.getByText("Füll dieses Feld aus.")).toBeVisible();
      await page.getByLabel("Einrichtungscode").fill(core.setupToken);
      await page.getByRole("button", { name: "Weiter" }).click();
      await expect(
        page.getByRole("heading", { level: 1, name: "Leg den Administrator an." }),
      ).toBeVisible();
      await page.getByLabel("Passwort", { exact: true }).fill("kurz");
      await page.getByRole("button", { name: "Konto erstellen und anmelden" }).click();
      await expect(page.getByText("Nutze mindestens 15 Zeichen.")).toBeVisible();
      await expectGermanScreenFits(page);

      await page.getByLabel("Benutzername").fill("anna");
      await page.getByLabel("Passwort", { exact: true }).fill("quiet lantern harbour");
      await page.getByLabel("Passwort wiederholen").fill("quiet lantern harbour");
      await page.getByRole("button", { name: "Konto erstellen und anmelden" }).click();
      await expect(
        page.getByRole("heading", { level: 1, name: "Gib deinem Server einen Namen." }),
      ).toBeVisible();
      await expect(page.getByText("Ersteinrichtung, Schritt 3 von 3")).toBeVisible();
      await expect(page.getByLabel("Servername")).toHaveValue("Living room");
      await expectGermanScreenFits(page);
      await page.getByLabel("Servername").fill("Wohnzimmer");
      await page.getByRole("button", { name: "Einrichtung abschließen" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Wohnzimmer" })).toBeVisible();
    });
  });

  test.describe("sign-in and profiles", () => {
    test.use({ coreOptions: { signedIn: false } });

    test("signs in, asks for the PIN and opens Studio in German", async ({ page, core }) => {
      const anna = core.users[0];
      if (!anna) throw new Error("fake Core has no user");
      const kids = core.makeProfile("Kids", { pin: "2468", isChild: true });
      core.profilesOf(anna).push(kids);

      await page.goto("/");
      await expect(
        page.getByRole("heading", { level: 1, name: "Willkommen zurück." }),
      ).toBeVisible();
      await expectGermanScreenFits(page);
      await page.getByRole("textbox", { name: "Benutzername" }).fill("anna");
      const password = page.getByLabel("Passwort", { exact: true });
      await password.fill("a-long-test-passphrase");
      await password.press("Enter");

      await expect(
        page.getByRole("heading", { level: 1, name: "Wer schaut gerade?" }),
      ).toBeVisible();
      await expect(page.locator("[data-motion]")).toHaveAttribute("data-motion", "idle");
      await expectGermanScreenFits(page);

      await page.getByRole("button", { name: "Kids, mit PIN geschützt" }).click();
      const form = page.getByRole("form", { name: "PIN für Kids eingeben" });
      await expect(form.getByRole("textbox", { name: "PIN" })).toBeFocused();
      await expect(page.locator("[data-motion]")).toHaveAttribute("data-motion", "idle");
      await expectGermanScreenFits(page);
      await page.keyboard.type("2468");

      const nav = page.getByRole("navigation", { name: "Hauptnavigation" });
      await expect(page.getByRole("heading", { level: 1, name: "Living room" })).toBeVisible();
      await expect(page).toHaveTitle("Übersicht · FRAMEHALL Studio");
      expect(core.activeProfile).toBe(kids.id);
      if (await nav.isVisible()) {
        await expect(nav.getByRole("link", { name: "Übersicht" })).toBeVisible();
      }
      await expectGermanScreenFits(page);
    });
  });

  test("switches to English in the account menu and keeps it", async ({ page }, testInfo) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 2, name: "Zustand" })).toBeVisible();
    await expectGermanScreenFits(page);

    await accountButton(page, testInfo).click();
    await page.getByRole("menuitemradio", { name: "English" }).click();
    await expect(page.getByRole("heading", { level: 2, name: "Health" })).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("lang", "en");

    await page.reload();
    await expect(page.getByRole("heading", { level: 2, name: "Health" })).toBeVisible();
    await expect(page).toHaveTitle("Overview · FRAMEHALL Studio");
  });

  test("shows the server settings in German", async ({ page }) => {
    await page.goto("/settings");
    await expect(page.getByRole("heading", { level: 1, name: "Einstellungen" })).toBeVisible();
    await expect(page.getByLabel("Servername")).toHaveValue("Living room");
    await expect(
      page.getByRole("group", { name: "Wer Titel zum Offline-Schauen herunterladen darf" }),
    ).toBeVisible();
    await page.getByLabel("Servername").fill("Wohnzimmer");
    await expectGermanScreenFits(page);
    await page.getByRole("button", { name: "Änderungen speichern" }).click();
    await expect(page.getByText("Einstellungen gespeichert")).toBeVisible();
  });

  test("manages profiles, devices and users in German", async ({ page, core }) => {
    const anna = core.users[0];
    if (!anna) throw new Error("fake Core has no user");
    core.addSession(anna, { deviceName: "Wohnzimmer-TV" });
    const ben = core.addUser({ username: "ben", password: "paper boats drift" });
    core.profilesOf(ben).push(core.makeProfile("Ben"));

    await page.goto("/account/profiles");
    await expect(page.getByRole("heading", { level: 1, name: "Profile" })).toBeVisible();
    await expect(page.getByText("Aktuelles Profil")).toBeVisible();
    await expectGermanScreenFits(page);
    await page.getByRole("button", { name: "Profil hinzufügen" }).click();
    const add = page.getByRole("dialog", { name: "Profil hinzufügen" });
    await add.locator("label").filter({ hasText: "Kinderprofil" }).click();
    await expect(add.getByRole("radio", { name: "Bis 12 Jahre" })).toBeChecked();
    await expectGermanScreenFits(page);
    await add.getByRole("button", { name: "Abbrechen" }).click();

    await page.goto("/account/devices");
    await expect(page.getByRole("heading", { level: 1, name: "Angemeldete Geräte" })).toBeVisible();
    await expect(page.getByText("Dieses Gerät")).toBeVisible();
    await expectGermanScreenFits(page);

    await page.goto("/users");
    await expect(page.getByRole("heading", { level: 1, name: "Benutzer" })).toBeVisible();
    await page.getByRole("button", { name: "Benutzer hinzufügen" }).click();
    await expect(page.getByLabel("Vorläufiges Passwort")).toBeVisible();
    await expectGermanScreenFits(page);
    await page.getByRole("button", { name: "Abbrechen" }).click();

    await page.getByRole("link", { name: /^ben/ }).click();
    await expect(page.getByRole("heading", { level: 1, name: "ben" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Rolle ändern" })).toBeVisible();
    await expectGermanScreenFits(page);
  });

  test("manages libraries and sources in German", async ({ page, core }) => {
    core.media.addLibrary({ name: "Filme", roots: ["/srv/framehall/media/Filme"], itemCount: 2 });
    core.media.provider("youtube").enabled = true;
    await page.goto("/libraries");
    await expect(page.getByRole("heading", { level: 1, name: "Bibliotheken" })).toBeVisible();
    await expect(page.getByRole("link", { name: /Filme.*Filme · 2 Filme/ })).toBeVisible();
    await expectGermanScreenFits(page);
    await page.getByRole("button", { name: "Bibliothek hinzufügen" }).click();
    await expect(page.getByRole("dialog", { name: "Bibliothek hinzufügen" })).toBeVisible();
    await expectGermanScreenFits(page);
    await page.keyboard.press("Escape");

    // A title FRAMEHALL could not match for sure.
    const filme = core.media.libraries.find((l) => l.name === "Filme");
    core.media.addTitle({
      libraryId: filme?.id ?? "",
      title: "Das Boot",
      year: 1981,
      metadataState: "needs_confirmation",
      candidates: [candidate("Das Boot", "387", { year: 1981, score: 0.71 })],
    });
    await page.getByRole("link", { name: /Filme.*Filme · 2 Filme/ }).click();
    const titles = page.getByRole("region", { name: "Titel zum Prüfen" });
    await titles.getByRole("button", { name: "Treffer für Das Boot (1981) prüfen" }).click();
    const match = page.getByRole("dialog", { name: "Treffer für Das Boot" });
    await expect(match.getByText("TMDB · passt zu 71 %")).toBeVisible();
    await expectGermanScreenFits(page);
    await page.keyboard.press("Escape");

    // An empty folder keeps its entries until they are removed on purpose.
    if (filme)
      filme.rootProblems = [{ path: "/srv/framehall/media/Filme", problem: "empty", items: 2 }];
    await page.reload();
    const ordner = page.getByRole("region", { name: "Ordner" });
    await expect(ordner.getByText("Ordner ist leer, Einträge behalten")).toBeVisible();
    await ordner
      .getByRole("button", { name: "Einträge von /srv/framehall/media/Filme entfernen" })
      .click();
    await expect(
      page.getByRole("alertdialog", { name: "Einträge dieses Ordners entfernen?" }),
    ).toBeVisible();
    await expectGermanScreenFits(page);
    await page.getByRole("button", { name: "Abbrechen" }).click();

    await page.goto("/sources");
    await expect(page.getByRole("heading", { level: 1, name: "Quellen" })).toBeVisible();
    await page.getByLabel("MediathekView durchsuchen").fill("Tatort");
    await page.getByRole("button", { name: "Suchen", exact: true }).click();
    await expect(
      page.getByText("Privatkopien sind für diesen Server noch nicht bestätigt."),
    ).toBeVisible();
    await expectGermanScreenFits(page);

    // A link of a provider that is off names it.
    core.media.provider("youtube").enabled = false;
    await page
      .getByRole("textbox", { name: "Link" })
      .fill("https://www.youtube.com/watch?v=cabin1");
    await page.getByRole("button", { name: "Nachschlagen" }).click();
    await expect(
      page.getByText("YouTube ist ausgeschaltet. Schalte es unter Anbieter ein."),
    ).toBeVisible();
    await expect(page.getByRole("link", { name: "Anbieter öffnen" })).toBeVisible();
    await expectGermanScreenFits(page);
    core.media.provider("youtube").enabled = true;

    await page.getByRole("link", { name: "Anbieter", exact: true }).click();
    await expect(page.getByRole("region", { name: "Privatkopien" })).toBeVisible();
    await expectGermanScreenFits(page);
    await page
      .getByRole("region", { name: "Privatkopien" })
      .getByLabel("Land des Servers")
      .fill("DE");
    await page.getByRole("button", { name: "Land speichern" }).click();
    await page.getByRole("button", { name: "Private Nutzung bestätigen" }).click();
    await expect(
      page.getByRole("alertdialog", { name: "Private Nutzung bestätigen?" }),
    ).toBeVisible();
    await expectGermanScreenFits(page);
    await page.getByRole("button", { name: "Abbrechen" }).click();

    await page.getByRole("link", { name: "Abos", exact: true }).click();
    await page.getByRole("button", { name: "Abo hinzufügen" }).click();
    await expect(page.getByRole("dialog", { name: "Abo hinzufügen" })).toBeVisible();
    await expectGermanScreenFits(page);
  });
});
