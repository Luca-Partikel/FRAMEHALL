import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/**
 * Waits until every finite CSS animation and transition on the page has ended. axe measures
 * colours as they are drawn, so a dialog or sheet that is still fading in fails the contrast
 * check with text that is fine once it is fully shown. Endless animations (spinners) are skipped.
 */
async function waitForAnimations(page: Page) {
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity)
        .map((animation) => animation.finished.catch(() => undefined)),
    ),
  );
}

/** Fails on any WCAG 2.2 A/AA violation axe can detect on the current page. */
export async function expectNoAxeViolations(page: Page) {
  await waitForAnimations(page);
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
    // React Aria announces a pending button's state by pointing its hidden live region at
    // the button's label. When the button then leaves the page (a form step that finished),
    // the reference stays empty for a few seconds after screen readers already spoke it.
    .exclude("[data-live-announcer]")
    .analyze();
  const violations = results.violations.map(
    (v) => `${v.id}: ${v.help} (${v.nodes.map((n) => n.target.join(" ")).join(", ")})`,
  );
  expect(violations).toEqual([]);
}

/** Fails when the page scrolls sideways at the current viewport. */
export async function expectNoHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}
