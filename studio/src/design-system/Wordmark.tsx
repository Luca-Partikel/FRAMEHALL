import { cx } from "./cx";

export interface WordmarkProps {
  /** Show only the frame mark (collapsed navigation, favicons). */
  markOnly?: boolean;
  className?: string;
}

/** The FRAMEHALL mark and logotype. Decorative: pair it with a text alternative where needed. */
export function Wordmark({ markOnly = false, className }: WordmarkProps) {
  return (
    <span aria-hidden="true" className={cx("inline-flex items-center gap-3 text-fg", className)}>
      <svg viewBox="0 0 64 64" className="size-8 shrink-0" fill="none">
        <path
          d="M14 24V14h10M40 14h10v10M50 40v10H40M24 50H14V40"
          className="stroke-accent"
          strokeWidth="4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M26 22h14M26 32h10M26 22v20"
          stroke="currentColor"
          strokeWidth="4"
          strokeLinecap="round"
        />
      </svg>
      {!markOnly && (
        <span className="text-body font-semibold tracking-[0.32em] [font-stretch:125%]">
          FRAMEHALL
        </span>
      )}
    </span>
  );
}
