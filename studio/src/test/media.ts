/**
 * jsdom has no layout engine and no matchMedia. These helpers emulate the viewport width for
 * media queries of the form "(min-width: <n>rem)" so the shell's layout switch can be tested.
 */
let widthRem = 0;
let reducedMotion = false;
const listeners = new Set<() => void>();

function matches(query: string): boolean {
  if (query.includes("prefers-reduced-motion: reduce")) return reducedMotion;
  const minWidth = /\(min-width:\s*([\d.]+)rem\)/.exec(query);
  return minWidth?.[1] !== undefined && widthRem >= Number(minWidth[1]);
}

export function installMatchMedia(): void {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    writable: true,
    value: (query: string): MediaQueryList => {
      const list = {
        get matches() {
          return matches(query);
        },
        media: query,
        onchange: null,
        addEventListener: (_type: string, listener: () => void) => listeners.add(listener),
        removeEventListener: (_type: string, listener: () => void) => listeners.delete(listener),
        addListener: (listener: () => void) => listeners.add(listener),
        removeListener: (listener: () => void) => listeners.delete(listener),
        dispatchEvent: () => false,
      };
      return list as unknown as MediaQueryList;
    },
  });
}

const widths = { phone: 24, tablet: 52, desktop: 90 } as const;

/** Sets the emulated viewport and notifies subscribed media queries. */
export function setViewport(viewport: keyof typeof widths): void {
  widthRem = widths[viewport];
  for (const listener of listeners) listener();
}

/** Emulates the "reduce motion" system setting and notifies subscribed media queries. */
export function setReducedMotion(on: boolean): void {
  reducedMotion = on;
  for (const listener of listeners) listener();
}
