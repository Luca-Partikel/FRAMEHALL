// framehall.de: the product site in German (/) and English (/en/), the legal pages and 404.

import { readFileSync } from "node:fs";
import { join } from "node:path";

import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import json from "highlight.js/lib/languages/json";

import { linkAssets, REPO, siteAssets, WEBSITE } from "../lib/common.mjs";
import { imageSize } from "../lib/images.mjs";
import { brand, htmlDocument, icons } from "../lib/layout.mjs";
import { REPOSITORY } from "../lib/site.mjs";
import { esc } from "../lib/util.mjs";
import { de, en } from "./content.mjs";
import { legalPages } from "./legal.mjs";

hljs.registerLanguage("bash", bash);
hljs.registerLanguage("json", json);

const SITE = "www";
const SCREENS = join(WEBSITE, "static", "screens");
const BRAND = join(REPO, "studio", "src", "assets", "brand");
const README_IMAGES = join(REPO, "docs", "assets", "readme");

export function buildWww(out) {
  const assets = siteAssets(out, SITE, { css: ["www.css"], scripts: ["site.js"] });

  const hall = [960, 1600, 2560].map((w) => ({
    w,
    path: out.asset(SITE, join(BRAND, `hall-${w}.webp`)),
  }));
  const hallSize = imageSize(join(BRAND, "hall-2560.webp"));
  const image = (file, dir = SCREENS) => ({ path: out.asset(SITE, join(dir, file)), ...imageSize(join(dir, file)) });
  const ogImage = out.asset(SITE, join(README_IMAGES, "social-preview.jpg"));
  const library = image("library.jpg", README_IMAGES);

  const pages = [de, en];
  for (const t of pages) {
    const from = { site: SITE, path: t.path };
    const other = t === de ? en : de;
    const ctx = makeContext(out, from, assets);
    const shots = {};
    for (const [key, value] of Object.entries(t.screens.shots)) {
      shots[key] = Array.isArray(value[0])
        ? value.map(([file, alt]) => ({ ...image(file), alt }))
        : { ...image(value[0]), alt: value[1] };
    }
    const body = landing(t, other, ctx, {
      hall: { srcset: hall.map((h) => `${ctx.asset(h.path)} ${h.w}w`).join(", "), src: ctx.asset(hall[1].path), ...hallSize },
      shots,
      library: { ...library, src: ctx.asset(library.path) },
    });
    out.write(
      SITE,
      t.path,
      htmlDocument({
        lang: t.lang,
        title: t.title,
        description: t.description,
        canonical: out.absolute(SITE, t.path),
        alternates: [
          { lang: "de", href: out.absolute(SITE, de.path) },
          { lang: "en", href: out.absolute(SITE, en.path) },
          { lang: "x-default", href: out.absolute(SITE, de.path) },
        ],
        ogImage: out.absolute(SITE, ogImage),
        ...linkAssets(out, from, assets),
        body,
      }),
    );
  }

  legalPages(out, { assets, makeContext, header, footer, de, en });
  notFound(out, assets);
}

/** Link helpers bound to one page. */
export function makeContext(out, from, assets) {
  return {
    from,
    asset: (path) => out.href(from, { site: SITE, path }),
    link(ref) {
      if (ref.startsWith("#")) return ref;
      const colon = ref.indexOf(":");
      const kind = ref.slice(0, colon);
      const rest = ref.slice(colon + 1);
      if (kind === "repo") return rest ? `${REPOSITORY}/blob/main/${rest}` : REPOSITORY;
      const [path, hash] = rest.split("#");
      return out.href(from, { site: kind, path, hash });
    },
    assets,
  };
}

function navList(t, ctx, langHref) {
  const items = t.nav
    .map(([ref, label]) => `<li><a href="${esc(sectionLink(t, ctx, ref))}">${esc(label)}</a></li>`)
    .join("");
  const lang = `<li><a class="lang" href="${esc(langHref)}" hreflang="${t.lang === "de" ? "en" : "de"}" lang="${t.lang === "de" ? "en" : "de"}" title="${esc(t.langSwitch.title)}"><abbr title="${esc(t.langSwitch.label)}">${esc(t.langSwitch.short)}</abbr></a></li>`;
  return `<ul>${items}${lang}</ul>`;
}

export function header(t, ctx, langHref, { onHero = true } = {}) {
  const home = ctx.link(`www:${t.path}`);
  const nav = navList(t, ctx, langHref);
  return `<a class="skip" href="#main">${esc(t.skip)}</a>
<header class="site-head${onHero ? "" : " page-head"}">
  <div class="wrap">
    ${brand(home, t.home)}
    <nav class="site-nav" aria-label="${t.lang === "de" ? "Hauptnavigation" : "Main"}">${nav}</nav>
    <details class="menu">
      <summary>${icons.menu}<span>${esc(t.menu)}</span></summary>
      <nav class="site-nav" aria-label="${t.lang === "de" ? "Hauptnavigation" : "Main"}">${nav}</nav>
    </details>
  </div>
</header>`;
}

export function footer(t, ctx) {
  const columns = t.footer.columns
    .map(
      ([title, links]) => `<div><h2>${esc(title)}</h2><ul>${links
        .map(([ref, label]) => `<li><a href="${esc(sectionLink(t, ctx, ref))}">${esc(label)}</a></li>`)
        .join("")}</ul></div>`,
    )
    .join("");
  return `<footer class="site-foot">
  <div class="wrap">
    <div class="foot-grid">
      <div class="foot-brand">${brand(ctx.link(`www:${t.path}`), t.home)}<p>${esc(t.footer.tagline)}</p></div>
      ${columns}
    </div>
    <div class="foot-small">${t.footer.small.map((s) => `<p>${esc(s)}</p>`).join("")}</div>
  </div>
</footer>`;
}

/** Footer anchors point at the landing page from every page of the site. */
function sectionLink(t, ctx, ref) {
  if (!ref.startsWith("#")) return ctx.link(ref);
  if (ctx.from.path === t.path) return ref;
  return ctx.link(`www:${t.path}${ref}`);
}

function landing(t, other, ctx, media) {
  const langHref = ctx.link(`www:${other.path}`);
  const h = t.hero;
  const s = t.screens;
  const shot = (img, cls, eager = false) =>
    `<figure class="shot ${cls}"><img src="${esc(ctx.asset(img.path))}" width="${img.width}" height="${img.height}" alt="${esc(img.alt)}"${eager ? "" : ' loading="lazy"'} decoding="async"><figcaption>${esc(img.alt)}</figcaption></figure>`;
  const features = t.features.groups
    .map(
      (g) => `<section class="feature" aria-labelledby="f-${esc(slug(g.title))}">
  <h3 id="f-${esc(slug(g.title))}">${esc(g.title)}${g.tag ? `<span class="tag">${esc(g.tag)}</span>` : ""}</h3>
  <ul>${g.items.map(([strong, rest]) => `<li><strong>${esc(strong)}</strong>${esc(rest)}</li>`).join("")}</ul>
</section>`,
    )
    .join("\n");
  const commands = hljs.highlight(t.install.commands.join("\n"), { language: "bash" }).value;
  const sample = hljs.highlight(
    `{\n  "product": "FRAMEHALL",\n  "version": "${coreVersion()}",\n  "api_version": "v1",\n  "server_name": "${t.lang === "de" ? "Wohnzimmer" : "Living room"}"\n}`,
    { language: "json" },
  ).value;
  const sampleCall = hljs.highlight("curl https://framehall.example/api/v1/system/info", { language: "bash" }).value;

  return `${header(t, ctx, langHref)}
<main id="main">
  <section class="hero" aria-labelledby="hero-title">
    <picture><img src="${esc(media.hall.src)}" srcset="${esc(media.hall.srcset)}" sizes="100vw" width="${media.hall.width}" height="${media.hall.height}" alt="${esc(h.image)}" fetchpriority="high"></picture>
    <div class="wrap">
      <div class="hero-copy">
        <h1 id="hero-title" class="display">${esc(h.title)}</h1>
        <p class="lead">${esc(h.lead)}</p>
        <div class="actions">
          <a class="btn btn-primary btn-lg" href="${esc(ctx.link(h.primary[0]))}">${esc(h.primary[1])}</a>
          <a class="btn btn-secondary btn-lg" href="${esc(ctx.link(h.secondary[0]))}">${esc(h.secondary[1])}${icons.external}</a>
        </div>
        <ul class="facts">${h.facts.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>
      </div>
    </div>
  </section>

  <section class="band" aria-labelledby="statement-title">
    <div class="wrap statement">
      <h2 id="statement-title" class="display">${esc(t.statement.title)}</h2>
      <div class="body">${t.statement.body.map((p) => `<p>${esc(p)}</p>`).join("")}</div>
    </div>
  </section>

  <section class="band" id="${s.id}" aria-labelledby="screens-title">
    <div class="wrap">
      <div class="band-head">
        <h2 id="screens-title" class="display">${esc(s.title)}</h2>
        <p>${esc(s.lead)}</p>
      </div>
      <div class="shots">
        ${shot(media.shots.tv, "tv")}
        ${shot(media.shots.tablet, "tablet")}
      </div>
      <div class="shots">
        <div class="note"><h3>${esc(s.apps.title)}</h3><p>${esc(s.apps.text)}</p></div>
        ${media.shots.phones.map((p) => shot(p, "phone")).join("\n        ")}
      </div>
      <div class="shots">
        ${media.shots.studio.map((p) => shot(p, "half")).join("\n        ")}
        <div class="note"><h3>${esc(s.studio.title)}</h3><p>${esc(s.studio.text)}</p></div>
      </div>
      <p class="fineprint">${esc(s.fineprint)}</p>
    </div>
  </section>

  <section class="band" id="${t.features.id}" aria-labelledby="features-title">
    <div class="wrap">
      <div class="band-head">
        <h2 id="features-title" class="display">${esc(t.features.title)}</h2>
        <p>${esc(t.features.lead)}</p>
      </div>
      <div class="features">
${features}
      </div>
    </div>
  </section>

  <section class="band" id="${t.install.id}" aria-labelledby="install-title">
    <div class="wrap">
      <div class="install">
        <div class="copy-col">
          <h2 id="install-title" class="display">${esc(t.install.title)}</h2>
          <p>${esc(t.install.text)}</p>
          <dl class="reqs">${t.install.reqs.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
          <p><a class="btn btn-secondary" href="${esc(ctx.link(t.install.guide[0]))}">${esc(t.install.guide[1])}${icons.arrow}</a></p>
        </div>
        <figure class="terminal">
          <div class="code"><div class="bar">${esc(t.install.terminalTitle)}</div><pre><code class="hljs language-bash">${commands}</code></pre></div>
          <figcaption>${esc(t.install.caption)}</figcaption>
        </figure>
      </div>
      <ul class="after">${t.install.after.map(([k, v]) => `<li><strong>${esc(k)}</strong>${esc(v)}</li>`).join("")}</ul>
    </div>
  </section>

  <section class="band" id="${t.status.id}" aria-labelledby="status-title">
    <div class="wrap">
      <div class="band-head">
        <h2 id="status-title" class="display">${esc(t.status.title)}</h2>
        <p>${esc(t.status.lead)}</p>
      </div>
      <div class="status">
        ${t.status.columns
          .map(
            (c) => `<section class="${c.kind}"><h3>${esc(c.title)}</h3><ul>${c.items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></section>`,
          )
          .join("\n        ")}
      </div>
      <p class="callout"><strong>${esc(t.status.callout[0])}</strong>${esc(t.status.callout[1])}</p>
    </div>
  </section>

  <section class="band" id="${t.dev.id}" aria-labelledby="dev-title">
    <div class="wrap dev">
      <div class="copy-col">
        <h2 id="dev-title" class="display">${esc(t.dev.title)}</h2>
        <p>${esc(t.dev.text)}</p>
        <ul class="links">${t.dev.links
          .map(([ref, label, note]) => `<li><a href="${esc(ctx.link(ref))}">${esc(label)}<span>${esc(note)}</span></a></li>`)
          .join("")}</ul>
      </div>
      <figure class="terminal">
        <div class="code"><div class="bar">${esc(t.dev.sampleTitle)}</div><pre><code class="hljs language-bash">${sampleCall}</code>

<code class="hljs language-json">${sample}</code></pre></div>
      </figure>
    </div>
  </section>

  <section class="band" id="${t.open.id}" aria-labelledby="open-title">
    <div class="wrap open">
      <img src="${esc(media.library.src)}" width="${media.library.width}" height="${media.library.height}" alt="${esc(t.open.image)}" loading="lazy" decoding="async">
      <div class="copy-col">
        <h2 id="open-title" class="display">${esc(t.open.title)}</h2>
        ${t.open.text.map((p) => `<p>${esc(p)}</p>`).join("")}
        <div class="actions">
          <a class="btn btn-primary" href="${esc(ctx.link(t.open.primary[0]))}">${esc(t.open.primary[1])}${icons.external}</a>
          <a class="btn btn-secondary" href="${esc(ctx.link(t.open.secondary[0]))}">${esc(t.open.secondary[1])}</a>
        </div>
      </div>
    </div>
  </section>
</main>
${footer(t, ctx)}`;
}

/** The Core version the OpenAPI document was exported from. */
function coreVersion() {
  return JSON.parse(readFileSync(join(REPO, "core", "openapi.json"), "utf8")).info?.version ?? "0.1.0";
}

function slug(text) {
  return text.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
}

function notFound(out, assets) {
  const from = { site: SITE, path: "404.html" };
  const ctx = makeContext(out, from, assets);
  const body = `<main id="main" class="not-found">
  <div class="wrap">
    ${brand(ctx.link("www:"), de.home)}
    <h1 class="display">Diese Seite gibt es nicht.</h1>
    <p lang="en">This page doesn’t exist.</p>
    <div class="actions">
      <a class="btn btn-primary" href="${esc(ctx.link("www:"))}">Zur Startseite</a>
      <a class="btn btn-secondary" href="${esc(ctx.link("www:en/"))}" lang="en">English home page</a>
    </div>
  </div>
</main>`;
  out.write(
    SITE,
    "404.html",
    htmlDocument({
      lang: "de",
      title: "Seite nicht gefunden – FRAMEHALL",
      noindex: true,
      ...linkAssets(out, from, assets),
      body,
    }),
  );
}
