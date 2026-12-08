// Markdown from the repository to HTML for the documentation and API sites.
//
// - Heading ids follow GitHub, so anchors written for the repository keep working.
// - Links are handed to `resolveLink`, which knows which file became which page.
// - Code is highlighted at build time into class names (no inline styles: strict CSP).
// - Every page also yields its table of contents and its sections for the search index.

import hljs from "highlight.js/lib/core";
import bash from "highlight.js/lib/languages/bash";
import diff from "highlight.js/lib/languages/diff";
import dockerfile from "highlight.js/lib/languages/dockerfile";
import ini from "highlight.js/lib/languages/ini";
import javascript from "highlight.js/lib/languages/javascript";
import json from "highlight.js/lib/languages/json";
import python from "highlight.js/lib/languages/python";
import sql from "highlight.js/lib/languages/sql";
import swift from "highlight.js/lib/languages/swift";
import typescript from "highlight.js/lib/languages/typescript";
import xml from "highlight.js/lib/languages/xml";
import yaml from "highlight.js/lib/languages/yaml";
import MarkdownIt from "markdown-it";

import { esc, slugger } from "./util.mjs";

hljs.registerLanguage("bash", bash);
hljs.registerLanguage("diff", diff);
hljs.registerLanguage("dockerfile", dockerfile);
hljs.registerLanguage("ini", ini);
hljs.registerLanguage("javascript", javascript);
hljs.registerLanguage("json", json);
hljs.registerLanguage("python", python);
hljs.registerLanguage("sql", sql);
hljs.registerLanguage("swift", swift);
hljs.registerLanguage("typescript", typescript);
hljs.registerLanguage("xml", xml);
hljs.registerLanguage("yaml", yaml);

const ALIASES = {
  sh: "bash",
  shell: "bash",
  console: "bash",
  zsh: "bash",
  toml: "ini",
  env: "ini",
  dotenv: "ini",
  js: "javascript",
  mjs: "javascript",
  ts: "typescript",
  tsx: "typescript",
  py: "python",
  yml: "yaml",
  html: "xml",
  docker: "dockerfile",
  jsonc: "json",
};

export function highlight(code, info) {
  const name = (info || "").trim().split(/\s+/)[0].toLowerCase();
  const language = ALIASES[name] ?? name;
  const body = language && hljs.getLanguage(language) ? hljs.highlight(code, { language }).value : esc(code);
  const cls = language ? ` class="hljs language-${esc(language)}"` : ' class="hljs"';
  return `<div class="code"><pre><code${cls}>${body}</code></pre></div>\n`;
}

/** Plain text of an inline token: what GitHub slugs and what search indexes. */
function inlineText(token) {
  if (!token?.children) return token?.content ?? "";
  return token.children
    .map((child) => {
      if (child.type === "text" || child.type === "code_inline") return child.content;
      if (child.type === "softbreak" || child.type === "hardbreak") return " ";
      return "";
    })
    .join("");
}

/**
 * Renders one Markdown document.
 * `resolveLink(href)` returns the URL a link should have on the site.
 * `resolveImage(src)` returns the URL of an image, or null to keep it as is.
 */
export function renderMarkdown(source, { resolveLink, resolveImage, headingIds = true }) {
  const md = new MarkdownIt({ html: false, linkify: false, typographer: false });
  const toc = [];
  const sections = [];
  let title = "";

  md.core.ruler.push("framehall_headings", (state) => {
    const slug = slugger();
    let current = null;
    const tokens = state.tokens;
    for (let i = 0; i < tokens.length; i += 1) {
      const token = tokens[i];
      if (token.type === "heading_open") {
        const text = inlineText(tokens[i + 1]).trim();
        const level = Number(token.tag.slice(1));
        const id = slug(text);
        if (headingIds) token.attrSet("id", id);
        token.meta = { id, level, text };
        if (level === 1 && !title) title = text;
        if (level === 2 || level === 3) toc.push({ id, level, text });
        if (level <= 3) {
          current = { id: level === 1 ? "" : id, title: text, text: [] };
          sections.push(current);
        }
      } else if (token.type === "inline" && current && tokens[i - 1]?.type !== "heading_open") {
        current.text.push(inlineText(token));
      }
    }
  });

  const defaultLink = md.renderer.rules.link_open ?? ((t, i, o, e, self) => self.renderToken(t, i, o));
  md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
    const token = tokens[idx];
    const href = token.attrGet("href");
    if (href) {
      const resolved = resolveLink(href);
      token.attrSet("href", resolved);
      if (/^https?:\/\//.test(resolved) && !resolved.includes("framehall.de")) {
        token.attrSet("rel", "noopener");
      }
    }
    return defaultLink(tokens, idx, options, env, self);
  };

  const defaultImage = md.renderer.rules.image;
  md.renderer.rules.image = (tokens, idx, options, env, self) => {
    const token = tokens[idx];
    const src = token.attrGet("src");
    const resolved = src ? resolveImage(src) : null;
    if (resolved) {
      token.attrSet("src", resolved.src);
      if (resolved.width) token.attrSet("width", String(resolved.width));
      if (resolved.height) token.attrSet("height", String(resolved.height));
    }
    token.attrSet("loading", "lazy");
    return defaultImage(tokens, idx, options, env, self);
  };

  md.renderer.rules.heading_open = (tokens, idx, options, env, self) => {
    const token = tokens[idx];
    const meta = token.meta;
    if (meta && meta.level >= 2 && meta.level <= 4 && headingIds) {
      return `<${token.tag} id="${esc(meta.id)}"><a class="anchor" href="#${esc(meta.id)}" aria-hidden="true" tabindex="-1">#</a>`;
    }
    return self.renderToken(tokens, idx, options);
  };

  md.renderer.rules.fence = (tokens, idx) => highlight(tokens[idx].content, tokens[idx].info);
  md.renderer.rules.code_block = (tokens, idx) => highlight(tokens[idx].content, "");
  md.renderer.rules.table_open = () => '<div class="table-scroll"><table>\n';
  md.renderer.rules.table_close = () => "</table></div>\n";

  const html = md.render(source);
  return {
    html,
    title,
    toc,
    sections: sections.map((s) => ({ id: s.id, title: s.title, text: s.text.join(" ") })),
  };
}
