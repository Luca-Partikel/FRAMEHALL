// The page frame shared by doc.framehall.de and api.framehall.de: header with search,
// the index on the left, the page, its outline on the right.

import { linkAssets } from "./common.mjs";
import { brand, htmlDocument, icons } from "./layout.mjs";
import { REPOSITORY } from "./site.mjs";
import { esc } from "./util.mjs";

/**
 * groups: [{ title, items: [{ to: {site, path, hash}, label, html?, children? }] }]
 * current: the page being written ({ site, path }).
 */
export function navHtml(out, from, groups) {
  const item = (entry) => {
    const href = out.href(from, entry.to);
    const current = entry.to.site === from.site && entry.to.path === from.path && !entry.to.hash;
    const label = entry.html ?? esc(entry.label);
    const lang = entry.lang ? ` lang="${esc(entry.lang)}"` : "";
    const children = entry.children?.length ? `<ul>${entry.children.map(item).join("")}</ul>` : "";
    return `<li><a href="${esc(href)}"${current ? ' aria-current="page"' : ""}${lang}>${label}</a>${children}</li>`;
  };
  return groups
    .map(
      (g) => `<div class="nav-group"><h2>${esc(g.title)}</h2><ul>${g.items.map(item).join("")}</ul></div>`,
    )
    .join("");
}

function searchBox(id, { indexHref, rootHref, placeholder }) {
  return `<div class="search" data-index="${esc(indexHref)}" data-root="${esc(rootHref)}">
  ${icons.search}
  <label class="visually-hidden" for="${id}">${esc(placeholder)}</label>
  <input id="${id}" type="search" placeholder="${esc(placeholder)}" autocomplete="off" spellcheck="false" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="${id}-results">
  <kbd>/</kbd>
  <ul class="results" id="${id}-results" role="listbox" hidden></ul>
</div>`;
}

export function referencePage({
  out,
  from,
  assets,
  siteLabel,
  title,
  pageTitle,
  description,
  nav,
  toc = [],
  content,
  pager,
  sourceFile,
  searchIndex,
  headLinks,
  lang = "en",
  noindex = false,
}) {
  const rootHref = out.href(from, { site: from.site, path: "" });
  const search = {
    indexHref: out.href(from, { site: from.site, path: searchIndex }),
    rootHref: rootHref.endsWith("index.html") ? rootHref.slice(0, -"index.html".length) : rootHref,
    placeholder: siteLabel === "API" ? "Search the API" : "Search the docs",
  };
  const links = headLinks
    .map(
      (l) =>
        `<li${l.optional ? ' class="optional"' : ""}><a href="${esc(l.href ?? out.href(from, l.to))}"${l.current ? ' aria-current="page"' : ""}>${esc(l.label)}</a></li>`,
    )
    .join("");
  const tocHtml = toc.length
    ? `<aside class="doc-toc" aria-labelledby="toc-title"><h2 id="toc-title">On this page</h2><ul>${toc
        .map((t) => `<li class="l${t.level}"><a href="#${esc(t.id)}">${esc(t.text)}</a></li>`)
        .join("")}</ul></aside>`
    : "";
  const pagerHtml = pager
    ? `<nav class="pager" aria-label="Previous and next page">${
        pager.prev
          ? `<a class="prev" href="${esc(out.href(from, pager.prev.to))}" rel="prev"><span>Previous</span>${esc(pager.prev.label)}</a>`
          : ""
      }${
        pager.next
          ? `<a class="next" href="${esc(out.href(from, pager.next.to))}" rel="next"><span>Next</span>${esc(pager.next.label)}</a>`
          : ""
      }</nav>`
    : "";
  const source = sourceFile
    ? `<p class="source">This page is <a href="${REPOSITORY}/blob/main/${esc(sourceFile)}">${esc(sourceFile)}</a> in the repository. Corrections are welcome as pull requests.</p>`
    : "";
  const www = (path) => out.href(from, { site: "www", path });
  const body = `<a class="skip" href="#main">Skip to content</a>
<header class="doc-head">
  <div class="bar">
    ${brand(rootHref, `FRAMEHALL ${siteLabel} home`, siteLabel)}
    ${searchBox("q", search)}
    <ul class="head-links">${links}</ul>
  </div>
</header>
<details class="doc-drawer">
  <summary>${icons.menu}Contents <span>· ${esc(pageTitle)}</span></summary>
  <div class="drawer-body">
    ${searchBox("q2", search)}
    <nav aria-label="${esc(siteLabel)} pages">${nav}</nav>
  </div>
</details>
<div class="doc-layout">
  <nav class="doc-nav" aria-label="${esc(siteLabel)} pages">${nav}</nav>
  <main id="main" class="doc-main">
    <article class="prose">
${content}
    </article>
    <footer class="page-foot">${pagerHtml}${source}</footer>
  </main>
  ${tocHtml}
</div>
<footer class="doc-foot">
  <div class="wrap">
    <p>FRAMEHALL · Open source (AGPL-3.0) · Non-commercial project</p>
    <ul>
      <li><a href="${esc(www(""))}">framehall.de</a></li>
      <li><a href="${REPOSITORY}">GitHub</a></li>
      <li><a href="${esc(www("en/legal-notice/"))}">Legal notice</a></li>
      <li><a href="${esc(www("en/privacy/"))}">Privacy</a></li>
      <li><a href="${esc(www("impressum/"))}" lang="de">Impressum</a></li>
    </ul>
  </div>
</footer>`;
  return htmlDocument({
    lang,
    title,
    description,
    canonical: out.absolute(from.site, from.path),
    ...linkAssets(out, from, assets),
    body,
    noindex,
  });
}
