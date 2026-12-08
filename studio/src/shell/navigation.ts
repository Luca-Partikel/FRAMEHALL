import { House, SwatchBook, type LucideIcon } from "lucide-react";

export interface NavEntry {
  to: string;
  label: string;
  icon: LucideIcon;
  /** Match only the exact path (for the start page). */
  end?: boolean;
}

export interface NavGroup {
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
      { to: "/", label: "Overview", icon: House, end: true },
      { to: "/design-system", label: "Design system", icon: SwatchBook },
    ],
  },
];

/** Whether `entry` is the current page for `pathname`. */
export function isCurrentEntry(entry: NavEntry, pathname: string): boolean {
  if (entry.end) return pathname === entry.to;
  return pathname === entry.to || pathname.startsWith(`${entry.to}/`);
}
