import { describe, expect, it } from "vitest";

import { safeNext, withNext } from "./next-path";

const ORIGIN = "https://studio.example";

function nextOf(value: string): string {
  return safeNext(`?next=${encodeURIComponent(value)}`, "/", ORIGIN);
}

describe("withNext", () => {
  it("adds the path to return to, except for the start page", () => {
    expect(withNext("/sign-in", "/library?sort=new")).toBe("/sign-in?next=%2Flibrary%3Fsort%3Dnew");
    expect(withNext("/sign-in", "/")).toBe("/sign-in");
  });
});

describe("safeNext", () => {
  it("keeps paths inside Studio with their query and fragment", () => {
    expect(nextOf("/design-system")).toBe("/design-system");
    expect(nextOf("/library?sort=new#top")).toBe("/library?sort=new#top");
    expect(safeNext(withNext("/sign-in", "/a b").split("?")[1] ?? "", "/", ORIGIN)).toBe("/a%20b");
  });

  it("falls back when there is no next parameter", () => {
    expect(safeNext("", "/home", ORIGIN)).toBe("/home");
    expect(safeNext("?other=1", "/", ORIGIN)).toBe("/");
  });

  it.each([
    "//evil.example",
    "/\\evil.example",
    "\\\\evil.example",
    "https://evil.example",
    "javascript:alert(1)",
    " //evil.example",
    "evil.example",
    // The URL parser drops tabs and line breaks: these would resolve to //evil.example.
    "/\t/evil.example",
    "/\n/evil.example",
    "/\r/evil.example",
    "/\t\\evil.example",
  ])("refuses %j", (value) => {
    expect(nextOf(value)).toBe("/");
  });

  it("refuses an encoded tab as the browser decodes it from the address", () => {
    // `?next=/%09/evil.example` in the address arrives as "/\t/evil.example".
    expect(safeNext("?next=/%09/evil.example", "/", ORIGIN)).toBe("/");
  });

  it("keeps a doubly encoded tab as a harmless path inside Studio", () => {
    expect(safeNext("?next=/%2509/evil.example", "/", ORIGIN)).toBe("/%09/evil.example");
  });
});
