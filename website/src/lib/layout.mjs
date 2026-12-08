// The HTML document shell and small pieces every site shares.

import { esc } from "./util.mjs";

/** Logo A: frame corners in amethyst with an F, heavier strokes for small sizes. */
export function mark() {
  return `<svg viewBox="0 0 64 64" fill="none" aria-hidden="true" focusable="false"><path class="mark-frame" d="M13.5 24.5V13.5h11M39.5 13.5h11v11M50.5 39.5v11h-11M24.5 50.5h-11v-11" stroke-width="5.5" stroke-linecap="round" stroke-linejoin="round"/><path d="M26 21.5h14M26 32h10M26 21.5v21" stroke="currentColor" stroke-width="5.5" stroke-linecap="round"/></svg>`;
}

/** Mark and wordmark as one link; `siteName` adds "Docs" or "API" beside it. */
export function brand(href, label, siteName = "") {
  const name = siteName ? `<span class="site-name">${esc(siteName)}</span>` : "";
  return `<a class="brand" href="${esc(href)}" aria-label="${esc(label)}">${mark()}<span class="wordmark" aria-hidden="true">FRAMEHALL</span>${name}</a>`;
}

export const icons = {
  arrow: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`,
  external: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>`,
  menu: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true" focusable="false" width="18" height="18"><path d="M4 7h16M4 12h16M4 17h16"/></svg>`,
  search: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" aria-hidden="true" focusable="false"><circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/></svg>`,
};

/**
 * A complete HTML document. Everything is served from the site itself: no inline
 * scripts or styles, so the sites run under a strict Content-Security-Policy.
 */
export function htmlDocument({
  lang,
  title,
  description,
  canonical,
  alternates = [],
  stylesheet,
  scripts = [],
  icons: iconLinks,
  ogImage,
  bodyClass = "",
  body,
  noindex = false,
}) {
  const alt = alternates
    .map((a) => `<link rel="alternate" hreflang="${esc(a.lang)}" href="${esc(a.href)}">`)
    .join("\n");
  const og = [
    `<meta property="og:type" content="website">`,
    `<meta property="og:site_name" content="FRAMEHALL">`,
    `<meta property="og:title" content="${esc(title)}">`,
    description ? `<meta property="og:description" content="${esc(description)}">` : "",
    canonical ? `<meta property="og:url" content="${esc(canonical)}">` : "",
    ogImage ? `<meta property="og:image" content="${esc(ogImage)}">` : "",
    ogImage ? `<meta name="twitter:card" content="summary_large_image">` : "",
  ]
    .filter(Boolean)
    .join("\n");
  return `<!DOCTYPE html>
<html lang="${esc(lang)}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${esc(title)}</title>
${description ? `<meta name="description" content="${esc(description)}">` : ""}
${noindex ? `<meta name="robots" content="noindex">` : ""}
${canonical ? `<link rel="canonical" href="${esc(canonical)}">` : ""}
${alt}
<meta name="theme-color" content="#0b0b0d">
<meta name="color-scheme" content="dark">
${og}
<link rel="icon" href="${esc(iconLinks.svg)}" type="image/svg+xml">
<link rel="icon" href="${esc(iconLinks.ico)}" sizes="48x48">
<link rel="apple-touch-icon" href="${esc(iconLinks.touch)}">
<link rel="stylesheet" href="${esc(stylesheet)}">
${scripts.map((s) => `<script src="${esc(s)}" defer></script>`).join("\n")}
</head>
<body${bodyClass ? ` class="${esc(bodyClass)}"` : ""}>
${body}
</body>
</html>
`;
}
