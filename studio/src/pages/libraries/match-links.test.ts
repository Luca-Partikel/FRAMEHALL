import { describe, expect, it } from "vitest";

import { parseMatchLink } from "./match-links";

describe("parseMatchLink", () => {
  it("reads TMDB and TVmaze pages and bare TMDB ids", () => {
    expect(parseMatchLink("https://www.themoviedb.org/movie/603-the-matrix", "movie")).toEqual({
      provider: "tmdb",
      providerId: "603",
    });
    expect(parseMatchLink(" https://themoviedb.org/tv/1399/season/1?language=de ", "show")).toEqual(
      { provider: "tmdb", providerId: "1399" },
    );
    expect(parseMatchLink("https://www.tvmaze.com/shows/82/game-of-thrones", "show")).toEqual({
      provider: "tvmaze",
      providerId: "82",
    });
    expect(parseMatchLink("550", "movie")).toEqual({ provider: "tmdb", providerId: "550" });
  });

  it("refuses a link of the other kind", () => {
    expect(parseMatchLink("https://www.themoviedb.org/tv/1399", "movie")).toBe("wrongKind");
    expect(parseMatchLink("https://www.themoviedb.org/movie/603", "show")).toBe("wrongKind");
    expect(parseMatchLink("https://www.tvmaze.com/shows/82", "movie")).toBe("wrongKind");
  });

  it("refuses anything else", () => {
    for (const text of [
      "",
      "The Matrix",
      "1234567890123",
      "https://themoviedb.org.example.com/movie/603",
      "https://example.com/movie/603",
      "javascript:alert(1)",
      "ftp://www.themoviedb.org/movie/603",
      "https://www.themoviedb.org/person/6384-keanu-reeves",
      "https://www.themoviedb.org/movie/abc",
      "https://www.tvmaze.com/people/1/someone",
    ]) {
      expect(parseMatchLink(text, "movie"), text).toBe("unreadable");
    }
  });
});
