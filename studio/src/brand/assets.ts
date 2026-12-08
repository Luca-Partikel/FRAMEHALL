// Brand imagery, the intro and the start sound. Vite fingerprints each file, so they can be
// cached for good.
import hall1600Avif from "../assets/brand/hall-1600.avif";
import hall1600Webp from "../assets/brand/hall-1600.webp";
import hall2560Avif from "../assets/brand/hall-2560.avif";
import hall2560Webp from "../assets/brand/hall-2560.webp";
import hall960Avif from "../assets/brand/hall-960.avif";
import hall960Webp from "../assets/brand/hall-960.webp";
import introLandscapeMp4 from "../assets/brand/intro-landscape-1280x720.mp4";
import introLandscapeWebm from "../assets/brand/intro-landscape-1280x720.webm";
import introPortraitMp4 from "../assets/brand/intro-portrait-720x1280.mp4";
import introPortraitWebm from "../assets/brand/intro-portrait-720x1280.webm";
import jingleMp3 from "../assets/brand/jingle.mp3";
import introLandscapeStill from "../assets/brand/poster-landscape-1280x720.webp";
import introPortraitStill from "../assets/brand/poster-portrait-720x1280.webp";

/** The hall: a dark concrete corridor with a lit doorway right of centre. */
export const hall = {
  avif: `${hall960Avif} 960w, ${hall1600Avif} 1600w, ${hall2560Avif} 2560w`,
  webp: `${hall960Webp} 960w, ${hall1600Webp} 1600w, ${hall2560Webp} 2560w`,
  fallback: hall1600Webp,
};

/** The intro: the doorway lights up, then holds its last frame (about 3.9 s, no audio). */
export const intro = {
  landscape: { webm: introLandscapeWebm, mp4: introLandscapeMp4, still: introLandscapeStill },
  portrait: { webm: introPortraitWebm, mp4: introPortraitMp4, still: introPortraitStill },
};

/**
 * The start sound (7.5 s): an orchestra that blooms at 3.3 s, with "FRAMEHALL" whispered at
 * 3.6 s. It starts with the intro video and lets Studio appear under its last bars.
 */
export const startSound = jingleMp3;
