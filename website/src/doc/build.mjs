// doc.framehall.de: the repository's Markdown documentation as a website.

import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { join, posix } from "node:path";

import { REPO, siteAssets } from "../lib/common.mjs";
import { imageSize } from "../lib/images.mjs";
import { renderMarkdown } from "../lib/markdown.mjs";
import { navHtml, referencePage } from "../lib/reference.mjs";
import { fileOf, REPOSITORY } from "../lib/site.mjs";
import { esc, excerpt } from "../lib/util.mjs";
import { API_PAGES, NAV } from "./nav.mjs";

const SITE = "doc";

const HEAD_LINKS = [
  { to: { site: "www", path: "" }, label: "framehall.de", optional: true },
  { to: { site: "api", path: "" }, label: "API" },
  { href: REPOSITORY, label: "GitHub", optional: true },
];

/** A page's address in the search index, relative to the site's root. */
export function pageUrl(out, slug) {
  return out.preview ? fileOf(slug) : slug;
}

/** Every page of the documentation, in reading order, with its ADR children. */
export function docPages() {
  const pages = [];
  for (const group of NAV) {
    for (const page of group.pages) {
      const entry = { ...page, group: group.title, children: [] };
      pages.push(entry);
      if (page.adr) {
        const dir = join(REPO, "docs", "adr");
        for (const name of readdirSync(dir).sort()) {
          if (!name.endsWith(".md") || name.startsWith("0000-")) continue;
          const child = {
            slug: `${page.slug}${name.replace(/\.md$/, "")}/`,
            file: `docs/adr/${name}`,
            group: group.title,
            parent: entry,
            children: [],
          };
          entry.children.push(child);
          pages.push(child);
        }
      }
    }
  }
  return pages;
}

/** Repository path -> where it lives on the sites. */
export function pageRegistry() {
  const registry = new Map();
  for (const page of docPages()) registry.set(page.file, { site: SITE, path: page.slug });
  for (const [file, path] of Object.entries(API_PAGES)) registry.set(file, { site: "api", path });
  return registry;
}

/**
 * Link and image resolvers for one Markdown file. Relative links that name a file that
 * became a page go to that page; everything else in the repository goes to GitHub.
 */
export function resolvers(out, from, file, registry, site) {
  const dir = posix.dirname(file);
  const repoPath = (path) => {
    const clean = decodeURI(path);
    return clean.startsWith("/") ? posix.normalize(clean.slice(1)) : posix.normalize(posix.join(dir, clean));
  };
  return {
    resolveLink(href) {
      const own = /^(www|doc|api):(.*)$/.exec(href);
      if (own) {
        const [path, hash] = own[2].split("#");
        return out.href(from, { site: own[1], path, hash });
      }
      if (/^[a-z][a-z0-9+.-]*:/i.test(href) || href.startsWith("//") || href.startsWith("#")) return href;
      const [path, hash] = href.split("#");
      const target = repoPath(path).replace(/\/$/, "");
      if (target.startsWith("..")) return href;
      const page = registry.get(target);
      if (page) return out.href(from, { ...page, hash });
      const full = join(REPO, target);
      const kind = existsSync(full) && statSync(full).isDirectory() ? "tree" : "blob";
      return `${REPOSITORY}/${kind}/main/${target}${hash ? `#${hash}` : ""}`;
    },
    resolveImage(src) {
      if (/^[a-z][a-z0-9+.-]*:/i.test(src)) return null;
      const target = repoPath(src);
      const full = join(REPO, target);
      if (!existsSync(full)) return null;
      const path = out.asset(site, full, target.replaceAll("/", "-"));
      let size = {};
      try {
        size = imageSize(full);
      } catch {
        // SVG and other formats keep their own size.
      }
      return { src: out.href(from, { site, path }), ...size };
    },
  };
}

export function buildDoc(out) {
  const assets = siteAssets(out, SITE, { css: ["docs.css"], scripts: ["site.js", "reference.js"] });
  const pages = docPages();
  const registry = pageRegistry();

  // Render every page first: titles feed the navigation and the search index.
  const rendered = pages.map((page) => {
    const from = { site: SITE, path: page.slug };
    const source = readFileSync(join(REPO, page.file), "utf8");
    const result = renderMarkdown(source, resolvers(out, from, page.file, registry, SITE));
    return { page, from, ...result };
  });

  const searchEntries = [];
  for (const r of rendered) {
    const pageTitle = r.title || r.page.label;
    for (const s of r.sections) {
      searchEntries.push({
        p: pageTitle,
        s: s.id ? s.title : "",
        u: s.id ? `${pageUrl(out, r.page.slug)}#${s.id}` : pageUrl(out, r.page.slug),
        x: excerpt(s.text, 1200),
      });
    }
  }
  const searchIndex = out.assetBytes(SITE, Buffer.from(JSON.stringify(searchEntries)), "search.json");

  const navGroups = (from) =>
    NAV.map((group) => ({
      title: group.title,
      items: pages
        .filter((p) => p.group === group.title && !p.parent)
        .map((p) => ({
          to: { site: SITE, path: p.slug },
          label: p.label,
          lang: p.lang,
          // ADRs only unfold inside their own section.
          children:
            p.children.length && (from.path === p.slug || p.children.some((c) => c.slug === from.path))
              ? p.children.map((c) => ({
                  to: { site: SITE, path: c.slug },
                  label: rendered.find((r) => r.page === c).title.replace(/^ADR-\d+:\s*/, ""),
                }))
              : [],
        })),
    }));

  rendered.forEach((r, i) => {
    const prev = rendered[i - 1];
    const next = rendered[i + 1];
    const label = (x) => x.page.label ?? x.title;
    const html = referencePage({
      out,
      from: r.from,
      assets,
      siteLabel: "Docs",
      title: r.page.slug === "" ? "FRAMEHALL documentation" : `${r.title || r.page.label} – FRAMEHALL docs`,
      pageTitle: r.title || r.page.label,
      description: excerpt(r.sections[0]?.text || "", 160),
      nav: navHtml(out, r.from, navGroups(r.from)),
      toc: r.toc,
      content: r.html,
      pager: {
        prev: prev && { to: { site: SITE, path: prev.page.slug }, label: label(prev) },
        next: next && { to: { site: SITE, path: next.page.slug }, label: label(next) },
      },
      sourceFile: r.page.file.startsWith("website/content/") ? null : r.page.file,
      searchIndex,
      headLinks: HEAD_LINKS,
      lang: r.page.lang ?? "en",
    });
    out.write(SITE, r.page.slug, html);
  });

  notFound(out, assets, navGroups({ site: SITE, path: "404.html" }), searchIndex);
}

function notFound(out, assets, groups, searchIndex) {
  const from = { site: SITE, path: "404.html" };
  out.write(
    SITE,
    "404.html",
    referencePage({
      out,
      from,
      assets,
      siteLabel: "Docs",
      title: "Page not found – FRAMEHALL docs",
      pageTitle: "Page not found",
      nav: navHtml(out, from, groups),
      content: `<h1>Page not found</h1><p class="lead">This page doesn’t exist, or it moved. Try the search, or start from the <a href="${esc(out.href(from, { site: SITE, path: "" }))}">overview</a>.</p>`,
      searchIndex,
      headLinks: HEAD_LINKS,
      noindex: true,
    }),
  );
}

