import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";

import ts from "typescript";
import { describe, expect, it } from "vitest";

/**
 * Every word people read in Studio comes from the catalogs in `locales/`, so it exists in
 * English and German. This test fails on text written straight into a component: JSX text,
 * and string literals given to props that people read or hear.
 */

const root = join(import.meta.dirname, "..");

/** The design-system gallery is contributor documentation, written in English like docs/. */
const SKIPPED = ["pages/design-system/", "test/"];

/** Props whose value is read or announced. */
const READ_PROPS = new Set([
  "alt",
  "aria-label",
  "aria-roledescription",
  "aria-valuetext",
  "cancelLabel",
  "confirmLabel",
  "context",
  "description",
  "errorMessage",
  "heading",
  "label",
  "pendingLabel",
  "placeholder",
  "retryLabel",
  "text",
  "title",
]);

/** Names that are the same in every language. */
const NAMES = new Set(["FRAMEHALL", "FRAMEHALL Studio", "Studio", "Core"]);

function sourceFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return sourceFiles(path);
    if (!entry.name.endsWith(".tsx") || entry.name.endsWith(".test.tsx")) return [];
    return [path];
  });
}

function hasWords(text: string): boolean {
  const trimmed = text.trim();
  return /\p{L}/u.test(trimmed) && !NAMES.has(trimmed);
}

function literalText(node: ts.Node | undefined): string | undefined {
  if (!node) return undefined;
  if (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) return node.text;
  if (ts.isTemplateExpression(node)) {
    return [node.head.text, ...node.templateSpans.map((span) => span.literal.text)].join(" ");
  }
  if (ts.isJsxExpression(node)) return literalText(node.expression);
  return undefined;
}

function findings(path: string): string[] {
  const source = ts.createSourceFile(
    path,
    readFileSync(path, "utf8"),
    ts.ScriptTarget.Latest,
    true,
    ts.ScriptKind.TSX,
  );
  const found: string[] = [];
  const report = (node: ts.Node, text: string) => {
    const { line } = source.getLineAndCharacterOfPosition(node.getStart(source));
    found.push(`${relative(root, path)}:${String(line + 1)} ${JSON.stringify(text.trim())}`);
  };
  const visit = (node: ts.Node) => {
    if (ts.isJsxText(node) && hasWords(node.text)) report(node, node.text);
    if (ts.isJsxExpression(node) && !ts.isJsxAttribute(node.parent)) {
      const text = literalText(node.expression);
      if (text !== undefined && hasWords(text)) report(node, text);
    }
    if (ts.isJsxAttribute(node) && READ_PROPS.has(node.name.getText(source))) {
      const text = literalText(node.initializer);
      if (text !== undefined && hasWords(text)) report(node, text);
    }
    // Defaults such as `pendingLabel = "Working"` in a component's props.
    if (
      ts.isBindingElement(node) &&
      READ_PROPS.has(node.name.getText(source)) &&
      node.initializer !== undefined
    ) {
      const text = literalText(node.initializer);
      if (text !== undefined && hasWords(text)) report(node, text);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

describe("translations", () => {
  it("leaves no readable text in components outside the catalogs", () => {
    const files = sourceFiles(root).filter(
      (path) => !SKIPPED.some((skipped) => relative(root, path).startsWith(skipped)),
    );
    expect(files.length).toBeGreaterThan(20);
    expect(files.flatMap(findings)).toEqual([]);
  });
});
