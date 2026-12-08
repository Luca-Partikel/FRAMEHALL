import { useSyncExternalStore } from "react";

/**
 * What plays after someone signs in on this device: the intro and the start sound. Both are on
 * until turned off in the account menu. Stored in this browser, not in the account.
 */
export type StartPreference = "intro" | "sound";

const storageKeys: Record<StartPreference, string> = {
  intro: "framehall.start-intro",
  sound: "framehall.start-sound",
};

// Where storage is blocked, a choice lasts until the page is reloaded.
const memory = new Map<StartPreference, boolean>();
const listeners = new Set<() => void>();

export function isStartPreferenceOn(preference: StartPreference): boolean {
  try {
    const stored = window.localStorage.getItem(storageKeys[preference]);
    if (stored !== null) return stored !== "off";
  } catch {
    // Storage is blocked: fall back to this page's memory.
  }
  return memory.get(preference) ?? true;
}

export function setStartPreference(preference: StartPreference, on: boolean): void {
  memory.set(preference, on);
  try {
    window.localStorage.setItem(storageKeys[preference], on ? "on" : "off");
  } catch {
    // Storage is blocked: the choice stays in memory.
  }
  for (const listener of listeners) listener();
}

function subscribe(onChange: () => void) {
  listeners.add(onChange);
  // Another tab changed the setting.
  window.addEventListener("storage", onChange);
  return () => {
    listeners.delete(onChange);
    window.removeEventListener("storage", onChange);
  };
}

export function useStartPreference(preference: StartPreference): boolean {
  return useSyncExternalStore(
    subscribe,
    () => isStartPreferenceOn(preference),
    () => true,
  );
}
