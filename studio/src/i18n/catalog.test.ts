import { describe, expect, it } from "vitest";

import de from "./locales/de.json";
import en from "./locales/en.json";

interface Catalog {
  [key: string]: string | Catalog;
}

function flatten(catalog: Catalog, prefix = ""): Map<string, string> {
  const entries = new Map<string, string>();
  for (const [key, value] of Object.entries(catalog)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof value === "string") entries.set(path, value);
    else for (const [inner, text] of flatten(value, path)) entries.set(inner, text);
  }
  return entries;
}

const english = flatten(en);
const german = flatten(de);

/** `{{name}}` placeholders and `<tag>` markup, which must survive translation. */
function tokens(text: string): string[] {
  return [...text.matchAll(/\{\{\s*(\w+)[^}]*\}\}|<\/?(\w+)>/g)].map((match) => match[0]).sort();
}

describe("catalogs", () => {
  it("has every English text in German and nothing more", () => {
    expect([...german.keys()].sort()).toEqual([...english.keys()].sort());
  });

  it("has no empty texts", () => {
    for (const [key, text] of [...english, ...german]) {
      expect(text.trim(), key).not.toBe("");
    }
  });

  it("keeps placeholders and markup in each translation", () => {
    for (const [key, text] of english) {
      expect(tokens(german.get(key) ?? ""), key).toEqual(tokens(text));
    }
  });

  it("names markup so that it cannot be read as an empty HTML element", () => {
    // Trans parses <link> or <br> as void elements and drops what they wrap.
    const voidElements = /<\/?(area|base|br|col|embed|hr|img|input|link|meta|source|track|wbr)>/;
    for (const [key, text] of [...english, ...german]) {
      expect(text, key).not.toMatch(voidElements);
    }
  });

  it("addresses people with du in German", () => {
    for (const [key, text] of german) {
      expect(text, key).not.toMatch(/\b(Sie|Ihnen|Ihr|Ihre|Ihren|Ihrem|Ihrer|Ihres)\b/);
    }
  });
});
