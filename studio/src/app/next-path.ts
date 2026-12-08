/** Where to return after a detour through sign-in, password change or profile choice. */

/** `/sign-in?next=/current/path`: where to return after a detour. */
export function withNext(path: string, next: string): string {
  return next === "/" ? path : `${path}?next=${encodeURIComponent(next)}`;
}

/** Control characters and backslashes never appear in a path Studio builds itself. */
function hasSuspiciousCharacters(value: string): boolean {
  for (const character of value) {
    const code = character.charCodeAt(0);
    if (code < 0x20 || code === 0x7f || character === "\\") return true;
  }
  return false;
}

/**
 * The `next` parameter, if it is a path inside Studio (never another site).
 *
 * The URL parser removes tabs and line breaks anywhere and reads `\` as `/`, so a
 * string check on the start alone is not enough: `/\t/evil.example` becomes
 * `//evil.example`. The path is resolved the way the browser would and kept only if it
 * stays on Studio's own origin.
 */
export function safeNext(search: string, fallback = "/", origin = window.location.origin): string {
  const next = new URLSearchParams(search).get("next");
  if (!next?.startsWith("/") || hasSuspiciousCharacters(next)) return fallback;
  let url: URL;
  try {
    url = new URL(next, origin);
  } catch {
    return fallback;
  }
  if (url.origin !== origin) return fallback;
  return url.pathname + url.search + url.hash;
}
