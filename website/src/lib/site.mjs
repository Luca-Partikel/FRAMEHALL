// Output tree, links and fingerprinted assets for the three sites.
//
// Production: each site is its own host (BASES). Links inside a site are root-relative,
// links to another site are absolute.
// Preview (--preview): one folder holds all three sites (www at the top, doc/ and api/
// below it) and every link is relative with explicit index.html, so the tree opens from
// disk or any static host.

import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { basename, dirname, extname, join, posix } from "node:path";

export const BASES = {
  www: "https://framehall.de/",
  doc: "https://doc.framehall.de/",
  api: "https://api.framehall.de/",
};

export const REPOSITORY = "https://github.com/Luca-Partikel/FRAMEHALL";

const PREVIEW_PREFIX = { www: "", doc: "doc/", api: "api/" };

/** The file a page path is written to: "install/" -> "install/index.html". */
export function fileOf(path) {
  return path === "" || path.endsWith("/") ? `${path}index.html` : path;
}

export class Output {
  constructor({ outDir, preview }) {
    this.outDir = outDir;
    this.preview = preview;
    this.assets = new Map(); // `${site}:${name}` -> hashed file name
    this.written = [];
  }

  /** Where a site's files go on disk. */
  siteDir(site) {
    return this.preview ? join(this.outDir, PREVIEW_PREFIX[site]) : join(this.outDir, site);
  }

  /** A link from one page (or asset) to another. */
  href(from, to) {
    const hash = to.hash ? `#${to.hash}` : "";
    if (!this.preview) {
      if (from.site === to.site) return `/${to.path}${hash}`;
      return `${BASES[to.site]}${to.path}${hash}`;
    }
    const fromFile = PREVIEW_PREFIX[from.site] + fileOf(from.path);
    const toFile = PREVIEW_PREFIX[to.site] + fileOf(to.path);
    let rel = posix.relative(posix.dirname(fromFile), toFile);
    if (rel === "") rel = posix.basename(toFile);
    return rel + hash;
  }

  /** The canonical absolute URL of a page (for <link rel=canonical>, hreflang, Open Graph). */
  absolute(site, path) {
    return BASES[site] + path;
  }

  /** Writes a page or other text file of a site. */
  write(site, path, content) {
    const file = join(this.siteDir(site), fileOf(path));
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, content);
    this.written.push(file);
  }

  /**
   * Copies a file into the site's assets/ folder under a content hash and returns its
   * path inside the site ("assets/hall.0123456789.webp").
   */
  asset(site, source, name = basename(source)) {
    return this.assetBytes(site, readFileSync(source), name);
  }

  assetBytes(site, bytes, name) {
    const key = `${site}:${name}`;
    const hash = createHash("sha256").update(bytes).digest("hex").slice(0, 10);
    const ext = extname(name);
    const hashed = `${name.slice(0, -ext.length)}.${hash}${ext}`;
    const previous = this.assets.get(key);
    if (previous && previous !== hashed) {
      throw new Error(`Two different files are both called ${name} on ${site}`);
    }
    this.assets.set(key, hashed);
    const file = join(this.siteDir(site), "assets", hashed);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, bytes);
    return `assets/${hashed}`;
  }
}
