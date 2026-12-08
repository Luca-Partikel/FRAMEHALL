import AxeBuilder from "@axe-core/playwright";
import { expect, type Page } from "@playwright/test";

/**
 * Waits until the page holds still: no finite CSS animation or transition is running, no
 * React Aria overlay is entering or exiting, and no open dialog is drawn see-through. axe
 * measures colours as they are drawn, so a dialog that is still fading in fails the contrast
 * check with text that is fine once it is fully shown. React Aria first mounts an overlay at
 * opacity 0 and starts its enter animation a few frames later, so a single look at
 * `document.getAnimations()` right after the dialog appears can find nothing to wait for. The
 * page has to stay still for a few frames in a row. Endless animations (spinners) are skipped.
 */
async function waitForAnimations(page: Page) {
  await page.evaluate(async () => {
    const nextFrame = () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => {
          resolve();
        });
      });
    const seeThrough = (element: Element) => {
      for (let node: Element | null = element; node; node = node.parentElement) {
        if (getComputedStyle(node).opacity !== "1") return true;
      }
      return false;
    };
    const deadline = performance.now() + 10_000;
    let stillFrames = 0;
    while (stillFrames < 3 && performance.now() < deadline) {
      await nextFrame();
      const running = document
        .getAnimations()
        .filter(
          (animation) =>
            animation.playState === "running" &&
            animation.effect?.getComputedTiming().endTime !== Infinity,
        );
      const settling =
        document.querySelector("[data-entering], [data-exiting]") !== null ||
        [...document.querySelectorAll("[role=dialog], [role=alertdialog]")].some(seeThrough);
      if (running.length === 0 && !settling) {
        stillFrames += 1;
      } else {
        stillFrames = 0;
        await Promise.all(running.map((animation) => animation.finished.catch(() => undefined)));
      }
    }
  });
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
