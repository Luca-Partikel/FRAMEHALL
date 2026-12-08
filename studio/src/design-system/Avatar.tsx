import { Lock } from "lucide-react";

import { cx } from "./cx";

/** Identity tones: muted, distinct from each other and from the status colours. */
const tones = ["bg-tone-1", "bg-tone-2", "bg-tone-3", "bg-tone-4", "bg-tone-5"] as const;

const sizes = {
  sm: "size-8 rounded-sm text-body-sm",
  md: "size-10 rounded-md text-body",
  lg: "size-16 rounded-lg text-title-2",
  xl: "size-28 rounded-xl font-display text-display-3 sm:size-32",
} as const;

export type AvatarSize = keyof typeof sizes;

/** The same name always gets the same tone, so a profile is recognisable at a glance. */
function avatarTone(name: string): (typeof tones)[number] {
  // FNV-1a: spreads short, similar names across the tones better than a plain sum.
  let hash = 0x811c9dc5;
  for (const char of name) hash = Math.imul(hash ^ (char.codePointAt(0) ?? 0), 0x01000193) >>> 0;
  return tones[hash % tones.length] ?? tones[0];
}

/** First letter of the first two words, in capitals ("Anna Weber" → "AW"). */
function initials(name: string): string {
  const words = name.trim().split(/\s+/u).filter(Boolean);
  const letters = words.slice(0, 2).map((word) => Array.from(word)[0] ?? "");
  return letters.join("").toLocaleUpperCase() || "?";
}

export interface AvatarProps {
  name: string;
  size?: AvatarSize;
  /** Shows a lock badge (the profile has a PIN). */
  locked?: boolean;
  className?: string;
}

/**
 * A profile's initials on a tinted tile. Decorative: always show the name next to it or
 * give the surrounding control an accessible name.
 */
export function Avatar({ name, size = "md", locked = false, className }: AvatarProps) {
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
      {initials(name)}
      {locked && (
        <span className="absolute -right-1.5 -bottom-1.5 grid size-7 place-items-center rounded-full bg-surface-overlay text-fg-muted shadow-1 ring-1 ring-line">
          <Lock className="size-3.5" />
        </span>
      )}
    </span>
  );
}
