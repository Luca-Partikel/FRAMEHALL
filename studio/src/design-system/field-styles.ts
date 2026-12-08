export const fieldLabel = "text-body-sm font-medium text-fg";
export const fieldDescription = "text-caption text-fg-muted";
export const fieldError = "flex items-center gap-1.5 text-caption font-medium text-danger";

/** Text inputs: a quiet raised well; the ring carries hover, focus and invalid states. */
export const fieldInput =
  "h-11 w-full min-w-0 rounded-md bg-surface-raised px-3.5 text-body text-fg placeholder:text-fg-subtle " +
  "ring-1 ring-line ring-inset outline-none transition-[box-shadow,background-color] duration-(--duration-fast) ease-standard " +
  "hover:ring-line-strong data-focused:ring-2 data-focused:ring-focus " +
  "data-invalid:ring-danger data-disabled:cursor-not-allowed data-disabled:opacity-50";
