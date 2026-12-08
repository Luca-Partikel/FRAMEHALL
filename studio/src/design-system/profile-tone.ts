/** Identity tones: muted, distinct from each other and from the status colours. */
export const tones = ["bg-tone-1", "bg-tone-2", "bg-tone-3", "bg-tone-4", "bg-tone-5"] as const;

/** The same name always gets the same tone, so a profile is recognisable at a glance. */
export function avatarTone(name: string): (typeof tones)[number] {
  // FNV-1a: spreads short, similar names across the tones better than a plain sum.
  let hash = 0x811c9dc5;
  for (const char of name) hash = Math.imul(hash ^ (char.codePointAt(0) ?? 0), 0x01000193) >>> 0;
  return tones[hash % tones.length] ?? tones[0];
}

/** First letter of the first two words, in capitals ("Anna Weber" → "AW"). */
export function initials(name: string): string {
  const words = name.trim().split(/\s+/u).filter(Boolean);
  const letters = words.slice(0, 2).map((word) => Array.from(word)[0] ?? "");
  return letters.join("").toLocaleUpperCase() || "?";
}
