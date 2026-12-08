import { Clapperboard } from "lucide-react";
import { useState } from "react";

import { cx } from "./cx";

/** `fill` covers its positioned parent (hero backgrounds); the others keep their aspect ratio. */
export type ArtworkShape = "poster" | "backdrop" | "square" | "fill";

export interface ArtworkProps {
  /** Image URL. When missing or when loading fails, a quiet fallback with the title is shown. */
  src?: string | undefined;
  /** Title used for the fallback. The image itself is decorative: cards name their content in text. */
  title: string;
  shape?: ArtworkShape;
  /** Eager-load images above the fold (hero backdrops); everything else loads lazily. */
  priority?: boolean;
  className?: string;
}

const shapes: Record<ArtworkShape, string> = {
  poster: "relative aspect-poster rounded-artwork ring-1 ring-line ring-inset",
  backdrop: "relative aspect-backdrop rounded-artwork ring-1 ring-line ring-inset",
  square: "relative aspect-square rounded-artwork ring-1 ring-line ring-inset",
  fill: "absolute inset-0",
};

type LoadState = "loading" | "loaded" | "failed";

/**
 * Artwork frame for posters, backdrops and covers. Shows a shimmer while loading, fades the
 * image in when ready and falls back to a titled placeholder when there is no image or it fails.
 */
export function Artwork({
  src,
  title,
  shape = "poster",
  priority = false,
  className,
}: ArtworkProps) {
  const [state, setState] = useState<LoadState>(src ? "loading" : "failed");
  const [currentSrc, setCurrentSrc] = useState(src);
  if (src !== currentSrc) {
    // A new image: reset the load state during render instead of in an effect.
    setCurrentSrc(src);
    setState(src ? "loading" : "failed");
  }

  return (
    <div
      data-state={state}
      className={cx("isolate overflow-hidden bg-surface-raised", shapes[shape], className)}
    >
      {state === "loading" && (
        <div
          aria-hidden="true"
          className="absolute inset-0 skeleton-surface motion-safe:animate-shimmer"
        />
      )}
      {state === "failed" ? (
        <div
          aria-hidden="true"
          className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center"
        >
          <Clapperboard aria-hidden="true" className="size-6 text-fg-subtle" strokeWidth={1.5} />
          <span className="line-clamp-3 font-display text-title-3 text-fg-muted">{title}</span>
        </div>
      ) : (
        <img
          src={src}
          alt=""
          loading={priority ? "eager" : "lazy"}
          decoding="async"
          draggable={false}
          onLoad={() => {
            setState("loaded");
          }}
          onError={() => {
            setState("failed");
          }}
          className={cx(
            "absolute inset-0 size-full object-cover transition-opacity duration-(--duration-slow) ease-standard",
            state === "loaded" ? "opacity-100" : "opacity-0",
          )}
        />
      )}
    </div>
  );
}
