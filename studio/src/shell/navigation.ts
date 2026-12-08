import {
  Download,
  House,
  Library,
  MonitorSmartphone,
  Settings,
  SwatchBook,
  UserRound,
  UsersRound,
  type LucideIcon,
} from "lucide-react";

import type { Permission } from "../api/permissions";
import type en from "../i18n/locales/en.json";

export interface NavEntry {
  to: string;
  /** Catalog key of the entry's name. */
  label: `app.nav.${keyof typeof en.app.nav}`;
  icon: LucideIcon;
  /** Match only the exact path (for the start page). */
  end?: boolean;
  /** Listed only for sessions with this permission. */
  permission?: Permission;
}

export interface NavGroup {
  /** Catalog key of the group's name. */
  label: `app.navGroups.${keyof typeof en.app.navGroups}`;
  items: NavEntry[];
}

/** Main navigation. Only screens that exist are listed. */
export const navigation: NavGroup[] = [
  {
    label: "app.navGroups.studio",
    items: [
      { to: "/", label: "app.nav.overview", icon: House, end: true },
      { to: "/design-system", label: "app.nav.designSystem", icon: SwatchBook },
    ],
  },
  {
    label: "app.navGroups.media",
    items: [
      {
        to: "/libraries",
        label: "app.nav.libraries",
        icon: Library,
        permission: "libraries.manage",
      },
      { to: "/sources", label: "app.nav.sources", icon: Download, permission: "sources.manage" },
    ],
  },
  {
    label: "app.navGroups.account",
    items: [
      {
        to: "/account/profiles",
        label: "app.nav.profiles",
        icon: UserRound,
        permission: "profiles.manage",
      },
      {
        to: "/account/devices",
        label: "app.nav.devices",
        icon: MonitorSmartphone,
        permission: "sessions.own",
      },
    ],
  },
  {
    label: "app.navGroups.server",
    items: [
      { to: "/users", label: "app.nav.users", icon: UsersRound, permission: "users.read" },
      { to: "/settings", label: "app.nav.settings", icon: Settings, permission: "settings.manage" },
    ],
  },
];

/** The groups and entries a session with `permissions` may open; empty groups are left out. */
export function visibleNavigation(permissions: ReadonlySet<Permission> | undefined): NavGroup[] {
  return navigation
    .map((group) => ({
      ...group,
      items: group.items.filter(
        (entry) => !entry.permission || (permissions?.has(entry.permission) ?? false),
      ),
    }))
    .filter((group) => group.items.length > 0);
}

/** Whether `entry` is the current page for `pathname`. */
export function isCurrentEntry(entry: NavEntry, pathname: string): boolean {
  if (entry.end) return pathname === entry.to;
  return pathname === entry.to || pathname.startsWith(`${entry.to}/`);
}
