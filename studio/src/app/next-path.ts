/** Where to return after a detour through sign-in, password change or profile choice. */

/** `/sign-in?next=/current/path`: where to return after a detour. */
export function withNext(path: string, next: string): string {
  return next === "/" ? path : `${path}?next=${encodeURIComponent(next)}`;
}

/** The `next` parameter, if it is a path inside Studio (never another site). */
export function safeNext(search: string, fallback = "/"): string {
  const next = new URLSearchParams(search).get("next");
  if (!next?.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return fallback;
  return next;
}
