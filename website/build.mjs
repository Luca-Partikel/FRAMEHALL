// Builds the three FRAMEHALL websites as static files:
//   dist/www  framehall.de       product site (German at /, English at /en/)
//   dist/doc  doc.framehall.de   documentation, rendered from docs/ and other Markdown files
//   dist/api  api.framehall.de   API reference, rendered from core/openapi.json
//
// node build.mjs            production build into dist/
// node build.mjs --preview  one folder (dist-preview/) with relative links, for a look on disk

import { rmSync } from "node:fs";
import { join } from "node:path";

import { buildApi } from "./src/api/build.mjs";
import { WEBSITE } from "./src/lib/common.mjs";
import { Output } from "./src/lib/site.mjs";
import { buildDoc } from "./src/doc/build.mjs";
import { buildWww } from "./src/www/build.mjs";

const preview = process.argv.includes("--preview");
const outDir = process.env.FRAMEHALL_SITE_OUT ?? join(WEBSITE, preview ? "dist-preview" : "dist");
rmSync(outDir, { recursive: true, force: true });

const out = new Output({ outDir, preview });
buildWww(out);
buildDoc(out);
buildApi(out);

console.log(`website: ${out.written.length} pages in ${outDir}`);
