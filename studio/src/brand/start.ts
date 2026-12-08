import { useSyncExternalStore } from "react";

import { isStartPreferenceOn } from "./preferences";
import { playStartSound, unlockStartSound } from "./start-sound";

let introShowing = false;
const listeners = new Set<() => void>();

function notify() {
  for (const listener of listeners) listener();
}

/** Call inside the user gesture that signs someone in (the form submit). */
export function prepareStart(): void {
  unlockStartSound();
}

/**
 * After a successful sign-in or first-run setup: shows the intro, which plays the start sound.
 * With the intro off, only the sound plays (if it is on).
 */
export function playStart(): void {
  if (isStartPreferenceOn("intro")) {
    introShowing = true;
    notify();
  } else {
    playStartSound();
  }
}

export function endIntro(): void {
  if (!introShowing) return;
  introShowing = false;
  notify();
}

export function useIntroShowing(): boolean {
  return useSyncExternalStore(
    (onChange) => {
      listeners.add(onChange);
      return () => {
        listeners.delete(onChange);
      };
    },
    () => introShowing,
    () => false,
  );
}
