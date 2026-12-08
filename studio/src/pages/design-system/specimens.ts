import exposurePoster from "./specimens/exposure-poster.svg";
import harbourBackdrop from "./specimens/harbour-backdrop.svg";
import harbourPoster from "./specimens/harbour-poster.svg";
import meridianBackdrop from "./specimens/meridian-backdrop.svg";
import meridianPoster from "./specimens/meridian-poster.svg";
import northernBackdrop from "./specimens/northern-backdrop.svg";
import northernPoster from "./specimens/northern-poster.svg";
import roomPoster from "./specimens/room-poster.svg";
import saltPoster from "./specimens/salt-poster.svg";

/**
 * Fictional titles with abstract artwork drawn for this gallery. They are not media from any
 * library and never appear outside the design-system route.
 */
export const specimenPosters = [
  { title: "Meridian", subtitle: "2024", imageSrc: meridianPoster, badge: "4K" },
  { title: "The Long Exposure", subtitle: "2019", imageSrc: exposurePoster, progress: 0.62 },
  { title: "Glass Harbour", subtitle: "3 seasons", imageSrc: harbourPoster, badge: "New" },
  { title: "Northern Quiet", subtitle: "2021", imageSrc: northernPoster },
  { title: "Salt & Static", subtitle: "2023", imageSrc: saltPoster, progress: 0.18 },
  { title: "A Room of Light", subtitle: "2017", imageSrc: roomPoster },
] as const;

export const specimenBackdrops = [
  {
    title: "Glass Harbour",
    meta: "S2 · E4 · 42 min left",
    imageSrc: harbourBackdrop,
    progress: 0.35,
  },
  { title: "Northern Quiet", meta: "1 h 52 min · 2021", imageSrc: northernBackdrop },
  { title: "Meridian", meta: "2 h 08 min · 2024", imageSrc: meridianBackdrop, progress: 0.8 },
] as const;

export const specimenHero = {
  title: "Meridian",
  eyebrow: "Featured",
  meta: "2024 · 2 h 08 min · Drama",
  description:
    "A lighthouse keeper records the last summer before the coast is automated. Specimen text for the gallery.",
  imageSrc: meridianBackdrop,
};
