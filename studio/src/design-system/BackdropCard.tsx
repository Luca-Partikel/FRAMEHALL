import { type ReactNode } from "react";
import { Link, type LinkProps } from "react-aria-components";

import { Artwork } from "./Artwork";
import { cx } from "./cx";
import { WatchProgress } from "./WatchProgress";

export interface BackdropCardProps extends Omit<LinkProps, "className" | "children"> {
  title: string;
  /** Secondary line, e.g. "S2 · E4 · 42 min left". */
  meta?: string;
  imageSrc?: string | undefined;
  progress?: number;
  badge?: ReactNode;
  className?: string;
}

/** A 16:9 card with the title over a scrim: episodes, continue watching, collections. */
export function BackdropCard({
  title,
  meta,
  imageSrc,
  progress,
  badge,
  className,
  ...linkProps
}: BackdropCardProps) {
  return (
    <Link {...linkProps} className={cx("group block cursor-default outline-none", className)}>
      <div
        className={cx(
          "relative overflow-hidden rounded-artwork focus-ring-target transition-[translate,box-shadow] duration-(--duration-base) ease-standard",
          "group-hover:-translate-y-1 group-hover:shadow-artwork group-data-focus-visible:-translate-y-1 group-data-focus-visible:shadow-artwork",
        )}
      >
        <Artwork src={imageSrc} title={title} shape="backdrop" />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-(image:--scrim-bottom)"
        />
        {badge && <div className="absolute top-3 left-3">{badge}</div>}
        <div className="absolute inset-x-0 bottom-0 flex flex-col gap-1 p-4">
          <p className="truncate text-title-3 font-semibold text-fg">{title}</p>
          {meta && <p className="truncate text-body-sm text-fg-muted">{meta}</p>}
          {progress !== undefined && <WatchProgress value={progress} className="mt-2" />}
        </div>
      </div>
    </Link>
  );
}
