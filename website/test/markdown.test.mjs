import assert from "node:assert/strict";
import { test } from "node:test";

import { renderMarkdown } from "../src/lib/markdown.mjs";

const plain = { resolveLink: (href) => href, resolveImage: () => null };

test("raw HTML in Markdown is shown as text", () => {
  const { html } = renderMarkdown(
    'Before <img src=x onerror="alert(1)"> after\n\n<script>alert(1)</script>\n',
    plain,
  );
  assert.ok(!html.includes("<img"), html);
  assert.ok(!html.includes("<script"), html);
  assert.ok(html.includes("&lt;script&gt;"), html);
});
