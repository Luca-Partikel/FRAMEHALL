import { type ReactNode } from "react";

import { Artwork } from "./Artwork";
import { cx } from "./cx";

export interface HeroProps {
  title: string;
  /** Small line above the title, e.g. a library name or "Continue watching". */
  context?: string;
  /** Metadata line under the title, e.g. year, runtime, rating. */
  meta?: ReactNode;
  description?: string;
  imageSrc?: string | undefined;
  /** Primary and secondary actions, usually a play button and a details link. */
  actions?: ReactNode;
  /** Heading level of the title; defaults to 1 for detail pages. */
  headingLevel?: 1 | 2;
  className?: string;
}

/**
 * Cinematic backdrop with the title set in the display face. For detail pages and featured rows.
 * The scrims keep text legible on any artwork.
 */
export function Hero({
  title,
  context,
  meta,
  description,
  imageSrc,
  actions,
  headingLevel = 1,
  className,
}: HeroProps) {
  const Heading = headingLevel === 1 ? "h1" : "h2";
  return (
    <section
      aria-label={title}
      className={cx("relative isolate overflow-hidden rounded-xl bg-surface", className)}
    >
      <Artwork src={imageSrc} title={title} shape="fill" priority className="-z-10" />
      <div aria-hidden="true" className="absolute inset-0 -z-10 bg-(image:--scrim-start)" />
      <div aria-hidden="true" className="absolute inset-0 -z-10 bg-(image:--scrim-bottom)" />
      <div className="flex min-h-96 flex-col justify-end gap-4 p-6 sm:p-10 lg:min-h-[32rem] lg:max-w-3xl lg:p-14">
        {context && <p className="text-body-sm font-semibold text-accent">{context}</p>}
        <Heading className="font-display text-display-3 text-balance text-fg sm:text-display-2 lg:text-display-1">
          {title}
        </Heading>
        {meta && <div className="text-body-sm text-fg-muted">{meta}</div>}
        {description && (
          <p className="max-w-prose text-body-lg text-pretty text-fg-muted">{description}</p>
        )}
        {actions && <div className="mt-2 flex flex-wrap gap-3">{actions}</div>}
      </div>
    </section>
  );
}
