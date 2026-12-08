import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

import { API_PAGES, NAV } from "../src/doc/nav.mjs";
import { REPO } from "../src/lib/common.mjs";

// The Website workflow runs only when something the sites are built from changes.
// A Markdown file outside docs/ and website/ that becomes a page has to be in its
// list, or a change to that file would not rebuild and check the sites.
test("the Website workflow watches every page's Markdown file", () => {
  const workflow = readFileSync(join(REPO, ".github", "workflows", "ci-website.yml"), "utf8");
  const files = [
    ...NAV.flatMap((group) => group.pages.map((page) => page.file)),
    ...Object.keys(API_PAGES),
  ];
  const outside = files.filter((file) => !file.startsWith("docs/") && !file.startsWith("website/"));
  assert.ok(workflow.includes("'docs/**'"));
  assert.ok(workflow.includes("'website/**'"));
  for (const file of outside) assert.ok(workflow.includes(`'${file}'`), `${file} is missing in ci-website.yml`);
});
