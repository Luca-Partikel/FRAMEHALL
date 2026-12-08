import { Lock } from "lucide-react";
import { useState } from "react";

import { cx } from "./cx";
import { avatarTone, initials } from "./profile-tone";

const sizes = {
  sm: "size-8 rounded-sm text-body-sm",
  md: "size-10 rounded-md text-body",
  lg: "size-16 rounded-lg text-title-2",
  xl: "size-28 rounded-xl font-display text-display-3 sm:size-32",
} as const;

export type AvatarSize = keyof typeof sizes;

export interface AvatarProps {
  name: string;
  /** The profile picture's address (Core's `avatar`); the initials show without one. */
  picture?: string | null;
  size?: AvatarSize;
  /** Shows a lock badge (the profile has a PIN). */
  locked?: boolean;
  className?: string;
}

/**
 * A profile's picture, or its initials on a tinted tile. Decorative: always show the name
 * next to it or give the surrounding control an accessible name.
 */
export function Avatar({ name, picture, size = "md", locked = false, className }: AvatarProps) {
  // A picture that fails to load (removed meanwhile, server unreachable) shows the initials.
  const [failed, setFailed] = useState<string>();
  const showPicture = Boolean(picture) && failed !== picture;
  return (
    <span
      aria-hidden="true"
      className={cx(
        "relative grid shrink-0 place-items-center font-semibold text-fg select-none",
        sizes[size],
        avatarTone(name),
        className,
      )}
    >
      {showPicture && picture ? (
        <img
          src={picture}
          alt=""
          draggable={false}
          onError={() => {
            setFailed(picture);
          }}
          className="absolute inset-0 size-full rounded-[inherit] object-cover"
        />
      ) : (
        initials(name)
      )}
      {locked && (
        <span className="absolute -right-1.5 -bottom-1.5 grid size-7 place-items-center rounded-full bg-surface-overlay text-fg-muted shadow-1 ring-1 ring-line">
          <Lock className="size-3.5" />
        </span>
      )}
    </span>
  );
}
