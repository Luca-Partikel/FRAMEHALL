import { useSyncExternalStore } from "react";

import { isStartPreferenceOn } from "./preferences";
import { playStartSound, unlockStartSound } from "./start-sound";

/** Where Studio goes after a sign-in: the profile hall, or straight into the app. */
export type StartTarget = "profiles" | "app";

/**
 * A new session without a profile chooses one next (after any password change, which comes
 * first): the intro then plays into the profile hall.
 */
export function startTarget(signedIn: {
  user: { password_change_required: boolean };
  session: { profile_id?: string | null };
}): StartTarget {
  return !signedIn.user.password_change_required && !signedIn.session.profile_id
    ? "profiles"
    : "app";
}

/** The hall takes its intro only right after the sign-in that asked for it. */
const HALL_INTRO_VALID_MS = 10_000;

let introShowing = false;
let revealing = false;
let hallIntroAt: number | undefined;
const listeners = new Set<() => void>();

function notify() {
  for (const listener of listeners) listener();
}

function subscribe(onChange: () => void) {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

/** Call inside the user gesture that signs someone in (the form submit). */
export function prepareStart(): void {
  unlockStartSound();
}

/**
 * After a successful sign-in or first-run setup. With the intro on, a session that chooses
 * a profile next plays it in the profile hall (`takeHallIntro`); any other shows the intro
 * overlay. Both play the start sound. With the intro off, only the sound plays (if it is on).
 */
export function playStart(target: StartTarget = "app"): void {
  if (!isStartPreferenceOn("intro")) {
    playStartSound();
    return;
  }
  if (target === "profiles") {
    hallIntroAt = performance.now();
    return;
  }
  introShowing = true;
  notify();
}

/** True once, for the profile hall that follows a sign-in with the intro on. */
export function takeHallIntro(): boolean {
  const at = hallIntroAt;
  hallIntroAt = undefined;
  return at !== undefined && performance.now() - at < HALL_INTRO_VALID_MS;
}

export function endIntro(): void {
  hallIntroAt = undefined;
  if (!introShowing) return;
  introShowing = false;
  notify();
}

export function useIntroShowing(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => introShowing,
    () => false,
  );
}

/** After a profile's door opened to the screen: Studio fades in from the canvas. */
export function revealApp(): void {
  revealing = true;
  notify();
}

export function endReveal(): void {
  if (!revealing) return;
  revealing = false;
  notify();
}

export function useRevealing(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => revealing,
    () => false,
  );
}
