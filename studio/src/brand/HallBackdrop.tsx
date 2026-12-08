import { hall } from "./assets";

/**
 * The hall behind the screens before the app shell (setup, sign-in, password change). On wide
 * screens it fills the page and the content sits on the dark left side; on narrow ones it is a
 * band at the top that fades into the canvas. Decorative.
 */
export function HallBackdrop() {
  return (
    <div
      aria-hidden="true"
      className="pointer-events-none absolute inset-x-0 top-0 -z-10 h-80 sm:h-96 lg:inset-y-0 lg:h-auto"
    >
      <picture>
        <source type="image/avif" srcSet={hall.avif} sizes="100vw" />
        <source type="image/webp" srcSet={hall.webp} sizes="100vw" />
        <img
          src={hall.fallback}
          alt=""
          decoding="async"
          className="size-full mask-b-from-45% object-cover object-[64%_50%] lg:mask-none"
        />
      </picture>
      {/* The header's text sits on the top edge; the content on the left side on wide screens. */}
      <div className="absolute inset-0 bg-(image:--scrim-top)" />
      <div className="absolute inset-0 hidden bg-(image:--scrim-start) lg:block" />
    </div>
  );
}
