import { useCallback, useSyncExternalStore } from "react";

/** Subscribes to a CSS media query. Returns false where `matchMedia` is unavailable. */
export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      if (typeof window.matchMedia !== "function") return () => undefined;
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => {
        list.removeEventListener("change", onChange);
      };
    },
    [query],
  );
  const getSnapshot = () =>
    typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  return useSyncExternalStore(subscribe, getSnapshot, () => false);
}

export type ShellLayout = "phone" | "tablet" | "desktop";

/** The shell layout for the current viewport, using the design-system breakpoints. */
export function useShellLayout(): ShellLayout {
  // Keep in sync with --breakpoint-sm and --breakpoint-lg in tokens.css.
  const isTablet = useMediaQuery("(min-width: 40rem)");
  const isDesktop = useMediaQuery("(min-width: 64rem)");
  if (isDesktop) return "desktop";
  return isTablet ? "tablet" : "phone";
}
