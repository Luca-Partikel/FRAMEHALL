import { type ReactNode } from "react";

import { cx } from "./cx";

export interface SkeletonProps {
  /** Size and shape come from utilities, e.g. `h-4 w-40` or `aspect-poster w-full`. */
  className?: string;
  shape?: "rect" | "text" | "circle" | "artwork";
}

/** A placeholder block shown while content loads. Hidden from assistive technology. */
export function Skeleton({ className, shape = "rect" }: SkeletonProps) {
  return (
    <div
      aria-hidden="true"
      className={cx(
        "skeleton-surface motion-safe:animate-shimmer",
        shape === "rect" && "rounded-md",
        shape === "text" && "h-[1em] rounded-xs",
        shape === "circle" && "aspect-square rounded-full",
        shape === "artwork" && "rounded-artwork",
        className,
      )}
    />
  );
}

export interface LoadingRegionProps {
  /** What is loading, announced to assistive technology, e.g. "Loading library". */
  label: string;
  children: ReactNode;
  className?: string;
}

/** Wraps skeletons: announces the loading state once and marks the region busy. */
export function LoadingRegion({ label, children, className }: LoadingRegionProps) {
  return (
    <div role="status" aria-busy="true" className={className}>
      <span className="sr-only">{label}</span>
      {children}
    </div>
  );
}

/** Skeleton matching PosterCard's layout, so content does not jump when it arrives. */
export function PosterCardSkeleton() {
  return (
    <div aria-hidden="true">
      <Skeleton shape="artwork" className="aspect-poster w-full" />
      <Skeleton shape="text" className="mt-3 w-3/4" />
      <Skeleton shape="text" className="mt-2 w-1/3 text-body-sm" />
    </div>
  );
}
