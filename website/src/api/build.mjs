// api.framehall.de: the API reference, rendered from core/openapi.json (OpenAPI 3.1),
// next to the API guide (docs/API.md). It describes the API of every FRAMEHALL server;
// there is no live API on this host.

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { pageRegistry, pageUrl, resolvers } from "../doc/build.mjs";
import { API_PAGES } from "../doc/nav.mjs";
import { REPO, siteAssets } from "../lib/common.mjs";
import { highlight, renderMarkdown } from "../lib/markdown.mjs";
import { navHtml, referencePage } from "../lib/reference.mjs";
import { REPOSITORY } from "../lib/site.mjs";
import { esc, excerpt, textOf } from "../lib/util.mjs";

const SITE = "api";
const SPEC_FILE = "core/openapi.json";

/** Order and names of the tags (the spec itself lists none). */
const TAGS = [
  ["system", "System", "Identify a server before signing in."],
  ["setup", "First-run setup", "Create the first administrator with the setup code."],
  ["auth", "Authentication", "Sign in, refresh, sign out, sessions and passwords."],
  ["users", "Users", "Accounts, roles and their sessions."],
  ["profiles", "Profiles", "Profiles with PINs, pictures and content limits."],
  ["settings", "Server settings", "Settings for the whole server."],
  ["audit", "Audit log", "Who changed what, and when."],
  ["events", "Events", "Tickets for the live event WebSocket."],
  ["libraries", "Libraries", "Folders as libraries, scans and the folder picker."],
  ["items", "Items", "Films, series, episodes, the home rows, watch progress and My List."],
  ["metadata", "Metadata and artwork", "Matching, artwork and provider credits."],
  ["search", "Search", "Search and suggestions."],
  ["playback", "Playback", "Playback sessions, decisions and streams."],
  ["downloads", "Offline downloads", "Copies of titles for watching offline."],
  ["jobs", "Jobs", "Background jobs and their progress."],
  ["sources", "Source Manager", "Providers, lookups, downloads and subscriptions."],
  ["health", "Health", "Liveness and readiness checks."],
];

/** Where each tag is explained in the guide (docs/API.md), by heading prefix. */
const GUIDE_HEADINGS = {
  system: "GET /api/v1/system/info",
  setup: "First-run setup",
  auth: "Authentication",
  users: "Users",
  profiles: "Profiles",
  settings: "Server settings",
  audit: "Audit log",
  events: "Events (WebSocket)",
  libraries: "Libraries",
  items: "Items",
  metadata: "Metadata and artwork",
  search: "Search",
  playback: "Playback sessions",
  downloads: "Offline downloads",
  health: "GET /health/live",
};

const sample = (version) => `{
  "product": "FRAMEHALL",
  "version": "${version}",
  "api_version": "v1",
  "server_name": "Living room"
}`;

const METHODS = ["get", "post", "put", "patch", "delete", "head", "options"];

export function buildApi(out) {
  const assets = siteAssets(out, SITE, { css: ["docs.css"], scripts: ["site.js", "reference.js"] });
  const specText = readFileSync(join(REPO, SPEC_FILE), "utf8");
  const spec = JSON.parse(specText);
  const schemas = spec.components?.schemas ?? {};
  out.write(SITE, "openapi.json", specText);

  // Operations by tag, in the order of the spec's paths.
  const ops = [];
  for (const [path, item] of Object.entries(spec.paths)) {
    for (const method of METHODS) {
      const op = item[method];
      if (!op) continue;
      ops.push({ path, method, op, tag: op.tags?.[0] ?? "other" });
    }
  }
  const tags = TAGS.filter(([id]) => ops.some((o) => o.tag === id));
  const unknown = [...new Set(ops.map((o) => o.tag))].filter((t) => !TAGS.some(([id]) => id === t));
  for (const id of unknown) tags.push([id, id[0].toUpperCase() + id.slice(1), ""]);

  // The guide pages (Markdown from the repository).
  const registry = pageRegistry();
  const guides = Object.entries(API_PAGES).map(([file, path]) => {
    const from = { site: SITE, path };
    const result = renderMarkdown(readFileSync(join(REPO, file), "utf8"), resolvers(out, from, file, registry, SITE));
    return { file, path, from, ...result };
  });
  const guide = guides.find((g) => g.path === "guide/");

  const opId = (o) => o.op.operationId ?? `${o.method}-${o.path}`.replace(/[^a-z0-9]+/gi, "-");
  const tagPath = (id) => `reference/${id}/`;

  // Search: operations, schemas and guide sections.
  const search = [];
  for (const o of ops) {
    const tag = tags.find(([id]) => id === o.tag);
    search.push({
      p: `${tag[1]} · ${o.method.toUpperCase()} ${o.path}`,
      s: o.op.summary ?? "",
      u: `${pageUrl(out, tagPath(o.tag))}#${opId(o)}`,
      x: excerpt(textOf(o.op.description ?? ""), 600),
    });
  }
  for (const [name, schema] of Object.entries(schemas)) {
    search.push({
      p: "Schema",
      s: name,
      u: `${pageUrl(out, "schemas/")}#${schemaId(name)}`,
      x: excerpt(`${schema.description ?? ""} ${Object.keys(schema.properties ?? {}).join(" ")}`, 400),
    });
  }
  for (const g of guides) {
    for (const s of g.sections) {
      search.push({
        p: g.title,
        s: s.id ? s.title : "",
        u: s.id ? `${pageUrl(out, g.path)}#${s.id}` : pageUrl(out, g.path),
        x: excerpt(s.text, 1000),
      });
    }
  }
  const searchIndex = out.assetBytes(SITE, Buffer.from(JSON.stringify(search)), "search.json");

  const nav = (from) => {
    const reference = tags.map(([id, label]) => ({
      to: { site: SITE, path: tagPath(id) },
      label,
      children:
        from.path === tagPath(id)
          ? ops
              .filter((o) => o.tag === id)
              .map((o) => ({
                to: { site: SITE, path: tagPath(id), hash: opId(o) },
                html: `<span class="method ${o.method}">${o.method.toUpperCase()}</span>${esc(o.op.summary ?? o.path)}`,
              }))
          : [],
    }));
    return navHtml(out, from, [
      {
        title: "Guide",
        items: [
          { to: { site: SITE, path: "" }, label: "Overview" },
          { to: { site: SITE, path: "guide/" }, label: "Conventions and authentication" },
          { to: { site: SITE, path: "guide/sources/" }, label: "Source Manager guide" },
          { to: { site: SITE, path: "schemas/" }, label: "Schemas" },
        ],
      },
      { title: "Reference", items: reference },
    ]);
  };

  const headLinks = (from) => [
    { to: { site: "www", path: "" }, label: "framehall.de", optional: true },
    { to: { site: "doc", path: "" }, label: "Docs" },
    { href: REPOSITORY, label: "GitHub", optional: true },
  ];

  const ctx = { out, schemas, guide, tagPath };
  const pageList = [
    { path: "", label: "Overview" },
    ...guides.map((g) => ({ path: g.path, label: g.title })),
    ...tags.map(([id, label]) => ({ path: tagPath(id), label })),
    { path: "schemas/", label: "Schemas" },
  ];
  const pager = (path) => {
    const i = pageList.findIndex((p) => p.path === path);
    const make = (p) => p && { to: { site: SITE, path: p.path }, label: p.label };
    return { prev: make(pageList[i - 1]), next: make(pageList[i + 1]) };
  };
  const write = (from, page) =>
    out.write(
      SITE,
      from.path,
      referencePage({
        out,
        from,
        assets,
        siteLabel: "API",
        nav: nav(from),
        searchIndex,
        headLinks: headLinks(from),
        pager: pager(from.path),
        ...page,
      }),
    );

  // Overview
  {
    const from = { site: SITE, path: "" };
    const spec31 = spec.openapi;
    const tagList = tags
      .map(([id, label, note]) => {
        const count = ops.filter((o) => o.tag === id).length;
        return `<li><a href="${esc(out.href(from, { site: SITE, path: tagPath(id) }))}">${esc(label)}<span>${esc(note)} ${count} ${count === 1 ? "endpoint" : "endpoints"}</span></a></li>`;
      })
      .join("");
    const content = `<h1>FRAMEHALL API</h1>
<p class="lead">Everything Studio and the apps do goes through this API. Every FRAMEHALL server serves it under <code>/api/v1</code>; this site describes it and runs no API of its own.</p>
<h2 id="basics">Basics</h2>
<ul>
<li><strong>Base URL:</strong> your server, for example <code>https://framehall.example/api/v1</code>. Health checks are at <code>/health/live</code> and <code>/health/ready</code>.</li>
<li><strong>Format:</strong> JSON, with times in RFC 3339 and errors as <a href="${esc(out.href(from, { site: SITE, path: "guide/", hash: "errors" }))}">problem details (RFC 9457)</a>.</li>
<li><strong>Authentication:</strong> apps send <code>Authorization: Bearer &lt;access token&gt;</code>; browsers use cookies with a CSRF token. <a href="${esc(out.href(from, { site: SITE, path: "guide/", hash: "authentication" }))}">How sign-in, refresh and sessions work</a>.</li>
<li><strong>Live events:</strong> a WebSocket at <code>/api/v1/events</code>. <a href="${esc(out.href(from, { site: SITE, path: "guide/", hash: "events-websocket" }))}">Event types and tickets</a>.</li>
<li><strong>OpenAPI:</strong> the whole contract as <a href="${esc(out.href(from, { site: SITE, path: "openapi.json" }))}">openapi.json</a> (OpenAPI ${esc(spec31)}, Core ${esc(spec.info?.version ?? "")}), the same file as <code>core/openapi.json</code> in the repository. The <code>framehall openapi</code> command prints it too.</li>
</ul>
<h2 id="example">A first request</h2>
<p>The server introduces itself without a sign-in:</p>
${highlight("curl https://framehall.example/api/v1/system/info", "bash")}${highlight(sample(spec.info?.version ?? "0.1.0"), "json")}
<h2 id="reference">Reference</h2>
<ul class="tag-list">${tagList}</ul>
<blockquote><p><strong>Before 1.0</strong>, minor versions may change the API. The <a href="${esc(out.href(from, { site: "doc", path: "changelog/" }))}">changelog</a> lists every change.</p></blockquote>`;
    write(from, {
      title: "FRAMEHALL API reference",
      pageTitle: "Overview",
      description: "The API of FRAMEHALL Core: endpoints, schemas, authentication and live events.",
      toc: [
        { id: "basics", level: 2, text: "Basics" },
        { id: "example", level: 2, text: "A first request" },
        { id: "reference", level: 2, text: "Reference" },
      ],
      content,
    });
  }

  // Guides
  for (const g of guides) {
    write(g.from, {
      title: `${g.title} – FRAMEHALL API`,
      pageTitle: g.title,
      description: excerpt(g.sections[0]?.text ?? "", 160),
      toc: g.toc,
      content: g.html,
      sourceFile: g.file,
    });
  }

  // One page per tag
  for (const [id, label, note] of tags) {
    const from = { site: SITE, path: tagPath(id) };
    const tagOps = ops.filter((o) => o.tag === id);
    const guideLink = guideAnchor(guide, id);
    const index = `<ul class="op-index">${tagOps
      .map(
        (o) =>
          `<li><span class="method ${o.method}">${o.method.toUpperCase()}</span><a href="#${esc(opId(o))}"><code>${esc(o.path)}</code></a></li>`,
      )
      .join("")}</ul>`;
    const content = `<h1>${esc(label)}</h1>
<p class="lead">${esc(note)}${
      guideLink
        ? ` <a href="${esc(out.href(from, { site: SITE, path: "guide/", hash: guideLink }))}">Read the guide on ${esc(label.toLowerCase())}</a>.`
        : ""
    }</p>
${index}
${tagOps.map((o) => operationHtml(ctx, from, o, opId(o))).join("\n")}`;
    write(from, {
      title: `${label} – FRAMEHALL API`,
      pageTitle: label,
      description: note,
      toc: tagOps.map((o) => ({ id: opId(o), level: 2, text: o.op.summary ?? `${o.method.toUpperCase()} ${o.path}` })),
      content,
      sourceFile: SPEC_FILE,
    });
  }

  // Schemas
  {
    const from = { site: SITE, path: "schemas/" };
    const names = Object.keys(schemas).sort((a, b) => displayName(a).localeCompare(displayName(b)));
    const content = `<h1>Schemas</h1>
<p class="lead">Every object the API sends or accepts. Fields marked <em>required</em> are always present in responses and must be sent in requests.</p>
${names.map((name) => schemaSection(ctx, from, name)).join("\n")}`;
    write(from, {
      title: "Schemas – FRAMEHALL API",
      pageTitle: "Schemas",
      description: "Every object of the FRAMEHALL API.",
      content,
      sourceFile: SPEC_FILE,
    });
  }

  // 404
  {
    const from = { site: SITE, path: "404.html" };
    write(from, {
      title: "Page not found – FRAMEHALL API",
      pageTitle: "Page not found",
      content: `<h1>Page not found</h1><p class="lead">This page doesn’t exist. This site describes the API; the API itself runs on your FRAMEHALL server. Start from the <a href="${esc(out.href(from, { site: SITE, path: "" }))}">overview</a>.</p>`,
      noindex: true,
      pager: null,
    });
  }
}

function guideAnchor(guide, tag) {
  const prefix = GUIDE_HEADINGS[tag];
  if (!guide || !prefix) return null;
  return guide.toc.find((t) => t.text.startsWith(prefix))?.id ?? null;
}

/** Python module paths name the two SubtitleOut schemas apart; show the short name. */
function displayName(name) {
  const parts = name.split("__");
  return parts.length > 2 ? `${parts.at(-1)} (${parts.slice(1, -1).join(".")})` : name;
}

function schemaId(name) {
  return `schema-${name.replace(/[^A-Za-z0-9_-]/g, "-")}`;
}

function refName(ref) {
  return ref.replace("#/components/schemas/", "");
}

/** A compact type expression, with links to named schemas. */
function typeHtml(ctx, from, schema) {
  if (!schema || Object.keys(schema).length === 0) return "any";
  if (schema.$ref) {
    const name = refName(schema.$ref);
    return `<a href="${esc(ctx.out.href(from, { site: SITE, path: "schemas/", hash: schemaId(name) }))}">${esc(displayName(name))}</a>`;
  }
  if (schema.anyOf || schema.oneOf) {
    return (schema.anyOf ?? schema.oneOf).map((s) => typeHtml(ctx, from, s)).join(" | ");
  }
  if (schema.const !== undefined) return esc(JSON.stringify(schema.const));
  if (schema.type === "array") return `array of ${typeHtml(ctx, from, schema.items)}`;
  if (schema.type === "object" && schema.additionalProperties && typeof schema.additionalProperties === "object") {
    return `map of ${typeHtml(ctx, from, schema.additionalProperties)}`;
  }
  if (Array.isArray(schema.type)) return schema.type.map(esc).join(" | ");
  const base = schema.type ?? "any";
  return schema.format ? `${esc(base)} (${esc(schema.format)})` : esc(base);
}

function constraints(schema) {
  const s = schema.anyOf ? (schema.anyOf.find((x) => x.type !== "null") ?? schema) : schema;
  const out = [];
  const add = (label, value) => value !== undefined && out.push(`${label} ${esc(JSON.stringify(value))}`);
  add("default", schema.default);
  add("min length", s.minLength);
  add("max length", s.maxLength);
  add("minimum", s.minimum);
  add("above", s.exclusiveMinimum);
  add("maximum", s.maximum);
  add("min items", s.minItems);
  add("max items", s.maxItems);
  if (s.pattern) out.push(`pattern <code>${esc(s.pattern)}</code>`);
  let html = out.length ? `<span class="constraints">${out.join(" · ")}</span>` : "";
  if (s.enum) html += `<span class="enum">${s.enum.map((v) => `<code>${esc(String(v))}</code>`).join("")}</span>`;
  return html;
}

/** Plain-text summary for descriptions: Markdown, rendered without outside links. */
function md(text) {
  if (!text) return "";
  return renderMarkdown(text, {
    resolveLink: (href) => href,
    resolveImage: () => null,
    headingIds: false,
  }).html;
}

function propertiesTable(ctx, from, schema, depth = 0, prefix = "") {
  const props = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  const rows = [];
  for (const [name, prop] of Object.entries(props)) {
    rows.push(`<tr><td><span class="name">${esc(prefix + name)}</span>${required.has(name) ? '<span class="req">required</span>' : ""}</td><td><span class="type">${typeHtml(ctx, from, prop)}</span>${constraints(prop)}</td><td>${md(prop.description)}</td></tr>`);
    const inner = prop.type === "object" && prop.properties ? prop : prop.items?.type === "object" && prop.items.properties ? prop.items : null;
    if (inner && depth < 2) rows.push(propertiesRows(ctx, from, inner, depth + 1, `${prefix}${name}${inner === prop ? "" : "[]"}.`));
  }
  if (rows.length === 0) return "";
  return `<div class="table-scroll"><table class="params"><thead><tr><th>Field</th><th>Type</th><th>Description</th></tr></thead><tbody>${rows.join("")}</tbody></table></div>`;
}

function propertiesRows(ctx, from, schema, depth, prefix) {
  const html = propertiesTable(ctx, from, schema, depth, prefix);
  const match = /<tbody>([\s\S]*)<\/tbody>/.exec(html);
  return match ? match[1] : "";
}

/** The fields of a body: inline for objects, behind a link for named schemas. */
function bodyHtml(ctx, from, schema) {
  if (!schema) return "";
  const target = schema.$ref ? ctx.schemas[refName(schema.$ref)] : schema;
  const type = `<p class="type">${typeHtml(ctx, from, schema)}</p>`;
  if (target?.type === "object" && target.properties) {
    return `${type}<details class="schema-block"><summary>Fields</summary>${propertiesTable(ctx, from, target)}</details>`;
  }
  if (target?.enum) return `${type}${constraints(target)}`;
  return type;
}

function operationHtml(ctx, from, o, id) {
  const { op, method, path } = o;
  const pathHtml = esc(path).replace(/\{([^}]+)\}/g, '<span class="param">{$1}</span>');
  const auth = op.security?.length ? "Needs an access token" : "No access token";
  const params = op.parameters ?? [];
  const paramRows = params
    .map(
      (p) => `<tr><td><span class="name">${esc(p.name)}</span><span class="in">${esc(p.in)}</span>${p.required ? '<span class="req">required</span>' : ""}</td><td><span class="type">${typeHtml(ctx, from, p.schema)}</span>${constraints(p.schema ?? {})}</td><td>${md(p.description ?? p.schema?.description)}</td></tr>`,
    )
    .join("");
  const paramsHtml = params.length
    ? `<h3>Parameters</h3><div class="table-scroll"><table class="params"><thead><tr><th>Name</th><th>Type</th><th>Description</th></tr></thead><tbody>${paramRows}</tbody></table></div>`
    : "";
  let bodySection = "";
  if (op.requestBody) {
    const content = op.requestBody.content ?? {};
    bodySection = `<h3>Request body${op.requestBody.required ? "" : " (optional)"}</h3>${Object.entries(content)
      .map(([type, c]) => `<p><code>${esc(type)}</code></p>${bodyHtml(ctx, from, c.schema)}`)
      .join("")}`;
  }
  const responses = Object.entries(op.responses ?? {})
    .map(([status, r]) => {
      const content = Object.entries(r.content ?? {});
      let body;
      if (!status.startsWith("2") && content.length) {
        // Errors are problem details (RFC 9457), whatever the content types say.
        const named = content.find(([, c]) => c.schema?.$ref);
        body = `<div><code>application/problem+json</code> <span class="type">${named ? typeHtml(ctx, from, named[1].schema) : "ProblemDetails"}</span></div>`;
      } else {
        body = content
          .map(([type, c]) => {
            const showFields = type.includes("json");
            return `<div><code>${esc(type)}</code> ${showFields ? bodyHtml(ctx, from, c.schema) : `<span class="type">${typeHtml(ctx, from, c.schema)}</span>`}</div>`;
          })
          .join("");
      }
      return `<li><span class="status s${esc(status[0])}">${esc(status)}</span><div>${md(r.description)}${body}</div></li>`;
    })
    .join("");
  return `<section class="op" id="${esc(id)}">
  <div class="op-head">
    <h2>${esc(op.summary ?? `${method.toUpperCase()} ${path}`)}</h2>
    <p class="endpoint"><span class="method ${method}">${method.toUpperCase()}</span><span class="path">${pathHtml}</span></p>
    <p class="op-meta"><span class="auth">${auth}</span><span>Operation <code>${esc(op.operationId ?? "")}</code></span></p>
  </div>
  ${op.description ? `<div class="desc">${md(op.description)}</div>` : ""}
  ${paramsHtml}
  ${bodySection}
  <h3>Responses</h3>
  <ul class="responses">${responses}</ul>
</section>`;
}

function schemaSection(ctx, from, name) {
  const schema = ctx.schemas[name];
  let body = "";
  if (schema.type === "object" || schema.properties) body = propertiesTable(ctx, from, schema);
  else body = `<p class="type">${typeHtml(ctx, from, { ...schema, title: undefined })}</p>${constraints(schema)}`;
  return `<section class="schema" id="${esc(schemaId(name))}">
  <h2>${esc(displayName(name))}</h2>
  ${schema.description ? md(schema.description) : ""}
  ${body}
</section>`;
}
