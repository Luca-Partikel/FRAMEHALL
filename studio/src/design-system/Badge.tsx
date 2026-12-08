import { type ReactNode } from "react";

import { cx } from "./cx";

export type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger" | "info";

const tones: Record<BadgeTone, string> = {
  neutral: "bg-scrim text-fg ring-line-strong backdrop-blur-sm",
  accent: "bg-accent-subtle text-accent ring-accent/30",
  success: "bg-success-subtle text-success ring-success/30",
  warning: "bg-warning-subtle text-warning ring-warning/30",
  danger: "bg-danger-subtle text-danger ring-danger/30",
  info: "bg-info-subtle text-info ring-info/30",
};

export interface BadgeProps {
  tone?: BadgeTone;
  children: ReactNode;
  className?: string;
}

/** A short status or quality label ("4K", "HDR", "Planned"). Not interactive. */
export function Badge({ tone = "neutral", children, className }: BadgeProps) {
  return (
    <span
      className={cx(
        "inline-flex h-5 items-center rounded-xs px-1.5 eyebrow ring-1 ring-inset",
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
