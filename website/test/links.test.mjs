// Builds the production sites into a temporary folder and checks every page:
// internal links and anchors resolve, images have sizes and text alternatives, and
// nothing would break the Content-Security-Policy (no inline scripts or styles).

import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

const WEBSITE = join(dirname(fileURLToPath(import.meta.url)), "..");
const HOSTS = { "framehall.de": "www", "doc.framehall.de": "doc", "api.framehall.de": "api" };
let out;
const pages = new Map(); // "site:/path" -> html

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

before(() => {
  out = mkdtempSync(join(tmpdir(), "framehall-website-"));
  execFileSync(process.execPath, ["build.mjs"], {
    cwd: WEBSITE,
    env: { ...process.env, FRAMEHALL_SITE_OUT: out },
    stdio: "pipe",
  });
  for (const site of ["www", "doc", "api"]) {
    for (const file of walk(join(out, site))) {
      if (file.endsWith(".html")) pages.set(`${site}:${file.slice(join(out, site).length)}`, readFileSync(file, "utf8"));
    }
  }
});

after(() => rmSync(out, { recursive: true, force: true }));

function target(site, url) {
  const [path, hash] = url.split("#");
  let file = join(out, site, decodeURI(path));
  if (path.endsWith("/")) file = join(file, "index.html");
  return { file, hash };
}

function ids(html) {
  return new Set([...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]));
}

test("every site has its pages", () => {
  for (const site of ["www", "doc", "api"]) {
    assert.ok(pages.has(`${site}:/index.html`), `${site} has no index.html`);
    assert.ok(pages.has(`${site}:/404.html`), `${site} has no 404.html`);
  }
  assert.ok(pages.has("www:/en/index.html"));
  assert.ok(pages.size > 60, `only ${pages.size} pages`);
});

test("internal links and anchors resolve", () => {
  const broken = [];
  for (const [key, html] of pages) {
    const [site, path] = key.split(":");
    const pageIds = ids(html);
    for (const m of html.matchAll(/\s(?:href|src)="([^"]+)"/g)) {
      const url = m[1].replaceAll("&amp;", "&");
      let toSite = site;
      let ref = url;
      const absolute = /^https:\/\/([^/]+)(\/.*)?$/.exec(url);
      if (absolute) {
        if (!HOSTS[absolute[1]]) continue;
        toSite = HOSTS[absolute[1]];
        ref = absolute[2] ?? "/";
      } else if (/^[a-z]+:/.test(url)) {
        continue;
      }
      if (ref.startsWith("#")) {
        if (ref.length > 1 && !pageIds.has(decodeURIComponent(ref.slice(1)))) broken.push(`${key} -> ${url}`);
        continue;
      }
      assert.ok(ref.startsWith("/"), `${key}: relative link ${url} in a production page`);
      const t = target(toSite, ref);
      if (!existsSync(t.file)) {
        broken.push(`${key} -> ${url}`);
        continue;
      }
      if (t.hash && t.file.endsWith(".html")) {
        const other = readFileSync(t.file, "utf8");
        if (!ids(other).has(decodeURIComponent(t.hash))) broken.push(`${key} -> ${url} (anchor)`);
      }
    }
    void path;
  }
  assert.deepEqual(broken, []);
});

test("pages work under the strict Content-Security-Policy", () => {
  for (const [key, html] of pages) {
    assert.doesNotMatch(html, /<script(?![^>]*\ssrc=)[^>]*>/, `${key} has an inline script`);
    assert.doesNotMatch(html, /<style[\s>]/, `${key} has a <style> element`);
    assert.doesNotMatch(html, /\sstyle="/, `${key} has a style attribute`);
    assert.doesNotMatch(html, /\son[a-z]+="/, `${key} has an inline event handler`);
    assert.doesNotMatch(html, /https?:\/\/(?!framehall\.de|doc\.framehall\.de|api\.framehall\.de)[^"]+"[^>]*>\s*<\/script>|<link[^>]+href="https?:\/\/(?!(doc\.|api\.)?framehall\.de)/, `${key} loads from another origin`);
  }
});

test("images have a size and a text alternative", () => {
  for (const [key, html] of pages) {
    for (const m of html.matchAll(/<img\s[^>]*>/g)) {
      const tag = m[0];
      assert.match(tag, /\salt="/, `${key}: ${tag}`);
      if (!/\.svg"/.test(tag)) {
        assert.match(tag, /\swidth="\d+"/, `${key}: ${tag}`);
        assert.match(tag, /\sheight="\d+"/, `${key}: ${tag}`);
      }
    }
  }
});

test("ids are unique on every page", () => {
  for (const [key, html] of pages) {
    const all = [...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]);
    const dupes = all.filter((id, i) => all.indexOf(id) !== i);
    assert.deepEqual([...new Set(dupes)], [], key);
  }
});

test("German and English pages point at each other", () => {
  const de = pages.get("www:/index.html");
  const en = pages.get("www:/en/index.html");
  assert.match(de, /<html lang="de">/);
  assert.match(en, /<html lang="en">/);
  assert.match(de, /hreflang="en" href="https:\/\/framehall\.de\/en\/"/);
  assert.match(en, /hreflang="de" href="https:\/\/framehall\.de\/"/);
});

test("German pages use du, not Sie", () => {
  for (const key of ["www:/index.html", "www:/impressum/index.html", "www:/datenschutz/index.html", "doc:/de/schnellstart/index.html"]) {
    const text = pages.get(key).replace(/<[^>]+>/g, " ");
    assert.doesNotMatch(text, /\b(Sie|Ihnen|Ihre?[mnrs]?)\b/, key);
  }
});
