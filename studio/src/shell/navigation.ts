import { House, SwatchBook, type LucideIcon } from "lucide-react";

import type en from "../i18n/locales/en.json";

export interface NavEntry {
  to: string;
  /** Catalog key of the entry's name. */
  label: `app.nav.${keyof typeof en.app.nav}`;
  icon: LucideIcon;
  /** Match only the exact path (for the start page). */
  end?: boolean;
}

export interface NavGroup {
  /** A name, the same in every language. */
  label: string;
  items: NavEntry[];
}

/**
 * Main navigation. Only screens that exist are listed: sections for libraries, sources and
 * server administration are added together with their working screens.
 */
export const navigation: NavGroup[] = [
  {
    label: "Studio",
    items: [
      { to: "/", label: "app.nav.overview", icon: House, end: true },
      { to: "/design-system", label: "app.nav.designSystem", icon: SwatchBook },
    ],
  },
];

/** Whether `entry` is the current page for `pathname`. */
export function isCurrentEntry(entry: NavEntry, pathname: string): boolean {
  if (entry.end) return pathname === entry.to;
  return pathname === entry.to || pathname.startsWith(`${entry.to}/`);
}
