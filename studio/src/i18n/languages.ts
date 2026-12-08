import { useSyncExternalStore } from "react";

/** The languages Studio is written in. English is the source and the fallback. */
export const LANGUAGES = ["en", "de"] as const;
export type Language = (typeof LANGUAGES)[number];

/** What the person chose: a language, or whatever this device prefers. */
export type LanguageChoice = Language | "system";

/** Each language's own name, shown in that language wherever languages are offered. */
export const LANGUAGE_NAMES: Record<Language, string> = { en: "English", de: "Deutsch" };

/** Locales for dates, times and numbers when the device names none for the language. */
const DEFAULT_LOCALES: Record<Language, string> = { en: "en-US", de: "de-DE" };

const STORAGE_KEY = "framehall.language";

function isLanguage(value: string | null | undefined): value is Language {
  return (LANGUAGES as readonly (string | null | undefined)[]).includes(value);
}

function preferredTags(): readonly string[] {
  if (typeof navigator === "undefined") return [];
  return navigator.languages.length > 0 ? navigator.languages : [navigator.language];
}

/** The first of the device's preferred languages that Studio has, else English. */
export function systemLanguage(): Language {
  for (const tag of preferredTags()) {
    const base = tag.toLowerCase().split("-")[0];
    if (isLanguage(base)) return base;
  }
  return "en";
}

/**
 * The locale for formatting in `language`: the device's own variant of it when it prefers
 * one (en-GB, de-AT), otherwise the default.
 */
export function formatLocale(language: Language): string {
  return (
    preferredTags().find((tag) => tag.toLowerCase().split("-")[0] === language) ??
    DEFAULT_LOCALES[language]
  );
}

function readChoice(): LanguageChoice {
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    return isLanguage(stored) ? stored : "system";
  } catch {
    return "system";
  }
}

export function resolveLanguage(choice: LanguageChoice): Language {
  return choice === "system" ? systemLanguage() : choice;
}

const listeners = new Set<() => void>();
let current: LanguageChoice | undefined;

/** The stored choice for this browser; "system" until someone picks a language. */
export function languageChoice(): LanguageChoice {
  current ??= readChoice();
  return current;
}

/** Stores the choice for this browser and tells everyone who listens. */
export function storeLanguageChoice(choice: LanguageChoice): void {
  current = choice;
  try {
    if (choice === "system") window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    // Private modes may refuse storage: the choice then lasts until the page reloads.
  }
  for (const listener of listeners) listener();
}

/** Forgets the cached choice, so the next read comes from storage (tests). */
export function resetLanguageChoice(): void {
  current = undefined;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function useLanguageChoice(): LanguageChoice {
  return useSyncExternalStore(subscribe, languageChoice);
}
