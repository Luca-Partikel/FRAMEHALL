import { type ReactNode } from "react";
import { NavLink } from "react-router";

import { cx } from "./cx";

export interface TabNavItem {
  to: string;
  label: string;
  /** Match only the exact path (the section's first page). */
  end?: boolean;
}

export interface TabNavProps {
  /** Names the navigation landmark ("Sources"). */
  label: string;
  items: readonly TabNavItem[];
  /** Shown at the end of the row (a count, an action). */
  trailing?: ReactNode;
}

/**
 * Pages of one section as a row of links. Real links, so the address, history and new tabs
 * work; the current page carries `aria-current="page"`.
 */
export function TabNav({ label, items, trailing }: TabNavProps) {
  return (
    <div className="mb-8 flex items-end gap-4 border-b border-line">
      <nav aria-label={label} className="-mb-px min-w-0 flex-1 overflow-x-auto">
        <ul className="flex gap-1">
          {items.map((item) => (
            <li key={item.to} className="shrink-0">
              <NavLink
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  cx(
                    "inline-flex h-11 items-center border-b-2 px-3 text-body font-medium outline-none",
                    "rounded-t-md transition-colors duration-(--duration-fast) ease-standard",
                    "focus-visible:ring-2 focus-visible:ring-focus focus-visible:ring-inset",
                    isActive
                      ? "border-accent text-fg"
                      : "border-transparent text-fg-muted hover:text-fg",
                  )
                }
              >
                {item.label}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      {trailing && <div className="shrink-0 pb-2">{trailing}</div>}
    </div>
  );
}
