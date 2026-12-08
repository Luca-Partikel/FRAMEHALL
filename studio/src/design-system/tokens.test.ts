import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { contrastRatio, parseTokens } from "./tokens";

const read = (relative: string) =>
  readFileSync(fileURLToPath(new URL(relative, import.meta.url)), "utf8");

const tokens = parseTokens(read("./tokens.css"));
const designDoc = read("../../../docs/design/DESIGN_SYSTEM.md");
const value = (name: string) => {
  const token = tokens.find((t) => t.name === name);
  if (!token) throw new Error(`Token ${name} is not defined`);
  return token.value;
};

describe("design tokens", () => {
  it("declares the token groups the design system relies on", () => {
    const groups = new Set(tokens.map((t) => t.group));
    for (const group of [
      "color",
      "font",
      "text",
      "spacing",
      "radius",
      "shadow",
      "ease",
      "duration",
      "layout",
      "breakpoint",
    ]) {
      expect(groups, `group ${group}`).toContain(group);
    }
  });

  it("documents every token with its exact value in DESIGN_SYSTEM.md", () => {
    const missing = tokens
      .filter((t) => !designDoc.includes(`| \`${t.name}\` | \`${t.value}\` |`))
      .map((t) => `${t.name}: ${t.value}`);
    expect(missing).toEqual([]);
  });

  it("documents no token that tokens.css does not declare", () => {
    const declared = new Set(tokens.map((t) => t.name));
    const documented = [...designDoc.matchAll(/^\| `(--[a-z0-9-]+)` \| `/gm)].map((m) => m[1]);
    expect(documented.filter((name) => name && !declared.has(name))).toEqual([]);
  });
});

describe("colour contrast (WCAG 2.2 AA)", () => {
  const surfaces = [
    "--color-canvas",
    "--color-surface",
    "--color-surface-raised",
    "--color-surface-overlay",
  ];
  const textColours = [
    "--color-fg",
    "--color-fg-muted",
    "--color-fg-subtle",
    "--color-accent",
    "--color-danger",
    "--color-success",
    "--color-warning",
    "--color-info",
  ];

  for (const fg of textColours) {
    for (const bg of surfaces) {
      it(`${fg} on ${bg} reaches 4.5:1`, () => {
        expect(contrastRatio(value(fg), value(bg))).toBeGreaterThanOrEqual(4.5);
      });
    }
  }

  for (const fg of ["--color-fg", "--color-fg-muted"]) {
    for (const fill of ["--color-fill", "--color-fill-hover", "--color-fill-pressed"]) {
      it(`${fg} on ${fill} over the raised surface reaches 4.5:1`, () => {
        // Fills are translucent: blend them over the lightest common surface.
        const blended = blend(value(fill), value("--color-surface-raised"));
        expect(contrastRatio(value(fg), blended)).toBeGreaterThanOrEqual(4.5);
      });
    }
  }

  for (const bg of [
    "--color-accent-solid",
    "--color-accent-solid-hover",
    "--color-accent-solid-pressed",
  ]) {
    it(`--color-accent-fg on ${bg} reaches 4.5:1`, () => {
      expect(contrastRatio(value("--color-accent-fg"), value(bg))).toBeGreaterThanOrEqual(4.5);
    });
  }

  for (const bg of ["--color-danger-solid", "--color-danger-solid-hover"]) {
    it(`--color-fg on ${bg} reaches 4.5:1`, () => {
      expect(contrastRatio(value("--color-fg"), value(bg))).toBeGreaterThanOrEqual(4.5);
    });
  }

  it("--color-fg-inverse on --color-surface-inverse reaches 4.5:1", () => {
    expect(
      contrastRatio(value("--color-fg-inverse"), value("--color-surface-inverse")),
    ).toBeGreaterThanOrEqual(4.5);
  });

  for (const bg of surfaces) {
    it(`the focus ring reaches 3:1 against ${bg}`, () => {
      expect(contrastRatio(value("--color-focus"), value(bg))).toBeGreaterThanOrEqual(3);
    });
  }
});

/** Blends a translucent `rgb(r g b / a)` colour over an opaque hex colour, returning hex. */
function blend(top: string, bottom: string): string {
  const t = /rgb\((\d+) (\d+) (\d+) \/ ([\d.]+)\)/.exec(top);
  const b = /#([0-9a-f]{6})/i.exec(bottom);
  if (!t || !b?.[1]) throw new Error(`Cannot blend ${top} over ${bottom}`);
  const alpha = Number(t[4]);
  const base = Number.parseInt(b[1], 16);
  const channels = [(base >> 16) & 255, (base >> 8) & 255, base & 255].map((c, i) =>
    Math.round(Number(t[i + 1]) * alpha + c * (1 - alpha)),
  );
  return `#${channels.map((c) => c.toString(16).padStart(2, "0")).join("")}`;
}
