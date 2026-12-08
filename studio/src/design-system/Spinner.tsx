import { useTranslation } from "react-i18next";
import { ProgressBar } from "react-aria-components";

import { cx } from "./cx";

export interface SpinnerProps {
  /** Accessible label announced to assistive technology. */
  label?: string;
  className?: string;
}

/** Indeterminate progress indicator. Use for waits under a few seconds; use skeletons for content. */
export function Spinner({ label, className }: SpinnerProps) {
  const { t } = useTranslation();
  return (
    <ProgressBar
      aria-label={label ?? t("common.loading")}
      isIndeterminate
      className={cx("inline-flex", className)}
    >
      <svg
        viewBox="0 0 24 24"
        fill="none"
        aria-hidden="true"
        className="size-[1.25em] motion-safe:animate-spin"
      >
        <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.2" strokeWidth="2.5" />
        <path
          d="M21 12a9 9 0 0 0-9-9"
          stroke="currentColor"
          strokeWidth="2.5"
          strokeLinecap="round"
        />
      </svg>
    </ProgressBar>
  );
}
