import { type ReactNode } from "react";
import { Link, type LinkProps } from "react-aria-components";

import { Artwork } from "./Artwork";
import { cx } from "./cx";
import { WatchProgress } from "./WatchProgress";

export interface PosterCardProps extends Omit<LinkProps, "className" | "children"> {
  title: string;
  /** Secondary line, usually the year or season count. */
  subtitle?: string;
  imageSrc?: string | undefined;
  /** Playback progress from 0 to 1 for continue-watching rows. */
  progress?: number;
  /** Short corner label, e.g. "4K" or "New". Keep to one per card. */
  badge?: ReactNode;
  className?: string;
}

/** A 2:3 poster that links to a title. The title text is the link's accessible name. */
export function PosterCard({
  title,
  subtitle,
  imageSrc,
  progress,
  badge,
  className,
  ...linkProps
}: PosterCardProps) {
  return (
    <Link {...linkProps} className={cx("group block cursor-default outline-none", className)}>
      <div
        className={cx(
          "relative rounded-artwork focus-ring-target transition-[translate,box-shadow] duration-(--duration-base) ease-standard",
          "group-hover:-translate-y-1 group-hover:shadow-artwork group-data-focus-visible:-translate-y-1 group-data-focus-visible:shadow-artwork",
          "group-data-pressed:translate-y-0",
        )}
      >
        <Artwork src={imageSrc} title={title} shape="poster" />
        {badge && <div className="absolute top-2 left-2">{badge}</div>}
        {progress !== undefined && (
          <WatchProgress value={progress} className="absolute inset-x-2 bottom-2" />
        )}
      </div>
      <div className="mt-3 min-w-0 px-0.5">
        <p className="truncate text-body font-medium text-fg">{title}</p>
        {subtitle && <p className="truncate text-body-sm text-fg-muted">{subtitle}</p>}
      </div>
    </Link>
  );
}
