import { cx } from "./cx";

export interface WordmarkProps {
  /** Show only the frame mark (collapsed navigation, favicons). */
  markOnly?: boolean;
  /** `lg` for the intro; `md` everywhere else. */
  size?: "md" | "lg";
  className?: string;
}

/**
 * The FRAMEHALL mark and logotype. The mark is drawn at under 32 px, so it uses the heavier
 * small-size strokes of the logo set. Decorative: pair it with a text alternative where needed.
 */
export function Wordmark({ markOnly = false, size = "md", className }: WordmarkProps) {
  return (
    <span aria-hidden="true" className={cx("inline-flex items-center gap-3 text-fg", className)}>
      <svg
        viewBox="0 0 64 64"
        className={cx("shrink-0", size === "lg" ? "size-11" : "size-8")}
        fill="none"
      >
        <path
          d="M13.5 24.5V13.5h11M39.5 13.5h11v11M50.5 39.5v11h-11M24.5 50.5h-11v-11"
          className="stroke-accent"
          strokeWidth="5.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M26 21.5h14M26 32h10M26 21.5v21"
          stroke="currentColor"
          strokeWidth="5.5"
          strokeLinecap="round"
        />
      </svg>
      {!markOnly && (
        <span
          className={cx(
            "font-semibold tracking-[0.32em] [font-stretch:125%]",
            size === "lg" ? "text-title-3" : "text-body",
          )}
        >
          FRAMEHALL
        </span>
      )}
    </span>
  );
}
