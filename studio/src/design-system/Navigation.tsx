import { type ReactNode } from "react";
import { Link, type LinkProps } from "react-aria-components";

import { cx } from "./cx";
import { Tooltip, TooltipTrigger } from "./Tooltip";

export interface NavItemProps extends Omit<LinkProps, "className" | "children"> {
  label: string;
  icon: ReactNode;
  /** The route this item leads to is the current page. */
  isCurrent?: boolean;
  /** Compact rail: icon only, label in a tooltip and as the accessible name. */
  compact?: boolean;
}

/** A navigation link for the sidebar, rail and mobile sheet. Marks the current page. */
export function NavItem({
  label,
  icon,
  isCurrent = false,
  compact = false,
  ...props
}: NavItemProps) {
  const link = (
    <Link
      {...props}
      aria-current={isCurrent ? "page" : undefined}
      aria-label={compact ? label : undefined}
      className={cx(
        "group relative flex cursor-default items-center gap-3 rounded-md text-body font-medium focus-ring",
        "transition-colors duration-(--duration-fast) ease-standard [&_svg]:size-5 [&_svg]:shrink-0",
        compact ? "mx-auto size-12 justify-center" : "h-10 px-3 pointer-coarse:h-12",
        isCurrent
          ? "bg-fill-hover text-fg"
          : "text-fg-muted hover:bg-fill hover:text-fg data-pressed:bg-fill-pressed",
      )}
    >
      <span
        aria-hidden="true"
        className={cx(
          "absolute top-1/2 left-0 h-5 w-0.5 -translate-y-1/2 rounded-full bg-accent transition-opacity duration-(--duration-fast)",
          isCurrent ? "opacity-100" : "opacity-0",
        )}
      />
      <span aria-hidden="true" className={isCurrent ? "text-accent" : undefined}>
        {icon}
      </span>
      {!compact && <span className="truncate">{label}</span>}
    </Link>
  );

  if (!compact) return link;
  return (
    <TooltipTrigger delay={300}>
      {link}
      <Tooltip placement="right">{label}</Tooltip>
    </TooltipTrigger>
  );
}

export interface NavSectionProps {
  /** Visible section label; also names the list for assistive technology. */
  label: string;
  compact?: boolean;
  children: ReactNode;
}

/** A labelled group of navigation items. */
export function NavSection({ label, compact = false, children }: NavSectionProps) {
  return (
    <div className="flex flex-col gap-1">
      <p className={compact ? "sr-only" : "px-3 pb-1 eyebrow text-fg-subtle"}>{label}</p>
      <ul className="flex flex-col gap-1" aria-label={label}>
        {children}
      </ul>
    </div>
  );
}
