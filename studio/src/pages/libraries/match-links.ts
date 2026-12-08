/**
 * Reads a TMDB or TVmaze link (or a bare TMDB id) that an administrator pastes to match a
 * title by hand. Only the provider and the numeric id leave Studio (POST /items/{id}/match);
 * the link itself is never opened or sent.
 */

export type MatchProvider = "tmdb" | "tvmaze";

export interface MatchTarget {
  provider: MatchProvider;
  providerId: string;
}

export type MatchLinkProblem = "unreadable" | "wrongKind";

/** Core's pattern for provider ids (MatchRequest.provider_id). */
const PROVIDER_ID = /^[0-9]{1,12}$/;
/** The first path segment of a TMDB page, by the kind of title it shows. */
const TMDB_SECTION = { movie: "movie", show: "tv" } as const;

/**
 * The entry a link or id names, for a movie or a show; a problem when it names none or one
 * of the other kind (TMDB numbers movies and shows separately, TVmaze lists shows only).
 */
export function parseMatchLink(
  text: string,
  kind: "movie" | "show",
): MatchTarget | MatchLinkProblem {
  const value = text.trim();
  if (PROVIDER_ID.test(value)) return { provider: "tmdb", providerId: value };
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    return "unreadable";
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return "unreadable";
  const host = url.hostname.toLowerCase().replace(/^www\./, "");
  // "/movie/603-the-matrix/cast" -> ["movie", "603-the-matrix", "cast"]
  const [section = "", slug = ""] = url.pathname.split("/").filter(Boolean);
  const id = slug.split("-")[0] ?? "";
  if (!PROVIDER_ID.test(id)) return "unreadable";
  if (host === "themoviedb.org") {
    if (section === TMDB_SECTION[kind]) return { provider: "tmdb", providerId: id };
    return section === "movie" || section === "tv" ? "wrongKind" : "unreadable";
  }
  if (host === "tvmaze.com") {
    if (section !== "shows") return "unreadable";
    return kind === "show" ? { provider: "tvmaze", providerId: id } : "wrongKind";
  }
  return "unreadable";
}
