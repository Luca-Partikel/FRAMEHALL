import axe from "axe-core";
import { expect } from "vitest";

/**
 * Runs axe-core on a rendered tree and fails with a readable list of violations.
 *
 * jsdom cannot compute colours or layout, so `color-contrast` is checked elsewhere: by the
 * token contrast tests and by the Playwright accessibility checks in a real browser.
 * `region` is off because components are rendered outside a page with landmarks. Media is not
 * preloaded: jsdom never loads it, and axe would wait 10 seconds for it.
 */
export async function expectNoAxeViolations(container: Element): Promise<void> {
  const results = await axe.run(container, {
    preload: false,
    rules: {
      "color-contrast": { enabled: false },
      region: { enabled: false },
    },
  });
  const violations = results.violations.map(
    (v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(", ")})`,
  );
  expect(violations).toEqual([]);
}
