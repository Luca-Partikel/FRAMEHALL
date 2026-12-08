// Files every site gets: the stylesheet with its fonts, scripts and icons.

import { copyFileSync, mkdirSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

/** The repository root (website/ is one of its folders). */
export const REPO = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
export const WEBSITE = join(REPO, "website");

const require = createRequire(import.meta.url);
const FONT_DIR = join(dirname(require.resolve("@fontsource-variable/mona-sans/package.json")), "files");

const FONTS = {
  "mona-sans-latin.woff2": "mona-sans-latin-standard-normal.woff2",
  "mona-sans-latin-ext.woff2": "mona-sans-latin-ext-standard-normal.woff2",
};

/** Brand icons come from Studio, so the sites and the app share one set. */
const STUDIO_PUBLIC = join(REPO, "studio", "public");

export function siteAssets(out, site, { css, scripts = [] }) {
  const names = {};
  for (const [name, file] of Object.entries(FONTS)) {
    names[name] = out.asset(site, join(FONT_DIR, file), name).slice("assets/".length);
  }
  let text = ["base.css", ...css]
    .map((file) => readFileSync(join(WEBSITE, "src", "styles", file), "utf8"))
    .join("\n");
  text = text.replace(/@asset\/([\w.-]+)/g, (_, name) => {
    if (!names[name]) throw new Error(`Unknown asset ${name} in a stylesheet`);
    return names[name];
  });
  const stylesheet = out.assetBytes(site, Buffer.from(text), "site.css");
  const scriptPaths = scripts.map((file) => out.asset(site, join(WEBSITE, "src", "scripts", file)));
  const icons = {
    svg: out.asset(site, join(STUDIO_PUBLIC, "favicon.svg")),
    ico: out.asset(site, join(STUDIO_PUBLIC, "favicon.ico")),
    touch: out.asset(site, join(STUDIO_PUBLIC, "apple-touch-icon.png")),
  };
  // Browsers ask for /favicon.ico on their own.
  const root = out.siteDir(site);
  mkdirSync(root, { recursive: true });
  copyFileSync(join(STUDIO_PUBLIC, "favicon.ico"), join(root, "favicon.ico"));
  return { stylesheet, scripts: scriptPaths, icons };
}

/** Turns the site-relative asset paths into links from one page. */
export function linkAssets(out, from, assets) {
  const to = (path) => out.href(from, { site: from.site, path });
  return {
    stylesheet: to(assets.stylesheet),
    scripts: assets.scripts.map(to),
    icons: { svg: to(assets.icons.svg), ico: to(assets.icons.ico), touch: to(assets.icons.touch) },
  };
}
