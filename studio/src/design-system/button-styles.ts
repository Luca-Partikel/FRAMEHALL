import { cx } from "./cx";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "sm" | "md" | "lg";

const base =
  "focus-ring relative inline-flex shrink-0 cursor-default items-center justify-center gap-2 font-medium whitespace-nowrap select-none " +
  "transition-[background-color,color,box-shadow,scale] duration-(--duration-fast) ease-standard " +
  "data-disabled:cursor-not-allowed data-disabled:opacity-40 data-pressed:scale-98 " +
  "[&_svg]:size-[1.15em] [&_svg]:shrink-0";

const variants: Record<ButtonVariant, string> = {
  primary:
    "bg-accent text-accent-fg shadow-1 inset-shadow-highlight hover:bg-accent-hover data-pressed:bg-accent-pressed",
  secondary:
    "bg-fill text-fg ring-1 ring-line ring-inset hover:bg-fill-hover data-pressed:bg-fill-pressed",
  ghost: "text-fg-muted hover:bg-fill hover:text-fg data-pressed:bg-fill-pressed",
  danger:
    "bg-danger-solid text-fg shadow-1 hover:bg-danger-solid-hover data-pressed:bg-danger-solid",
};

const sizes: Record<ButtonSize, string> = {
  sm: "h-8 rounded-sm px-3 text-body-sm pointer-coarse:min-h-11",
  md: "h-10 rounded-md px-4 text-body pointer-coarse:min-h-11",
  lg: "h-12 rounded-md px-6 text-body-lg",
};

const iconSizes: Record<ButtonSize, string> = {
  sm: "size-8 rounded-sm pointer-coarse:size-11",
  md: "size-10 rounded-md pointer-coarse:size-11",
  lg: "size-12 rounded-md",
};

export interface ButtonStyleOptions {
  variant?: ButtonVariant;
  size?: ButtonSize;
  iconOnly?: boolean;
  className?: string | undefined;
}

/** Class names for anything that looks like a button (buttons and button-styled links). */
export function buttonStyles({
  variant = "secondary",
  size = "md",
  iconOnly = false,
  className,
}: ButtonStyleOptions = {}): string {
  return cx(base, variants[variant], iconOnly ? iconSizes[size] : sizes[size], className);
}
