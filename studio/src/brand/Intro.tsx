import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "../design-system/Button";
import { cx } from "../design-system/cx";
import { Wordmark } from "../design-system/Wordmark";
import { useMediaQuery } from "../shell/use-media-query";
import { intro } from "./assets";
import { endIntro, useIntroShowing } from "./start";
import { playStartSound } from "./start-sound";

/** The last frame and the wordmark stay this long after the video ends (about 5.2 s in all). */
const HOLD_MS = 1400;
/** With reduced motion, the still image and the wordmark show this long. */
const STILL_MS = 4500;
/** Gives up on a video that has not started by then (blocked or failed to load). */
const START_TIMEOUT_MS = 2500;
/** Ends the intro even if a started video never ends. */
const LONGEST_MS = 7000;
/** Matches `duration-(--duration-cinematic)`. */
const FADE_MS = 640;

type Phase = "loading" | "playing" | "ended" | "leaving";

/**
 * The intro after sign-in and first-run setup: the hall's doorway lights up to the start
 * sound, the wordmark appears with the whispered name, then Studio fades in under the last
 * bars. Skippable with the button or Escape. With reduced motion, the last frame shows as a
 * still image instead of the video.
 */
export function Intro() {
  const showing = useIntroShowing();
  return showing ? <IntroOverlay /> : null;
}

function IntroOverlay() {
  const { t } = useTranslation();
  const reducedMotion = useMediaQuery("(prefers-reduced-motion: reduce)");
  const [orientation] = useState(() =>
    typeof window.matchMedia === "function" && window.matchMedia("(orientation: portrait)").matches
      ? intro.portrait
      : intro.landscape,
  );
  const [phase, setPhase] = useState<Phase>(reducedMotion ? "playing" : "loading");
  const overlayRef = useRef<HTMLDivElement>(null);
  const stopSound = useRef<() => void>(undefined);

  // The start sound begins with the video (at once for the still image). Skipping fades it
  // out; after the intro it plays on under Studio.
  const startSound = () => {
    stopSound.current ??= playStartSound();
  };
  useEffect(() => {
    if (reducedMotion) startSound();
  }, [reducedMotion]);

  // The page behind is inert, so focus moves to the skip button. Afterwards it goes to the
  // page's main region where it can take focus.
  useEffect(() => {
    overlayRef.current?.querySelector<HTMLElement>("button")?.focus();
    return () => {
      const main = document.getElementById("main");
      if (main?.hasAttribute("tabindex")) main.focus({ preventScroll: true });
    };
  }, []);

  const skip = () => {
    stopSound.current?.();
    setPhase("leaving");
  };

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      stopSound.current?.();
      setPhase("leaving");
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  useEffect(() => {
    if (phase === "leaving") {
      const timer = setTimeout(endIntro, reducedMotion ? 0 : FADE_MS);
      return () => {
        clearTimeout(timer);
      };
    }
    const wait = {
      loading: START_TIMEOUT_MS,
      playing: reducedMotion ? STILL_MS : LONGEST_MS,
      ended: HOLD_MS,
    }[phase];
    const timer = setTimeout(() => {
      setPhase("leaving");
    }, wait);
    return () => {
      clearTimeout(timer);
    };
  }, [phase, reducedMotion]);

  return (
    <div
      ref={overlayRef}
      role="dialog"
      aria-modal="true"
      aria-label={t("intro.label")}
      className={cx(
        "fixed inset-0 isolate z-(--z-intro) bg-canvas",
        "transition-opacity duration-(--duration-cinematic) ease-standard",
        phase === "leaving" && "opacity-0",
      )}
    >
      {reducedMotion ? (
        <img
          src={orientation.still}
          alt=""
          className="absolute inset-0 -z-10 size-full object-cover"
        />
      ) : (
        <video
          aria-hidden="true"
          autoPlay
          muted
          playsInline
          preload="auto"
          disablePictureInPicture
          className="absolute inset-0 -z-10 size-full object-cover"
          onPlaying={() => {
            startSound();
            setPhase((current) => (current === "loading" ? "playing" : current));
          }}
          onEnded={() => {
            setPhase((current) => (current === "leaving" ? current : "ended"));
          }}
        >
          <source src={orientation.webm} type="video/webm" />
          <source
            src={orientation.mp4}
            type="video/mp4"
            onError={() => {
              setPhase("leaving");
            }}
          />
        </video>
      )}
      <div aria-hidden="true" className="absolute inset-0 -z-10 bg-(image:--scrim-bottom)" />
      <div className="absolute inset-x-0 bottom-0 flex items-end justify-between gap-6 p-6 sm:p-10">
        <Wordmark
          size="lg"
          // The wordmark's fade is timed to the video, so it starts when the video does.
          className={phase === "loading" ? "invisible" : "motion-safe:animate-intro-mark"}
        />
        <Button variant="secondary" size="sm" onPress={skip}>
          {t("intro.skip")}
        </Button>
      </div>
    </div>
  );
}
