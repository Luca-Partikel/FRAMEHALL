import i18next from "i18next";
import { initReactI18next } from "react-i18next";

import {
  formatLocale,
  type Language,
  languageChoice,
  type LanguageChoice,
  LANGUAGES,
  resolveLanguage,
  storeLanguageChoice,
} from "./languages";
import de from "./locales/de.json";
import en from "./locales/en.json";

export const resources = { en: { translation: en }, de: { translation: de } } as const;

/** Studio's one i18next instance. Components use `useTranslation()`; plain code uses `i18n.t`. */
export const i18n = i18next.createInstance();

function applyToDocument(language: string) {
  document.documentElement.lang = language;
}

i18n.on("languageChanged", applyToDocument);

void i18n.use(initReactI18next).init({
  resources,
  lng: resolveLanguage(languageChoice()),
  fallbackLng: "en",
  supportedLngs: LANGUAGES,
  // React escapes what it renders.
  interpolation: { escapeValue: false },
  returnNull: false,
  initAsync: false,
});
applyToDocument(i18n.language);

/** The language Studio is shown in right now. */
export function currentLanguage(): Language {
  return i18n.language === "de" ? "de" : "en";
}

/** The locale for dates, times and numbers in the current language. */
export function currentLocale(): string {
  return formatLocale(currentLanguage());
}

/** Switches Studio's language and remembers the choice on this browser. */
export function chooseLanguage(choice: LanguageChoice): void {
  storeLanguageChoice(choice);
  void i18n.changeLanguage(resolveLanguage(choice));
}

// A device language change applies at once when the person left the choice to the device.
if (typeof window !== "undefined") {
  window.addEventListener("languagechange", () => {
    if (languageChoice() === "system") void i18n.changeLanguage(resolveLanguage("system"));
  });
}
