/** A design token as declared in tokens.css. */
export interface DesignToken {
  /** Custom property name including the leading dashes, e.g. `--color-canvas`. */
  name: string;
  /** Declared value, whitespace-normalised. */
  value: string;
  /** Token group derived from the name, e.g. `color`, `text`, `radius`. */
  group: string;
}

const declaration = /(--[a-z0-9-]+)\s*:\s*([^;]+);/gi;

/**
 * Extracts the base token declarations from tokens.css.
 *
 * Wildcard resets (`--color-*: initial`) are skipped, and only the first
 * declaration of a name counts: later ones are responsive or reduced-motion
 * overrides of the same token.
 */
export function parseTokens(css: string): DesignToken[] {
  const withoutComments = css.replace(/\/\*[\s\S]*?\*\//g, "");
  const tokens = new Map<string, DesignToken>();
  for (const match of withoutComments.matchAll(declaration)) {
    const [, name, rawValue] = match;
    if (!name || rawValue === undefined || tokens.has(name)) continue;
    const value = rawValue.replace(/\s+/g, " ").trim();
    if (value === "initial") continue;
    tokens.set(name, { name, value, group: tokenGroup(name) });
  }
  return [...tokens.values()];
}

function tokenGroup(name: string): string {
  const stem = name.slice(2);
  if (stem === "spacing") return "spacing";
  if (stem.startsWith("inset-shadow")) return "shadow";
  const [first] = stem.split("-");
  return first ?? stem;
}

/** Parses `#rrggbb` or `rgb(r g b / a)` into channels 0–255 and alpha 0–1. */
export function parseColor(value: string): { r: number; g: number; b: number; a: number } {
  const hex = /^#([0-9a-f]{6})$/i.exec(value);
  if (hex?.[1]) {
    const n = Number.parseInt(hex[1], 16);
    return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255, a: 1 };
  }
  const rgb = /^rgb\(\s*(\d+)\s+(\d+)\s+(\d+)\s*(?:\/\s*([\d.]+))?\s*\)$/i.exec(value);
  if (rgb) {
    return {
      r: Number(rgb[1]),
      g: Number(rgb[2]),
      b: Number(rgb[3]),
      a: rgb[4] === undefined ? 1 : Number(rgb[4]),
    };
  }
  throw new Error(`Unsupported colour value: ${value}`);
}

function channel(c: number): number {
  const v = c / 255;
  return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
}

function luminance(color: { r: number; g: number; b: number }): number {
  return 0.2126 * channel(color.r) + 0.7152 * channel(color.g) + 0.0722 * channel(color.b);
}

/** WCAG 2.x contrast ratio of `foreground` over an opaque `background`. */
export function contrastRatio(foreground: string, background: string): number {
  const bg = parseColor(background);
  if (bg.a !== 1) throw new Error(`Background must be opaque: ${background}`);
  const fg = parseColor(foreground);
  const blended = {
    r: fg.r * fg.a + bg.r * (1 - fg.a),
    g: fg.g * fg.a + bg.g * (1 - fg.a),
    b: fg.b * fg.a + bg.b * (1 - fg.a),
  };
  const [light, dark] = [luminance(blended), luminance(bg)].sort((a, b) => b - a) as [
    number,
    number,
  ];
  return (light + 0.05) / (dark + 0.05);
}
