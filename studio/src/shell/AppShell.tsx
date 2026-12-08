import { Menu } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Outlet, useLocation } from "react-router";

import { IconButton } from "../design-system/Button";
import { cx } from "../design-system/cx";
import { NavItem, NavSection } from "../design-system/Navigation";
import { Sheet } from "../design-system/Sheet";
import { Wordmark } from "../design-system/Wordmark";
import { AccountMenu } from "./AccountMenu";
import { isCurrentEntry, navigation } from "./navigation";
import { ServerStatus } from "./ServerStatus";
import { useShellLayout } from "./use-media-query";

function MainNavigation({
  compact = false,
  onNavigate,
}: {
  compact?: boolean;
  onNavigate?: () => void;
}) {
  const { pathname } = useLocation();
  return (
    <nav aria-label="Main" className="flex flex-col gap-6">
      {navigation.map((group) => (
        <NavSection key={group.label} label={group.label} compact={compact}>
          {group.items.map((entry) => (
            <li key={entry.to}>
              <NavItem
                href={entry.to}
                label={entry.label}
                icon={<entry.icon />}
                compact={compact}
                isCurrent={isCurrentEntry(entry, pathname)}
                onPress={onNavigate}
              />
            </li>
          ))}
        </NavSection>
      ))}
    </nav>
  );
}

/**
 * The Studio frame: a sidebar on desktop, an icon rail on tablets and a top bar with a
 * navigation sheet on phones. Moves focus to the main region after client-side navigation.
 */
export function AppShell() {
  const layout = useShellLayout();
  const { pathname } = useLocation();
  const mainRef = useRef<HTMLElement>(null);
  const previousPath = useRef(pathname);
  const [isMenuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    if (previousPath.current === pathname) return;
    previousPath.current = pathname;
    mainRef.current?.focus({ preventScroll: true });
  }, [pathname]);

  return (
    <div className="min-h-dvh bg-canvas">
      <a
        href="#main"
        className="fixed top-3 left-3 z-(--z-toast) -translate-y-24 rounded-md bg-accent px-4 py-2 text-body font-medium text-accent-fg focus-ring focus:translate-y-0"
      >
        Skip to content
      </a>

      {layout === "phone" ? (
        <header className="sticky top-0 z-(--z-shell) flex h-(--layout-topbar) items-center gap-2 border-b border-line bg-canvas/90 px-2 backdrop-blur-md">
          <IconButton
            aria-label="Open navigation"
            icon={<Menu aria-hidden="true" />}
            onPress={() => {
              setMenuOpen(true);
            }}
          />
          <span className="sr-only">FRAMEHALL Studio</span>
          <Wordmark />
          <div className="ml-auto">
            <AccountMenu variant="compact" placement="bottom end" />
          </div>
          <Sheet title="Navigation" isOpen={isMenuOpen} onOpenChange={setMenuOpen}>
            {(close) => (
              <div className="flex min-h-full flex-col justify-between gap-6 p-3">
                <MainNavigation onNavigate={close} />
                <ServerStatus />
              </div>
            )}
          </Sheet>
        </header>
      ) : (
        <aside
          className={cx(
            "fixed inset-y-0 left-0 z-(--z-shell) flex flex-col border-r border-line bg-surface",
            layout === "desktop" ? "w-(--layout-sidebar) px-3" : "w-(--layout-rail) px-2",
          )}
        >
          <div
            className={cx(
              "flex h-20 shrink-0 items-center",
              layout === "desktop" ? "px-3" : "justify-center",
            )}
          >
            <span className="sr-only">FRAMEHALL Studio</span>
            <Wordmark markOnly={layout === "tablet"} />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto py-2">
            <MainNavigation compact={layout === "tablet"} />
          </div>
          {layout === "desktop" ? (
            <div className="flex flex-col gap-3 pb-6">
              <AccountMenu />
              <ServerStatus />
              <p className="px-3 font-display text-title-3 text-fg-subtle italic">
                Your Personal Cinema.
              </p>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-1 pb-2">
              <AccountMenu variant="compact" placement="right bottom" />
              <ServerStatus compact />
            </div>
          )}
        </aside>
      )}

      <main
        id="main"
        ref={mainRef}
        tabIndex={-1}
        className={cx(
          "outline-none",
          layout === "desktop" && "pl-(--layout-sidebar)",
          layout === "tablet" && "pl-(--layout-rail)",
        )}
      >
        <div className="mx-auto w-full max-w-(--layout-content-max) px-(--layout-gutter) py-8 lg:py-12">
          <Outlet />
        </div>
      </main>
    </div>
  );
}
